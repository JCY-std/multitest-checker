"""Path-private execution state. All Z3 expressions and path prefixes are immutable."""

from dataclasses import dataclass, field

from llvmlite import ir
import z3


Accesses = tuple[tuple[str, z3.ArithRef], ...]
Constraints = tuple[z3.BoolRef, ...]


@dataclass
class Frame:
    block: ir.Block
    values: dict  # SSA values, local alloca contents and GEP indices
    pred: ir.Block | None = None
    offset: int = 0
    loops: dict[ir.Block, int] = field(default_factory=dict)

    def fork(self):
        return Frame(self.block, self.values.copy(), self.pred, self.offset, self.loops.copy())


@dataclass
class State:
    stack: list[Frame]
    pc: Constraints
    memory: dict[str, z3.ExprRef]
    # Membership is the scalar write flag. Array entries hold Int -> Bool maps.
    written: dict[str, z3.ArrayRef | None] = field(default_factory=dict)
    steps: int = 0
    accesses: Accesses = ()
    # Non-None only when running the second round of the direct strategy.
    first_accesses: Accesses | None = None

    def fork(self):
        return State(
            [frame.fork() for frame in self.stack],
            self.pc,
            self.memory.copy(),
            self.written.copy(),
            self.steps,
            self.accesses,
            self.first_accesses,
        )
