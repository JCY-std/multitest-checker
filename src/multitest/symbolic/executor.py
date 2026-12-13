"""Breadth-first, instruction-exact execution over the verified LLVM subset."""

from collections import deque
import operator
from time import perf_counter

from llvmlite import ir
import z3

from ..numbers import ArithmeticLimit, parse_integer
from ..spec import Options, Program, Ranges
from .match import Matcher, StopSearch
from .model import Symbols
from .state import Frame, State


ARITHMETIC = {"add": operator.add, "sub": operator.sub, "mul": operator.mul}
COMPARE = {
    "eq": operator.eq,
    "ne": operator.ne,
    "slt": operator.lt,
    "sle": operator.le,
    "sgt": operator.gt,
    "sge": operator.ge,
}


class Executor:
    def __init__(self, program: Program, matcher: Matcher):
        self.program = program
        self.match = matcher
        self.sy = matcher.sy
        self.opts = matcher.opts
        self.stats = matcher.stats
        self.bodies = {loop.body for loop in program.loops}
        self.exits = {loop.exit: loop.body for loop in program.loops}
        self.work = deque()

    def start(self, previous=None):
        second = previous is not None
        root = self.program.solve
        args = {a: self.sy.args[second][a.name] for a in root.args}
        pc = (previous.pc if second else ()) + self.sy.bounds[second]
        memory = previous.memory if second else self.sy.initial.copy()
        self.work.append(
            State(
                [Frame(root.entry_basic_block, args)],
                pc,
                memory,
                first_accesses=previous.accesses if second else None,
            )
        )

    def operand(self, frame, arg):
        if isinstance(arg, ir.Constant):
            if arg.type.width == 1:
                return z3.BoolVal(bool(arg.constant), self.sy.ctx)
            return z3.IntVal(arg.constant, self.sy.ctx)
        return frame.values[arg]

    def compute(self, frame, inst):
        op = inst.opname
        args = [self.operand(frame, a) for a in inst.operands]
        if op in ARITHMETIC:
            expr = ARITHMETIC[op](*args)
        elif op == "icmp":
            expr = COMPARE[inst.op](*args)
        elif op == "zext":
            expr = z3.If(args[0], 1, 0)
        elif op in ("sdiv", "srem"):
            x, c = args
            # Positive literal divisors. SMT division otherwise rounds down.
            q = z3.If(x < 0, -((-x) / c), x / c)
            expr = q if op == "sdiv" else x - c * q
        else:
            raise ValueError(f"unexpected LLVM instruction: {inst}")
        result = z3.simplify(expr)
        if op in ARITHMETIC and z3.is_int_value(result):
            parse_integer(result.as_string())  # Limit repeated squaring of constants.
        return result

    def load(self, state, frame, inst, ptr):
        if isinstance(ptr, ir.GlobalVariable):
            name = ptr.name
            value = state.memory[name]
            if name not in state.written:
                self.match.on_read(state, inst, name, None, self.sy.false, value)
            return value
        if ptr.opname == "alloca":
            return frame.values[ptr]
        base = ptr.operands[0]
        index = frame.values[ptr]
        name = base.name
        if isinstance(base, ir.Argument):
            value = frame.values[base][index]
            lo, hi = self.sy.limits[name]
            state.pc += (value >= lo, value <= hi)
            state.accesses += ((name, index),)
            return value
        value = z3.simplify(state.memory[name][index])
        written = state.written.get(name, self.sy.empty)[index]
        self.match.on_read(state, inst, name, index, written, value)
        return value

    def store(self, state, frame, ptr, value):
        if isinstance(ptr, ir.GlobalVariable):
            state.memory[ptr.name] = value
            state.written[ptr.name] = None
        elif ptr.opname == "alloca":
            frame.values[ptr] = value
        else:
            name = ptr.operands[0].name
            index = frame.values[ptr]
            state.memory[name] = z3.Store(state.memory[name], index, value)
            written = state.written.get(name, self.sy.empty)
            state.written[name] = z3.Store(written, index, True)

    def edge(self, state, target, inst):
        frame = state.stack[-1]
        if target in self.exits:
            frame.loops.pop(self.exits[target], None)
        if target in self.bodies:
            count = frame.loops.get(target, 0) + 1
            if count > self.opts.loop_bound:
                self.match.cutoff("loop_bound", inst)
                return
            frame.loops[target] = count
            self.stats["max_loop_iterations"] = max(self.stats["max_loop_iterations"], count)
        frame.pred, frame.block, frame.offset = frame.block, target, 0
        self.work.append(state)

    def branch(self, state, inst):
        if len(inst.operands) == 1:
            self.edge(state, inst.operands[0], inst)
            return
        arg, yes, no = inst.operands
        cond = z3.simplify(self.operand(state.stack[-1], arg))
        if z3.is_true(cond) or z3.is_false(cond):
            self.edge(state, yes if z3.is_true(cond) else no, inst)
            return
        for guard, target in ((cond, yes), (z3.Not(cond), no)):
            pc = state.pc + (guard,)
            # Unknown keeps the original path condition, never an unconstrained edge.
            if self.match.check(pc, inst) != z3.unsat:
                child = state.fork()
                child.pc = pc
                self.edge(child, target, inst)

    def call(self, state, frame, inst):
        if len(state.stack) >= self.opts.call_depth:
            self.match.cutoff("call_depth", inst)
            return
        func, *args = inst.operands
        params = {a: self.operand(frame, v) for a, v in zip(func.args, args, strict=True)}
        state.stack.append(Frame(func.entry_basic_block, params))
        self.stats["max_depth"] = max(self.stats["max_depth"], len(state.stack))
        self.work.append(state)

    def ret(self, state, frame, inst):
        state.stack.pop()
        if state.stack:
            caller = state.stack[-1]
            if inst.operands:
                call = caller.block.instructions[caller.offset - 1]
                caller.values[call] = self.operand(frame, inst.operands[0])
            self.work.append(state)
        elif state.first_accesses is None:
            self.stats["normal_returns"] += 1
            if self.opts.strategy == "paired":
                self.match.on_exit(state)
            else:
                self.start(previous=state)

    def advance(self, state: State):
        """Execute until the end of a block, a call/return, a candidate or a cut."""
        frame = state.stack[-1]
        phis = {}
        while True:
            inst = frame.block.instructions[frame.offset]
            self.match.current = inst
            if state.steps >= self.opts.steps_per_call:
                self.match.cutoff("steps_per_call", inst)
                return
            if state.steps % 64 == 0:
                self.match.remaining_ms()
            state.steps += 1
            self.stats["longest_path"] = max(self.stats["longest_path"], state.steps)
            frame.offset += 1
            op = inst.opname
            if op == "phi":
                arg = next(v for v, pred in inst.incomings if pred is frame.pred)
                phis[inst] = self.operand(frame, arg)
                continue
            if phis:
                # All RHSs were read from the predecessor snapshot.
                frame.values.update(phis)
                phis.clear()
            if op == "alloca":
                continue
            if op == "getelementptr":
                frame.values[inst] = self.operand(frame, inst.operands[-1])
            elif op == "load":
                frame.values[inst] = self.load(state, frame, inst, inst.operands[0])
                if self.match.inputs is not None:
                    return
            elif op == "store":
                arg, ptr = inst.operands
                self.store(state, frame, ptr, self.operand(frame, arg))
            elif op == "br":
                return self.branch(state, inst)
            elif op == "call":
                return self.call(state, frame, inst)
            elif op in ("ret", "ret void"):
                return self.ret(state, frame, inst)
            elif op == "unreachable":
                return
            else:
                frame.values[inst] = self.compute(frame, inst)

    def run(self):
        if self.opts.call_depth < 1:
            raise StopSearch("call_depth")
        self.start()
        while self.work or self.match.pending:
            if self.work:
                frame = self.work[0].stack[-1]
                self.match.current = frame.block.instructions[frame.offset]
            self.match.remaining_ms()
            if self.work and self.stats["states"] < self.opts.max_states:
                self.stats["states"] += 1
                self.advance(self.work.popleft())
            elif not self.match.pending:
                raise StopSearch("max_states")
            # Drain already available pairs even when path exploration is capped.
            if self.match.pending:
                self.match.match_one()
            if self.match.inputs is not None:
                return


