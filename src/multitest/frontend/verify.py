"""Reject any LLVM operations outside the common interpreter contract."""

from llvmlite import binding, ir

from ..spec import Program
from .lower import I32, reachable_ends


_ALLOWED = {
    "alloca",
    "load",
    "store",
    "getelementptr",
    "add",
    "sub",
    "mul",
    "sdiv",
    "srem",
    "icmp",
    "zext",
    "br",
    "phi",
    "call",
    "ret",
    "ret void",
    "unreachable",
}


def verify(program: Program):
    with binding.parse_assembly(str(program.module)) as module:
        module.verify()
    for g in program.globals:
        ty = g.value_type
        is_array = isinstance(ty, ir.ArrayType) and ty.element == I32 and ty.count > 0
        if (ty != I32 and not is_array) or g.initializer != ir.Constant(ty, None):
            raise RuntimeError(f"invalid persistent object: {g}")
    unreachable = []
    for f in program.module.functions:
        if (
            f.is_declaration
            or f.function_type.var_arg
            or f.function_type.return_type not in (I32, ir.VoidType())
        ):
            raise RuntimeError(f"invalid function: {f.name}")
        for arg in f.args:
            if arg.type != I32 and not (f is program.solve and arg.type == I32.as_pointer()):
                raise RuntimeError(f"invalid argument: {arg}")
        for block in f.blocks:
            for inst in block.instructions:
                if inst.opname not in _ALLOWED or inst not in program.locations:
                    raise RuntimeError(f"unexpected instruction or missing source location: {inst}")
                if inst.opname == "unreachable":
                    unreachable.append(block)
                check_instruction(program, inst)
    if unreachable and not reachable_ends(program.module).isdisjoint(unreachable):
        raise RuntimeError("reachable 'unreachable' instruction")


def check_instruction(program, inst):
    op, args = inst.opname, inst.operands
    if inst.flags:
        raise RuntimeError(f"unexpected IR flags: {inst}")
    if op == "alloca" and (
        inst.type != I32.as_pointer()
        or args
        or inst.parent is not inst.parent.function.entry_basic_block
    ):
        raise RuntimeError(f"invalid local: {inst}")
    if op in {"phi", "add", "sub", "mul", "sdiv", "srem", "zext", "load"} and inst.type != I32:
        raise RuntimeError(f"expected an integer result: {inst}")
    if op == "zext" and args[0].type != ir.IntType(1):
        raise RuntimeError(f"expected boolean operand: {inst}")
    if op == "icmp" and (
        args[0].type != I32 or inst.op not in {"eq", "ne", "slt", "sle", "sgt", "sge"}
    ):
        raise RuntimeError(f"invalid comparison: {inst}")
    if op in ("sdiv", "srem") and not (isinstance(args[1], ir.Constant) and args[1].constant > 0):
        raise RuntimeError(f"invalid divisor: {inst}")
    if op == "call" and (
        not isinstance(inst.callee, ir.Function)
        or inst.callee is program.solve
        or inst.callee.is_declaration
    ):
        raise RuntimeError(f"invalid call: {inst}")
    if op == "getelementptr":
        base = args[0]
        persistent = (
            base in program.globals
            and base.name in program.arrays
            and len(args) == 3
            and args[1] == I32(0)
        )
        input_array = (
            base in program.solve.args and base.name in program.input_arrays and len(args) == 2
        )
        if inst.inbounds or args[-1].type != I32 or not (persistent or input_array):
            raise RuntimeError(f"invalid array access: {inst}")
    if op in ("load", "store"):
        address = args[-1]
        if isinstance(address, ir.GlobalVariable):
            valid = address in program.globals and address.value_type == I32
        elif isinstance(address, ir.instructions.GEPInstr):
            valid = op == "load" or address.operands[0] in program.globals
        else:
            valid = isinstance(address, ir.instructions.AllocaInstr)
        if not valid:
            raise RuntimeError(f"invalid memory access: {inst}")
