"""Integer intervals and the product of memory, local slots and SSA values.

Only the two infinite sentinels are floats. In particular, finite endpoints
never pass through floating-point arithmetic, even for division.
"""

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from math import inf
from typing import NamedTuple

from llvmlite import ir

from ..numbers import checked, decimal
from .arrays import Region


Bound = int | float


class Unverified(Exception):
    """A proposed invariant or its memory layout failed a proof obligation."""


def _plus(a: Bound, b: Bound) -> Bound:
    # Addition only pairs lower endpoints, or only upper endpoints.
    if isinstance(a, float):
        return a
    if isinstance(b, float):
        return b
    return checked(a + b)


def _times(a: Bound, b: Bound) -> Bound:
    if not a or not b:
        return 0
    if isinstance(a, float) or isinstance(b, float):
        return inf if (a > 0) == (b > 0) else -inf
    return checked(a * b)


def _quotient(x: Bound, c: int) -> Bound:
    if isinstance(x, float):
        return x
    return x // c if x >= 0 else -((-x) // c)


class Interval(NamedTuple):
    lo: Bound
    hi: Bound

    @property
    def empty(self):
        return self.lo > self.hi

    @property
    def singleton(self):
        return self.lo == self.hi

    def __str__(self):
        return "⊥" if self.empty else f"[{decimal(self.lo)}, {decimal(self.hi)}]"

    def contains(self, x):
        return self.lo <= x <= self.hi

    def below(self, other):
        return self.empty or (other.lo <= self.lo and self.hi <= other.hi)

    def join(self, other):
        if self.empty or other.empty:
            return other if self.empty else self
        return Interval(min(self.lo, other.lo), max(self.hi, other.hi))

    def meet(self, other):
        lo, hi = max(self.lo, other.lo), min(self.hi, other.hi)
        return Interval(lo, hi) if lo <= hi else EMPTY

    def exclude(self, x):
        if self.lo == x:
            return self.meet(Interval(x + 1, inf))
        if self.hi == x:
            return self.meet(Interval(-inf, x - 1))
        return self

    def widen(self, candidate, thresholds):
        """candidate already includes self. thresholds is sorted and includes ±∞."""
        if self.empty:
            return candidate
        lo, hi = self
        if candidate.lo < lo:
            lo = thresholds[bisect_right(thresholds, candidate.lo) - 1]
        if candidate.hi > hi:
            hi = thresholds[bisect_left(thresholds, candidate.hi)]
        return Interval(lo, hi)

    def narrow(self, candidate, thresholds):
        if candidate.empty:
            return EMPTY
        lo = candidate.lo if self.lo in thresholds else self.lo
        hi = candidate.hi if self.hi in thresholds else self.hi
        return Interval(lo, hi)

    # Arithmetic is evaluated only on reachable states with nonempty operands.
    def __add__(self, other):
        return Interval(_plus(self.lo, other.lo), _plus(self.hi, other.hi))

    def __neg__(self):
        return Interval(-self.hi, -self.lo)

    def __sub__(self, other):
        return self + (-other)

    def __mul__(self, other):
        # Extrema of the signed pieces occur at corners, including 0 * ±∞.
        products = [_times(x, y) for x in self for y in other]
        return Interval(min(products), max(products))

    def div(self, c):
        return Interval(_quotient(self.lo, c), _quotient(self.hi, c))

    def rem(self, c):
        if self.singleton:
            return point(self.lo - c * _quotient(self.lo, c))
        return Interval(0 if self.lo >= 0 else 1 - c, 0 if self.hi <= 0 else c - 1)

    def pieces(self):
        for part in (Interval(-inf, -1), ZERO, Interval(1, inf)):
            segment = self.meet(part)
            if not segment.empty:
                yield segment


def point(x):
    return Interval(x, x)


EMPTY = Interval(1, 0)
TOP = Interval(-inf, inf)
BOOL = Interval(0, 1)
ZERO = point(0)
ONE = point(1)


