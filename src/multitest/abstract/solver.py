"""Worklist ascent and descent over the same interprocedural equations."""

import heapq
from collections import Counter
from time import perf_counter

from ..spec import Options, Program, Ranges
from .certificate import Unverified, collect, verify
from .domain import join
from .equations import Equations


class Worklist:
    def __init__(self, system, seeds):
        self.order = system.order
        self.rank = {p: i for i, p in enumerate(self.order)}
        self.queue = []
        self.pending = set()
        self.add(seeds)

    def add(self, points):
        for p in points:
            if p not in self.pending:
                self.pending.add(p)
                heapq.heappush(self.queue, self.rank[p])

    def __iter__(self):
        while self.queue:
            p = self.order[heapq.heappop(self.queue)]
            self.pending.remove(p)  # Its own update may schedule it again.
            yield p


def ascend(system, stats, check_time):
    solution = dict.fromkeys(system.order)
    growth = Counter()
    work = Worklist(system, [system.root])
    for p in work:
        check_time()
        stats["ascend_steps"] += 1
        old = solution[p]
        value = join(old, system.rhs(p, solution))
        if value == old:
            continue
        if p in system.widen and growth[p] >= 2:
            value = old.combine(value, lambda a, b: a.widen(b, system.thresholds))
            stats["widenings"] += 1
        solution[p] = value
        growth[p] += 1
        work.add(system.users[p])
    return solution


def descend(system, ascending, slack, stats, check_time):
    # Entries in 'ascending' are never mutated. A failed descent can roll back.
    solution = ascending.copy()
    thresholds = frozenset(system.thresholds)
    work = Worklist(system, slack)
    for p in work:
        check_time()
        stats["narrow_steps"] += 1
        old = solution[p]
        value = system.rhs(p, solution)  # All predecessors, without joining old.
        if value is not None and not value.below(old):
            raise Unverified(f"变窄时方程右侧超出原界 {p}")
        if p in system.widen and value is not None:
            value = old.combine(value, lambda a, b: a.narrow(b, thresholds), descending=True)
        if value != old:
            stats["narrow_updates"] += 1
            solution[p] = value
            work.add(system.users[p])
    return solution


def _solve(program, ranges, options, stats, check_time):
    check_time()
    system = Equations(program, ranges, options, check_time)
    stats.update(
        nodes=len(system.order),
        contexts=len(system.contexts),
        edges=sum(map(len, system.incoming.values())),
        widening_points=len(system.widen),
    )
    ascending = ascend(system, stats, check_time)
    slack, checks = verify(system, ascending, check_time)
    stats["checks"] += len(checks)
    report = collect(system, ascending, checks, check_time)
    if not options.narrowing or not slack:
        return report
    try:
        solution = descend(system, ascending, slack, stats, check_time)
        _, checks = verify(system, solution, check_time)
        stats["checks"] += len(checks)
        return collect(system, solution, checks, check_time)
    except (TimeoutError, Unverified, MemoryError) as exc:
        stats["narrow_fallback"] = True
        stats["fallback_reason"] = str(exc) or type(exc).__name__
        return report


def analyze(program: Program, ranges: Ranges, options: Options = Options()) -> dict:
    """Return SAFE only for a verified solution with disjoint R and D."""
    start = perf_counter()
    deadline = start + options.abstract_timeout_s
    stats = {
        "nodes": 0,
        "edges": 0,
        "contexts": 0,
        "widening_points": 0,
        "ascend_steps": 0,
        "widenings": 0,
        "narrow_steps": 0,
        "narrow_updates": 0,
        "narrow_fallback": False,
        "checks": 0,
    }

    def check_time():
        if perf_counter() >= deadline:
            raise TimeoutError("上近似超时")

    def unknown(reason):
        return {
            "status": "UNKNOWN",
            "verified": False,
            "R": [],
            "D": [],
            "overlap": [],
            "reason": reason,
            "invariants": [],
            "reads": [],
            "writes": [],
            "returns": [],
            "checks": [],
        }

    if program.arrays:
        result = unknown("持久数组不适用标量上近似")
    elif options.context_depth not in (0, 1, 2) or options.filter_rounds < 0:
        result = unknown("上下文深度应为 0、1 或 2，条件过滤轮数应非负")
    else:
        try:
            result = _solve(program, ranges, options, stats, check_time)
        except (TimeoutError, Unverified, MemoryError) as exc:
            result = unknown(str(exc) or "上近似内存不足")
    stats["elapsed_s"] = perf_counter() - start
    return {**result, "stats": stats}
