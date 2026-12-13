"""Emit unoptimized, typed LLVM instructions, including all semantic reads."""

from collections import defaultdict

from llvmlite import ir

from ..spec import InvalidInput, Loop, Program
from .validate import Function, Node, Unit, Variable


I32 = ir.IntType(32)
_COMPARE = {"==", "!=", "<", "<=", ">", ">="}
_ARITH = {"+": "add", "-": "sub", "*": "mul", "/": "sdiv", "%": "srem"}


def _declarations(node: Node):
    if node.kind == "decl":
        yield node.value
    for child in node.args:
        if child is not None:
            yield from _declarations(child)


def reachable_ends(module: ir.Module) -> set[ir.Block]:
    """Blocks whose last instruction can be reached in the syntactic CFG.

    Start each function independently. Resume a suspended call site only
    when a return is reachable in the callee. Mutually recursive cycles
    without any base case consequently cannot fake a normal exit.
    """
    pending = [(fn.entry_basic_block, 0) for fn in module.functions]
    visited = {b for b, _ in pending}
    waiting = defaultdict(list)
    returns = set()
    ends = set()
    while pending:
        block, offset = pending.pop()
        for i in range(offset, len(block.instructions)):
            inst = block.instructions[i]
            if inst.opname == "call" and inst.callee not in returns:
                waiting[inst.callee].append((block, i + 1))
                break
        else:
            ends.add(block)
            term, fn = block.terminator, block.function
            if term is not None and term.opname == "br":
                for dest in term.operands[-2:]:
                    if dest not in visited:
                        pending.append((dest, 0))
                        visited.add(dest)
            elif term is None or term.opname in ("ret", "ret void"):
                # Before sealing, only a void function may fall through.
                if term is not None or isinstance(fn.function_type.return_type, ir.VoidType):
                    returns.add(fn)
                    pending.extend(waiting.pop(fn, []))
    return ends


