"""The interface between the Clang frontend and the three LLVM interpreters."""

from dataclasses import dataclass
from functools import cached_property

from llvmlite import ir


class InvalidInput(ValueError):
    """A diagnostic for the user's C file, configuration or witness."""


Ranges = dict[str, tuple[int, int]]
Inputs = dict[str, int | dict]


@dataclass(frozen=True)
class Location:
    line: int
    column: int
    text: str = ""

    def as_dict(self) -> dict:
        return {"line": self.line, "column": self.column, "text": self.text}


@dataclass(frozen=True)
class Loop:
    header: ir.Block
    body: ir.Block
    exit: ir.Block


@dataclass
class Program:
    module: ir.Module
    locations: dict[ir.Instruction, Location]
    loops: list[Loop]

    @cached_property
    def solve(self) -> ir.Function:
        return self.module.get_global("solve")

    @cached_property
    def globals(self) -> tuple[ir.GlobalVariable, ...]:
        return tuple(g for g in self.module.global_values if isinstance(g, ir.GlobalVariable))

    @cached_property
    def arrays(self) -> frozenset[str]:
        return frozenset(g.name for g in self.globals if isinstance(g.value_type, ir.ArrayType))

    @cached_property
    def input_arrays(self) -> frozenset[str]:
        return frozenset(a.name for a in self.solve.args if isinstance(a.type, ir.PointerType))


@dataclass(frozen=True)
class Options:
    loop_bound: int = 8
    call_depth: int = 16
    steps_per_call: int = 20_000
    max_states: int = 50_000
    max_pairs: int = 50_000
    solver_timeout_ms: int = 500
    timeout_s: float = 60.0
    seed: int = 0
    strategy: str = "paired"
    context_depth: int = 1
    filter_rounds: int = 4
    narrowing: bool = True
    abstract_timeout_s: float = 30.0
    explain: bool = False
    # None preserves the Python API's original behaviour for explain=True.
    compare: bool | None = None
