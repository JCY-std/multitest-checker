from itertools import combinations_with_replacement, product
from math import inf
import operator

from multitest.abstract.domain import (
    EMPTY,
    ONE,
    TOP,
    ZERO,
    Cell,
    Interval,
    State,
    compare,
    constrain,
    inverse_product,
    point,
)


def small_intervals():
    return [Interval(a, b) for a, b in combinations_with_replacement(range(-3, 4), 2)]


def test_exhaustive_small_interval_arithmetic_and_inverse():
    comparisons = {
        "slt": operator.lt,
        "sgt": operator.gt,
        "sle": operator.le,
        "sge": operator.ge,
        "eq": operator.eq,
        "ne": operator.ne,
    }
    for x, y in product(small_intervals(), repeat=2):
        pairs = list(product(range(x.lo, x.hi + 1), range(y.lo, y.hi + 1)))
        assert x.below(x.join(y)) and y.below(x.join(y))
        for a, b in pairs:
            assert (x + y).contains(a + b)
            assert (x - y).contains(a - b)
            assert (x * y).contains(a * b)
            left, right = inverse_product(x, y, point(a * b))
            assert left.contains(a) and right.contains(b)
        for op, predicate in comparisons.items():
            result = compare(op, x, y)
            left, right = constrain(op, x, y)
            for a, b in pairs:
                holds = predicate(a, b)
                assert result.contains(int(holds))
                if holds:
                    assert left.contains(a) and right.contains(b)
        for c in (1, 2, 5):
            for a in range(x.lo, x.hi + 1):
                assert x.div(c).contains(int(a / c))
                assert x.rem(c).contains(a - int(a / c) * c)


def test_large_integers_and_infinite_endpoints():
    big = 10**500
    assert TOP * ZERO == ZERO
    assert TOP + point(big) == TOP
    assert Interval(-inf, 0) * Interval(1, big) == Interval(-inf, 0)
    assert Interval(-inf, -2) * Interval(-inf, -3) == Interval(6, inf)
    assert Interval(-inf, -2).div(2) == Interval(-inf, -1)
    assert point(-big).div(3) == point(-(big // 3))
    assert point(-big).rem(3) == point(-1)
    assert inverse_product(Interval(1, inf), TOP, Interval(1, inf))[1] == Interval(1, inf)
    assert inverse_product(TOP, point(-2), Interval(-7, 5))[0] == Interval(-2, 3)


def test_widen_narrow_and_unwritten_lattice():
    thresholds = [-inf, -1, 0, 1, 8, inf]
    old = Interval(0, 1)
    assert EMPTY.widen(old, thresholds) == old
    assert old.widen(Interval(-3, 2), thresholds) == Interval(-inf, 8)
    assert Interval(0, 8).narrow(Interval(0, 6), thresholds) == Interval(0, 6)
    assert Interval(0, 6).narrow(Interval(2, 4), thresholds) == Interval(2, 6)
    for x, y in product(small_intervals(), repeat=2):
        wide = x.widen(x.join(y), thresholds)
        assert x.below(wide) and y.below(wide)
        narrow = wide.narrow(y, thresholds)
        assert y.below(narrow) and narrow.below(wide)
    assert Cell().value == ZERO
    assert Cell(True, ONE).restrict(ONE) == Cell(False, ONE)
    assert Cell(True, ONE).restrict(ZERO) == Cell()
    assert Cell(False, ONE).restrict(ZERO).value.empty
    state = State({}, {"x": ONE})
    assert state.below(State({}, {}))
    assert not State({}, {}).below(state)
