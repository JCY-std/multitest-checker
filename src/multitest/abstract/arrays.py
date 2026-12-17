"""Fixed partitions of mathematical integer indices, shared by all contexts."""

from collections.abc import Mapping
from dataclasses import dataclass
from functools import cached_property
from math import inf
from types import MappingProxyType

from llvmlite import ir

from ..numbers import MAX_BITS, decimal


PREFIX = 16
MAX_CUTS = 32


@dataclass(frozen=True)
class Region:
    base: ir.GlobalVariable
    lo: int | float
    hi: int | float

    @cached_property
    def name(self):
        index = decimal(self.lo)
        if self.lo != self.hi:
            index += ".." + decimal(self.hi)
        return f"{self.base.name}[{index}]"

    def as_dict(self):
        return {
            "object": self.base.name,
            "lo": None if self.lo == -inf else self.lo,
            "hi": None if self.hi == inf else self.hi,
        }


@dataclass(frozen=True)
class Layout:
    partitions: Mapping[ir.GlobalVariable, tuple[Region, ...]]

    def locations(self, program):
        """Canonical order shared by the seed, summaries and evidence."""
        for base in sorted(program.globals, key=lambda g: g.name):
            if base in self.partitions:
                yield from self.partitions[base]
            else:
                yield base

    def targets(self, base, index):
        if index.empty:
            return ()
        return tuple(r for r in self.partitions[base] if r.lo <= index.hi and index.lo <= r.hi)

    def valid(self, program):
        """Check coverage independently of the heuristics that choose cuts."""
        arrays = {g for g in program.globals if isinstance(g.value_type, ir.ArrayType)}
        if self.partitions.keys() != arrays:
            return False
        for base, regions in self.partitions.items():
            if not regions or regions[0].lo != -inf or regions[-1].hi != inf:
                return False
            for i, r in enumerate(regions):
                if r.base is not base or r.lo > r.hi:
                    return False
                if i and (type(r.lo) is not int or r.lo != regions[i - 1].hi + 1):
                    return False
                if i < len(regions) - 1 and type(r.hi) is not int:
                    return False
        return True


def _constant(index):
    if isinstance(index, ir.Constant):
        return int(index.constant)
    # Unary minus in the shared IR is emitted as sub 0, literal.
    if getattr(index, "opname", None) == "sub":
        zero, value = index.operands
        if isinstance(zero, ir.Constant) and zero.constant == 0 and isinstance(value, ir.Constant):
            return -int(value.constant)
    return None


def _partition(base, constants, bounds):
    # The declared length is only a hint. Both tails are always represented.
    cuts = set(range(min(PREFIX, base.value_type.count) + 1))

    def try_add(lo, hi):
        extra = {lo, hi + 1} - cuts
        if len(cuts) + len(extra) <= MAX_CUTS and all(
            c.bit_length() <= MAX_BITS and (c - 1).bit_length() <= MAX_BITS for c in extra
        ):
            cuts.update(extra)

    for k in sorted(constants):
        try_add(k, k)
    for lo, hi in bounds:
        try_add(lo, hi)
    regions = []
    start = -inf
    for cut in sorted(cuts):
        regions.append(Region(base, start, cut - 1))
        start = cut
    regions.append(Region(base, start, inf))
    return tuple(regions)


def build_layout(program, ranges, check_time):
    constants = {g: set() for g in program.globals if isinstance(g.value_type, ir.ArrayType)}
    if constants:
        for function in program.module.functions:
            for block in function.blocks:
                check_time()
                for inst in block.instructions:
                    if inst.opname == "getelementptr" and inst.operands[0] in constants:
                        k = _constant(inst.operands[-1])
                        if k is not None:
                            constants[inst.operands[0]].add(k)

    bounds = sorted({(lo, hi) for lo, hi in ranges.values()}) if constants else ()
    partitions = {}
    for base, indices in constants.items():
        check_time()
        partitions[base] = _partition(base, indices, bounds)
    return Layout(MappingProxyType(partitions))