def search(program: Program, ranges: Ranges, options: Options, preferred=frozenset()) -> dict:
    """Return a candidate for replay or a bounded search report. Never certify safety."""
    if options.strategy not in ("paired", "direct"):
        raise ValueError(f"unknown strategy {options.strategy}")
    start = perf_counter()
    matcher = Matcher(program, Symbols(program, ranges), options, start, preferred)
    executor = Executor(program, matcher)
    try:
        executor.run()
    except StopSearch as stop:
        matcher.cutoff(str(stop), matcher.current)
    except ArithmeticLimit:
        matcher.cutoff("integer_bits", matcher.current)
    except MemoryError:
        matcher.cutoff("memory", matcher.current)
    except z3.Z3Exception as error:
        if "memory" not in str(error).lower():
            raise
        matcher.cutoff("memory", matcher.current)
    stats = matcher.stats
    stats["pending_states"] = len(executor.work)
    stats["elapsed_s"] = perf_counter() - start
    if matcher.inputs is not None:
        reason = "找到待重放的两轮输入"
    elif stats["cutoffs"]:
        reason = "搜索未完成，触及 " + ", ".join(stats["cutoffs"])
    else:
        reason = "有界搜索未找到反例，不能据此证明安全"
    return dict(inputs=matcher.inputs, stats=stats, reason=reason, query=matcher.query)