class Lowerer:
    def __init__(self, filename):
        self.filename = filename
        self.module = ir.Module(name="multitest")
        self.program = Program(self.module, {}, [])
        self.addresses = {}
        self.loop_targets = []

    def global_variable(self, var: Variable, name: str):
        ty = I32 if var.size is None else ir.ArrayType(I32, var.size)
        obj = ir.GlobalVariable(self.module, ty, name)
        obj.initializer = ir.Constant(ty, None)
        self.addresses[var.offset] = obj

    def lower(self, unit: Unit) -> Program:
        for var in unit.globals:
            self.global_variable(var, var.name)
        for f in unit.functions:
            args = [I32.as_pointer() if p.size == 0 else I32 for p in f.params]
            ty = ir.FunctionType(I32 if f.returns_int else ir.VoidType(), args)
            func = ir.Function(self.module, ty, f.name)
            for arg, var in zip(func.args, f.params, strict=True):
                arg.name = var.name
        open_blocks = [(f, self.function(f)) for f in unit.functions]
        ends = reachable_ends(self.module)
        for f, block in open_blocks:
            if block.is_terminated:
                continue
            end = ir.IRBuilder(block)
            if block not in ends:
                self.mark(end.unreachable(), f.at)
            elif not f.returns_int:
                self.mark(end.ret_void(), f.at)
            else:
                loc = f.at
                raise InvalidInput(
                    f"{self.filename}:{loc.line}:{loc.column}: int 函数 {f.name} 可能未返回整数"
                )
        return self.program

    def mark(self, inst, at):
        self.program.locations[inst] = at
        return inst

    def function(self, f: Function) -> ir.Block:
        self.fn = self.module.get_global(f.name)
        self.b = ir.IRBuilder(self.fn.append_basic_block("entry"))
        for var in [*f.params, *_declarations(f.body)]:
            if var.persistent:
                name = f"{f.name}.{var.name}.{var.at.line}.{var.at.column}"
                self.global_variable(var, name)
            elif var.size is None:
                slot = self.b.alloca(I32, name=var.name + ".addr")
                self.addresses[var.offset] = self.mark(slot, var.at)
        for arg, var in zip(self.fn.args, f.params, strict=True):
            if var.size == 0:
                self.addresses[var.offset] = arg
            else:
                self.mark(self.b.store(arg, self.addresses[var.offset]), var.at)
        self.stmt(f.body)
        return self.b.block

    def address(self, ref: Node):
        var = ref.value
        base = self.addresses[var.offset]
        if var.size is None:
            return base
        index = self.value(ref.args[0])
        indices = [I32(0), index] if var.persistent else [index]
        return self.mark(self.b.gep(base, indices), ref.at)

    def arithmetic(self, op, lhs, rhs, at):
        return self.mark(getattr(self.b, _ARITH[op])(lhs, rhs), at)

    def compare(self, op, lhs, rhs, at):
        return self.mark(self.b.icmp_signed(op, lhs, rhs), at)

    def value(self, n: Node):
        op = n.value
        if n.kind == "literal":
            return I32(op)
        if n.kind == "ref":
            return self.mark(self.b.load(self.address(n)), n.at)
        if n.kind == "call":
            fn = self.module.get_global(op)
            args = [self.value(arg) for arg in n.args]
            return self.mark(self.b.call(fn, args), n.at)
        if n.kind == "unary":
            inner = self.value(n.args[0])
            if op == "+":
                return inner
            if op == "-":
                return self.arithmetic("-", I32(0), inner, n.at)
            test = self.compare("==", inner, I32(0), n.at)
            return self.mark(self.b.zext(test, I32), n.at)
        if op in ("&&", "||"):
            yes = self.fn.append_basic_block("logic.true")
            no = self.fn.append_basic_block("logic.false")
            end = self.fn.append_basic_block("logic.end")
            self.condition(n, yes, no)
            for block in (yes, no):
                self.b.position_at_end(block)
                self.mark(self.b.branch(end), n.at)
            self.b.position_at_end(end)
            result = self.mark(self.b.phi(I32), n.at)
            result.add_incoming(I32(1), yes)
            result.add_incoming(I32(0), no)
            return result
        lhs, rhs = map(self.value, n.args)
        if op in _COMPARE:
            test = self.compare(op, lhs, rhs, n.at)
            return self.mark(self.b.zext(test, I32), n.at)
        return self.arithmetic(op, lhs, rhs, n.at)

    def condition(self, n: Node, yes, no):
        # Turn nested short-circuit conditions into control flow. This also
        # keeps integer comparisons visible to the interval branch filter.
        op = n.value
        if n.kind == "literal":
            self.mark(self.b.branch(yes if op else no), n.at)
        elif n.kind == "unary" and op == "!":
            self.condition(n.args[0], no, yes)
        elif n.kind == "binary" and op in ("&&", "||"):
            rhs = self.fn.append_basic_block("logic.rhs")
            if op == "&&":
                self.condition(n.args[0], rhs, no)
            else:
                self.condition(n.args[0], yes, rhs)
            self.b.position_at_end(rhs)
            self.condition(n.args[1], yes, no)
        else:
            if n.kind == "binary" and op in _COMPARE:
                cond = self.compare(op, *map(self.value, n.args), n.at)
            else:
                cond = self.compare("!=", self.value(n), I32(0), n.at)
            self.mark(self.b.cbranch(cond, yes, no), n.at)

    def branch_if_open(self, dest, at):
        if not self.b.block.is_terminated:
            self.mark(self.b.branch(dest), at)

    def stmt(self, n: Node):
        if n.kind == "block":
            for s in n.args:
                if self.b.block.is_terminated:
                    break  # validation has already checked unreachable source
                self.stmt(s)
        elif n.kind == "decl":
            if not n.value.persistent:
                val = self.value(n.args[0])
                self.mark(self.b.store(val, self.addresses[n.value.offset]), n.at)
        elif n.kind == "assign":
            lhs, rhs = n.args
            addr = self.address(lhs)  # exactly once, including compound writes
            if n.value == "=":
                val = self.value(rhs)
            else:
                old = self.mark(self.b.load(addr), lhs.at)
                val = self.arithmetic(n.value[0], old, self.value(rhs), n.at)
            self.mark(self.b.store(val, addr), n.at)
        elif n.kind == "call":
            self.value(n)
        elif n.kind == "return":
            ret = self.b.ret(self.value(n.args[0])) if n.args else self.b.ret_void()
            self.mark(ret, n.at)
        elif n.kind == "if":
            yes = self.fn.append_basic_block("if.then")
            end = self.fn.append_basic_block("if.end")
            no = self.fn.append_basic_block("if.else") if len(n.args) == 3 else end
            self.condition(n.args[0], yes, no)
            for stmt, block in zip(n.args[1:], (yes, no)):
                self.b.position_at_end(block)
                self.stmt(stmt)
                self.branch_if_open(end, n.at)
            self.b.position_at_end(end)
        elif n.kind == "loop":
            init, cond, update, body_stmt = n.args
            if init is not None:
                self.stmt(init)
            header = self.fn.append_basic_block("loop.cond")
            body = self.fn.append_basic_block("loop.body")
            end = self.fn.append_basic_block("loop.end")
            step = self.fn.append_basic_block("loop.step") if update is not None else header
            self.program.loops.append(Loop(header, body, end))
            self.mark(self.b.branch(header), n.at)
            self.b.position_at_end(header)
            if cond is None:
                self.mark(self.b.branch(body), n.at)
            else:
                self.condition(cond, body, end)
            self.b.position_at_end(body)
            self.loop_targets.append((step, end))
            self.stmt(body_stmt)
            self.loop_targets.pop()
            self.branch_if_open(step, n.at)
            if update is not None:
                self.b.position_at_end(step)
                self.stmt(update)
                self.mark(self.b.branch(header), n.at)
            self.b.position_at_end(end)
        elif n.kind in ("break", "continue"):
            step, end = self.loop_targets[-1]
            self.mark(self.b.branch(end if n.kind == "break" else step), n.at)
        elif n.kind != "null":
            raise AssertionError(f"unhandled statement {n.kind}")
