"""Concrete LLVM interpreter. No solver, JIT or bounded integer arithmetic."""

from dataclasses import dataclass, field
import operator

from llvmlite import ir

from .numbers import checked, decimal
from .spec import Inputs, Options, Program

Cell = tuple[str, int | None]


@dataclass
class Memory:
    """Only static-storage cells survive a call. Missing entries denote zero."""

    values: dict[Cell, int] = field(default_factory=dict)
    last_write: dict[Cell, dict] = field(default_factory=dict)


@dataclass
class Run:
    status: str
    steps: int
    reads: set[Cell]
    result: int | None = None
    violation: dict | None = None

    def summary(self) -> dict:
        summary = {"status": self.status, "steps": self.steps}
        if self.status == "returned":
            summary["result"] = self.result
        return summary


@dataclass
class Frame:
    block: ir.Block
    env: dict
    caller: ir.Instruction | None = None
    pc: int = 0
    previous: ir.Block | None = None
    iterations: dict = field(default_factory=dict)

    def value(self, ref):
        if isinstance(ref, ir.Constant):
            return int(ref.constant)
        return self.env[ref]


def quotient(x: int, c: int) -> int:
    """C division with a positive literal divisor, including arbitrarily large x."""
    return x // c if x >= 0 else -((-x) // c)


_BINARY = {
    "add": operator.add,
    "sub": operator.sub,
    "mul": operator.mul,
    "sdiv": quotient,
    "srem": lambda x, c: x - quotient(x, c) * c,
}

_COMPARE = {
    "eq": operator.eq,
    "ne": operator.ne,
    "slt": operator.lt,
    "sle": operator.le,
    "sgt": operator.gt,
    "sge": operator.ge,
}


def run(
    program: Program,
    inputs: Inputs,
    memory: Memory,
    options: Options = Options(),
    *,
    stop_on_bug: bool = True,
) -> Run:
    """Execute one solve with fresh write flags, beginning at the supplied memory.

    The optional continuation past a violation is for differential testing only.
    The checker stops at the first bad read, including inside a divergent call.
    """
    fn = program.solve
    root = Frame(fn.entry_basic_block, {arg: inputs[arg.name] for arg in fn.args})
    stack = [root]
    written: set[Cell] = set()
    reads: set[Cell] = set()
    violation = None
    steps = 0
    bodies = {loop.body: loop for loop in program.loops}
    exits = {loop.exit: loop for loop in program.loops}

    def trace(inst):
        return {
            **program.locations[inst].as_dict(),
            "function": inst.parent.function.name,
            "stack": [frame.block.function.name for frame in stack],
            "step": steps,
        }

    while stack:
        frame = stack[-1]
        block = frame.block
        instructions = block.instructions
        if steps >= options.steps_per_call:
            return Run("steps_per_call", steps, reads, violation=violation)
        inst = instructions[frame.pc]
        if inst.opname == "phi":
            # The incoming values of all phis refer to a single predecessor snapshot.
            updates = {}
            while instructions[frame.pc].opname == "phi":
                phi = instructions[frame.pc]
                if steps >= options.steps_per_call:
                    return Run("steps_per_call", steps, reads, violation=violation)
                incoming = next(v for v, source in phi.incomings if source is frame.previous)
                updates[phi] = frame.value(incoming)
                steps += 1
                frame.pc += 1
            frame.env.update(updates)
            continue

        steps += 1
        frame.pc += 1
        op, args = inst.opname, inst.operands
        val = frame.value
        if op == "alloca":
            # The alloca itself is the key for its unaliased local slot.
            continue
        if op in _BINARY:
            frame.env[inst] = checked(_BINARY[op](val(args[0]), val(args[1])))
        elif op == "icmp":
            frame.env[inst] = int(_COMPARE[inst.op](val(args[0]), val(args[1])))
        elif op == "zext":
            frame.env[inst] = int(val(args[0]))
        elif op == "getelementptr":
            frame.env[inst] = (args[0], val(args[-1]))
        elif op in ("load", "store"):
            ptr = args[-1]
            if getattr(ptr, "opname", None) == "alloca":
                if op == "load":
                    frame.env[inst] = val(ptr)
                else:
                    frame.env[ptr] = val(args[0])
                continue

            if isinstance(ptr, ir.GlobalVariable):
                base, index = ptr, None
            else:
                base, index = val(ptr)
            if isinstance(base, ir.Argument):
                if op != "load":
                    raise RuntimeError("write to read-only array in verified IR")
                array = inputs[base.name]
                frame.env[inst] = array["values"].get(decimal(index), array["default"])
                continue

            cell = (base.name, index)
            if op == "store":
                value = val(args[0])
                written.add(cell)
                if value == 0:
                    memory.values.pop(cell, None)
                    memory.last_write.pop(cell, None)
                else:
                    memory.values[cell] = value
                    memory.last_write[cell] = trace(inst)
                continue

            value = memory.values.get(cell, 0)
            if cell not in written:
                reads.add(cell)
                if value != 0 and violation is None:
                    violation = {
                        "object": base.name,
                        "index": index,
                        "value": value,
                        "write": memory.last_write[cell],
                        "read": trace(inst),
                    }
                    if stop_on_bug:
                        return Run("violation", steps, reads, violation=violation)
            frame.env[inst] = value
        elif op == "br":
            target = args[0] if len(args) == 1 else args[1 if val(args[0]) else 2]
            if target in exits:
                frame.iterations.pop(exits[target], None)
            if target in bodies:
                loop = bodies[target]
                count = frame.iterations.get(loop, 0)
                if count >= options.loop_bound:
                    return Run("loop_bound", steps, reads, violation=violation)
                frame.iterations[loop] = count + 1
            frame.previous, frame.block, frame.pc = block, target, 0
        elif op == "call":
            if len(stack) >= options.call_depth:
                return Run("call_depth", steps, reads, violation=violation)
            callee = inst.callee
            env = dict(zip(callee.args, map(val, inst.args), strict=True))
            stack.append(Frame(callee.entry_basic_block, env, inst))
        elif op in ("ret", "ret void"):
            result = val(args[0]) if args else None
            stack.pop()
            if not stack:
                return Run("returned", steps, reads, result, violation)
            stack[-1].env[frame.caller] = result
        else:
            raise RuntimeError(f"unexpected instruction on a concrete path: {op}")

    raise RuntimeError("execution left the root frame without returning")


def replay(program: Program, inputs: list[Inputs], options: Options = Options()) -> dict:
    """Run a pair without touching persistent memory between invocations."""
    memory = Memory()
    first = run(program, inputs[0], memory, options)
    if first.status != "returned":
        return {"rounds": [first.summary()], "violation": None}
    second = run(program, inputs[1], memory, options)
    evidence = {"rounds": [first.summary(), second.summary()], "violation": second.violation}
    compare = options.explain if options.compare is None else options.compare
    if second.violation and compare:
        # Only supplementary diagnostics. A post-alarm path may diverge.
        try:
            repeated = Memory()
            run(program, inputs[0], repeated, options)
            warm = run(program, inputs[1], repeated, options, stop_on_bug=False)
            cold = run(program, inputs[1], Memory(), options)
            evidence["comparison"] = {"continuous": warm.summary(), "cold": cold.summary()}
        except MemoryError:
            evidence["comparison"] = {"unavailable": "resource limit"}
    return evidence
