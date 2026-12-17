from itertools import combinations_with_replacement, product
from math import inf
import operator

import pytest

from multitest.abstract.arrays import MAX_CUTS, Layout, Region, build_layout
from multitest.abstract.domain import (
    EMPTY,
    ONE,
    TOP,
    ZERO,
    Cell,
    Interval,
    State,
    Unverified,
    compare,
    constrain,
    inverse_product,
    point,
)
from multitest.frontend import compile_source
from multitest.numbers import MAX_BITS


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


def test_partition_budget_and_unbounded_tails():
    writes = "".join(f"a[{k}]=1;" for k in range(200, 100, -2))
    program = compile_source("int a[100000];void solve(void){a[-7]=1;" + writes + "}")
    layout = build_layout(program, {}, lambda: None)
    (base,) = program.globals
    regions = layout.partitions[base]
    assert layout.valid(program) and len(regions) <= MAX_CUTS + 1
    assert layout.targets(base, EMPTY) == ()
    assert layout.targets(base, TOP) == regions
    assert regions[0].lo == -inf and regions[-1].hi == inf
    assert all(x.hi + 1 == y.lo for x, y in zip(regions, regions[1:]))
    for index in (-7, 0, 15, 102):
        assert layout.targets(base, point(index)) == (Region(base, index, index),)
    # Cuts are chosen in numeric order, not in instruction order.
    assert layout.targets(base, point(200)) == (regions[-1],)
    assert layout.targets(base, point(-(10**100))) == (regions[0],)


def test_optional_cut_overflow_does_not_discard_an_index():
    program = compile_source("int a[1];int solve(int i){return a[i];}")
    (base,) = program.globals
    limit = (1 << MAX_BITS) - 1
    for i in (limit, -limit):
        layout = build_layout(program, {"i": (i, i)}, lambda: None)
        assert layout.valid(program)
        (region,) = layout.targets(base, point(i))
        assert region.lo < i < region.hi


def test_region_lattice_and_mismatched_keys():
    (base,) = compile_source("int a[1];void solve(void){}").globals
    region = Region(base, 0, 0)
    cold = State({region: Cell()}, {})
    written = State({region: Cell(False, ONE)}, {})
    joined = cold.combine(written, Interval.join)
    assert cold.below(joined) and written.below(joined)
    assert joined.memory[region] == Cell().weak_store(ONE) == Cell(True, ONE)
    assert Cell(False, ONE).weak_store(ZERO) == Cell(False, Interval(0, 1))
    assert not State({}, {}).below(cold)
    with pytest.raises(Unverified):
        cold.combine(State({}, {}), Interval.join)


@pytest.mark.parametrize("fault", ["gap", "overlap", "no_tail", "wrong_base"])
def test_layout_rejects_incomplete_or_overlapping_partitions(fault):
    program = compile_source("int a[1];int g;void solve(void){}")
    base, other = program.globals
    middle = {
        "gap": (),
        "overlap": (Region(base, 0, 1),),
        "no_tail": (Region(base, 0, 0),),
        "wrong_base": (Region(other, 0, 0),),
    }[fault]
    regions = (Region(base, -inf, -1), *middle, Region(base, 1, inf))
    assert not Layout({base: regions[1:] if fault == "no_tail" else regions}).valid(program)
