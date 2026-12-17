"""Local LLVM semantics. Execution never mutates an incoming solution."""

from llvmlite import ir

from .domain import (
    BOOL,
    COMPLEMENT,
    EMPTY,
    Cell,
    Interval,
    State,
    Unverified,
    compare,
    constrain,
    inverse_product,
    point,
)


def _load(ptr, state, ranges):
    if isinstance(ptr, ir.GlobalVariable):
        return state.memory[ptr].value
    if ptr.opname == "alloca":
        return state.get(ptr)
    if ptr.opname == "getelementptr" and isinstance(ptr.operands[0], ir.Argument):
        return Interval(*ranges[ptr.operands[0].name])
    raise ValueError(f"Unrecognized scalar address: {ptr}")


def _eval(inst, state, ranges):
    op = inst.opname
    if op == "load":
        return _load(inst.operands[0], state, ranges)
    if op == "zext":
        return state.get(inst.operands[0]).meet(BOOL)
    x, y = map(state.get, inst.operands)
    if op == "icmp":
        return compare(inst.op, x, y)
    if op == "add":
        return x + y
    if op == "sub":
        return x - y
    if op == "mul":
        return x * y
    if op in ("sdiv", "srem") and y.singleton and y.lo > 0:
        return x.div(y.lo) if op == "sdiv" else x.rem(y.lo)
    raise ValueError(f"Unknown operation or non-literal divisor: {inst}")


def _array_access(inst, state, layout, observe):
    ptr = inst.operands[-1]
    # Use the already evaluated SSA operand, even across basic block boundaries.
    index = state.get(ptr.operands[-1])
    targets = layout.targets(ptr.operands[0], index)
    if index.empty or not targets:
        raise Unverified("持久数组下标未命中任何分区")
    if inst.opname == "load":
        value = EMPTY
        for region in targets:
            cell = state.memory[region]
            if observe:
                observe(inst, region, cell, index)
            value = value.join(cell.value)
        state.put(inst, value)
    else:
        value = state.get(inst.operands[0])
        for region in targets:
            # One target region may still represent many distinct elements.
            if index.lo == index.hi == region.lo == region.hi:
                cell = Cell(False, value)
            else:
                cell = state.memory[region].weak_store(value)
            state.memory[region] = cell
            if observe:
                observe(inst, region, cell, index)


def execute(body, incoming, ranges, layout, observe=None):
    """Interpret a straight-line segment, excluding its phis and final edge."""
    state = incoming.copy()
    for inst in body:
        op = inst.opname
        if op in ("alloca", "getelementptr"):
            continue  # Addresses are represented by their unique instructions.
        if op in ("load", "store"):
            ptr = inst.operands[-1]
            if isinstance(ptr, ir.instructions.GEPInstr) and isinstance(
                ptr.operands[0], ir.GlobalVariable
            ):
                _array_access(inst, state, layout, observe)
                continue
        if op == "store":
            value, ptr = inst.operands
            written = state.get(value)
            if isinstance(ptr, ir.GlobalVariable):
                state.memory[ptr] = Cell(False, written)
                if observe:
                    observe(inst, ptr, state.memory[ptr])
            elif ptr.opname == "alloca":
                state.put(ptr, written)
            else:
                raise ValueError(f"Unsupported store: {inst}")
        else:
            if observe and op == "load" and isinstance(inst.operands[0], ir.GlobalVariable):
                ptr = inst.operands[0]
                observe(inst, ptr, state.memory[ptr])
            # This is a new dynamic definition, even if the slot existed before.
            state.put(inst, _eval(inst, state, ranges))
    return state


def enter_block(state, previous, target):
    """Read phi operands from the old snapshot, assign all destinations at once."""
    updates = []
    for phi in target.instructions:
        if phi.opname != "phi":
            break
        value = next(value for value, block in phi.incomings if block is previous)
        updates.append((phi, state.get(value)))
    for phi, value in updates:
        state.put(phi, value)
    return state


def call_input(state, inst):
    result = State(state.memory.copy(), {})
    for arg, value in zip(inst.callee.args, inst.args, strict=True):
        result.put(arg, state.get(value))
    return result


def summary(state, inst):
    result = State(state.memory.copy(), {})
    if inst.operands:
        result.put(inst.parent.function.return_value, state.get(inst.operands[0]))
    return result


def resume(caller, inst, returned):
    result = State(returned.memory.copy(), caller.frame.copy())
    if not isinstance(inst.type, ir.VoidType):
        result.put(inst, returned.get(inst.callee.return_value))
    return result


class _Infeasible(Exception):
    """A demanded value cannot occur on this branch."""


def _restrict(state, value, bound):
    bound = state.get(value).meet(bound)
    if bound.empty:
        raise _Infeasible
    if not isinstance(value, ir.Constant):
        state.put(value, bound)


def _dependencies(body, condition):
    """Visit only this condition's same-segment definitions in reverse order.

    Each call starts a new segment. A store between a load and the guard
    breaks the load-to-memory equality, but leaves the old SSA value intact.
    """
    needed = {condition}
    overwritten = set()
    for inst in reversed(body):
        if inst.opname == "store":
            overwritten.add(inst.operands[1])
        elif inst in needed:
            if inst.opname == "load":
                ptr = inst.operands[0]
                if ptr not in overwritten and getattr(ptr, "opname", "") != "getelementptr":
                    yield inst
            else:
                needed.update(inst.operands)
                yield inst


def _backward(state, inst):
    op = inst.opname
    z = state.get(inst)
    if op == "load":
        ptr = inst.operands[0]
        if isinstance(ptr, ir.GlobalVariable):
            cell = state.memory[ptr].restrict(z)
            if cell.value.empty:
                raise _Infeasible
            state.memory[ptr] = cell
        else:
            _restrict(state, ptr, z)
    elif op == "zext":
        _restrict(state, inst.operands[0], z.meet(BOOL))
    else:
        left, right = inst.operands
        x, y = state.get(left), state.get(right)
        if op == "icmp" and z.singleton:
            a, b = constrain(inst.op if z.lo else COMPLEMENT[inst.op], x, y)
        elif op == "add":
            a, b = z - y, z - x
        elif op == "sub":
            a, b = z + y, x - z
        elif op == "mul":
            a, b = inverse_product(x, y, z)
        else:
            return  # Division, remainder, or an unconstrained comparison.
        _restrict(state, left, a)
        _restrict(state, right, b)


def branch(state, body, condition, taken, ranges, rounds):
    """Refine a private outgoing state. Stop at calls, phis and other blocks."""
    try:
        _restrict(state, condition, point(int(taken)))
        if not rounds:
            return state
        dependencies = list(_dependencies(body, condition))
        for _ in range(rounds):
            previous = state.copy()
            for inst in dependencies:
                _backward(state, inst)
            for inst in reversed(dependencies):
                _restrict(state, inst, _eval(inst, state, ranges))
            if state == previous:
                break
        return state
    except _Infeasible:
        return None
