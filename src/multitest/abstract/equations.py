"""Finite call-string expansion of block and return-summary equations."""

from collections import defaultdict, deque
from dataclasses import dataclass
from math import inf

from llvmlite import ir

from . import transfer
from .arrays import build_layout
from .domain import Cell, Interval, State, Unverified, join


@dataclass(frozen=True)
class Point:
    function: ir.Function
    context: tuple
    block: ir.Block | None = None  # None denotes the normal-return summary.
    offset: int = 0

    def __str__(self):
        calls = ",".join(f"{c.parent.function.name}:%{c.name}" for c in self.context)
        place = "return" if self.block is None else f"%{self.block.name}+{self.offset}"
        return f"{self.function.name}[{calls}]/{place}"


@dataclass(frozen=True)
class Edge:
    source: Point | None
    kind: str
    summary: Point | None = None  # A resume equation reads *two* points.


def _postorder(graph):
    """Iterative DFS to avoid imposing Python's recursion limit on the CFG."""
    seen = set()
    for start in graph:
        if start in seen:
            continue
        seen.add(start)
        stack = [(start, iter(graph[start]))]
        while stack:
            vertex, successors = stack[-1]
            child = next(successors, None)
            if child is None:
                stack.pop()
                yield vertex
            elif child not in seen:
                seen.add(child)
                stack.append((child, iter(graph[child])))


def cyclic_vertices(graph):
    """Kosaraju SCCs. Keep self-loops as well as nontrivial components."""
    predecessors = {v: [] for v in graph}
    for v in graph:
        for w in graph[v]:
            predecessors[w].append(v)
    seen, cyclic = set(), set()
    for start in reversed(list(_postorder(graph))):
        if start in seen:
            continue
        stack, component = [start], {start}
        while stack:
            for v in predecessors[stack.pop()]:
                if v not in seen and v not in component:
                    component.add(v)
                    stack.append(v)
        seen.update(component)
        if len(component) > 1 or start in graph[start]:
            cyclic.update(component)
    return cyclic


class Equations:
    def __init__(self, program, ranges, options, check_time):
        self.program, self.ranges, self.options = program, ranges, options
        self.root = Point(program.solve, (), program.solve.entry_basic_block)
        self.layout = build_layout(program, ranges, check_time)
        if not self.layout.valid(program):
            raise Unverified("持久数组分区未完整覆盖整数下标")
        self.seed = State(
            {key: Cell() for key in self.layout.locations(program)},
            {
                a: Interval(*ranges[a.name])
                for a in program.solve.args
                if a.name not in program.input_arrays
            },
        )
        self.incoming = defaultdict(list)
        self.incoming[self.root].append(Edge(None, "seed"))
        self.segments = {}
        constants = {0}
        for lo, hi in ranges.values():
            constants.update((lo, hi))
        calls = defaultdict(set)
        todo = deque([(program.solve, ())])
        self.contexts = set(todo)
        while todo:
            function, context = todo.popleft()
            calls.setdefault(function, set())
            exit_point = Point(function, context)
            self.incoming.setdefault(exit_point, [])
            for block in function.blocks:
                check_time()
                start, body = 0, []
                for i, inst in enumerate(block.instructions):
                    constants.update(
                        int(x.constant) for x in inst.operands if isinstance(x, ir.Constant)
                    )
                    op = inst.opname
                    if op == "phi":
                        continue  # Applied on the incoming edge.
                    if op != "call" and inst is not block.terminator:
                        body.append(inst)
                        continue
                    p = Point(function, context, block, start)
                    self.incoming.setdefault(p, [])
                    self.segments[p] = (body, inst)
                    if op == "call":
                        depth = options.context_depth
                        child = (*context, inst)[-depth:] if depth else ()
                        callee = inst.callee
                        calls[function].add(callee)
                        if (callee, child) not in self.contexts:
                            self.contexts.add((callee, child))
                            todo.append((callee, child))
                        entry = Point(callee, child, callee.entry_basic_block)
                        resume = Point(function, context, block, i + 1)
                        self.incoming[entry].append(Edge(p, "call"))
                        self.incoming[resume].append(Edge(p, "resume", Point(callee, child)))
                        start, body = i + 1, []
                    elif op == "br":
                        branches = ("jump",) if len(inst.operands) == 1 else ("true", "false")
                        targets = inst.operands[-len(branches) :]
                        for kind, target in zip(branches, targets, strict=True):
                            self.incoming[Point(function, context, target)].append(Edge(p, kind))
                    elif op in ("ret", "ret void"):
                        self.incoming[exit_point].append(Edge(p, "return"))
                    elif op != "unreachable":
                        raise ValueError(f"Unknown terminator: {inst}")

        self.thresholds = sorted({-inf, inf} | {x + d for x in constants for d in (-1, 0, 1)})
        self.users = {p: {} for p in self.incoming}  # ordered sets
        for target, edges in self.incoming.items():
            for edge in edges:
                for source in (edge.source, edge.summary):
                    if source is not None:
                        self.users[source][target] = None
        self.order = list(reversed(list(_postorder(self.users))))
        recursive = cyclic_vertices(calls)
        headers = {loop.header for loop in program.loops}
        self.widen = {
            p
            for p in self.order
            if p.offset == 0
            and (
                p.block in headers
                or p.function in recursive
                and p.block in (None, p.function.entry_basic_block)
            )
        }
        # Check the actual dependency graph, including return-only cycles.
        remaining = {
            p: [q for q in targets if q not in self.widen]
            for p, targets in self.users.items()
            if p not in self.widen
        }
        self.widen.update(cyclic_vertices(remaining))

    def contribution(self, target, edge, solution):
        source = edge.source
        if source is None:
            return self.seed
        if solution[source] is None or (edge.summary and solution[edge.summary] is None):
            return None
        body, last = self.segments[source]
        state = transfer.execute(body, solution[source], self.ranges, self.layout)
        if edge.kind == "call":
            return transfer.call_input(state, last)
        if edge.kind == "resume":
            return transfer.resume(state, last, solution[edge.summary])
        if edge.kind == "return":
            return transfer.summary(state, last)
        if edge.kind != "jump":
            state = transfer.branch(
                state,
                body,
                last.operands[0],
                edge.kind == "true",
                self.ranges,
                self.options.filter_rounds,
            )
            if state is None:
                return None
        return transfer.enter_block(state, source.block, target.block)

    def rhs(self, target, solution):
        result = None
        for edge in self.incoming[target]:
            result = join(result, self.contribution(target, edge, solution))
        return result