def _unscale(z, c):
    if c < 0:
        return _unscale(-z, -c)
    if c == 0:
        return TOP if z.contains(0) else EMPTY
    lo = z.lo if z.lo == -inf else -((-z.lo) // c)
    hi = z.hi if z.hi == inf else z.hi // c
    return Interval(lo, hi) if lo <= hi else EMPTY


def inverse_product(x, y, z):
    if x.singleton:
        return x, y.meet(_unscale(z, x.lo))
    if y.singleton:
        return x.meet(_unscale(z, y.lo)), y
    a = b = EMPTY
    for left in x.pieces():
        for right in y.pieces():
            if not (left * right).meet(z).empty:
                a, b = a.join(left), b.join(right)
    return a, b


COMPLEMENT = {"slt": "sge", "sle": "sgt", "sgt": "sle", "sge": "slt", "eq": "ne", "ne": "eq"}


def constrain(op, x, y):
    """Enclose all pairs satisfying x op y."""
    if op == "eq":
        common = x.meet(y)
        return common, common
    if op == "ne":
        return (x.exclude(y.lo) if y.singleton else x, y.exclude(x.lo) if x.singleton else y)
    if op in ("sgt", "sge"):
        a, b = constrain("slt" if op == "sgt" else "sle", y, x)
        return b, a
    if op not in ("slt", "sle"):
        raise ValueError(f"Unknown comparison {op}")
    delta = int(op == "slt")
    return x.meet(Interval(-inf, y.hi - delta)), y.meet(Interval(x.lo + delta, inf))


def compare(op, x, y):
    if any(t.empty for t in constrain(op, x, y)):
        return ZERO
    if any(t.empty for t in constrain(COMPLEMENT[op], x, y)):
        return ONE
    return BOOL


class Cell(NamedTuple):
    unwritten: bool = True
    written: Interval = EMPTY

    @property
    def value(self):
        return self.written.join(ZERO) if self.unwritten else self.written

    def restrict(self, limit):
        return Cell(self.unwritten and limit.contains(0), self.written.meet(limit))

    def weak_store(self, value):
        return Cell(self.unwritten, self.written.join(value))


@dataclass
class State:
    """None denotes unreachable. Missing registers are unconstrained.

    Store only the constrained part of the finite frame. State updates use
    private copies, so previous solutions remain available for verification.
    """

    memory: dict[ir.GlobalVariable | Region, Cell]
    frame: dict

    def copy(self):
        return State(self.memory.copy(), self.frame.copy())

    def get(self, key):
        if isinstance(key, ir.Constant):
            return point(int(key.constant))
        return self.frame.get(key, TOP)

    def put(self, key, value):
        if value == TOP:
            self.frame.pop(key, None)
        else:
            self.frame[key] = value

    def below(self, other):
        if other is None or self.memory.keys() != other.memory.keys():
            return False
        for g, x in self.memory.items():
            y = other.memory[g]
            if x.unwritten and not y.unwritten or not x.written.below(y.written):
                return False
        return all(self.get(k).below(v) for k, v in other.frame.items())

    def combine(self, other, merge, *, descending=False):
        if self.memory.keys() != other.memory.keys():
            raise Unverified("合流状态的持久位置不一致")
        memory = {}
        for g, x in self.memory.items():
            y = other.memory[g]
            u = y.unwritten if descending else x.unwritten or y.unwritten
            memory[g] = Cell(u, merge(x.written, y.written))
        result = State(memory, {})
        keys = (
            self.frame.keys() | other.frame.keys()
            if descending
            else self.frame.keys() & other.frame.keys()
        )
        for k in keys:
            result.put(k, merge(self.get(k), other.get(k)))
        return result


def join(x, y):
    if x is None or y is None:
        return x if y is None else y
    return x.combine(y, Interval.join)
