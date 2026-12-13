"""Recompute all proof obligations and observable events from a final solution."""

from llvmlite import ir

from .domain import ZERO, join
from .transfer import execute


class Unverified(Exception):
    """A proposed post-fixpoint has not passed validation."""


def verify(system, solution, check_time):
    """Check each contribution separately, including seed and both call edges."""
    slack, checks = [], []
    for p in system.order:
        check_time()
        bound = solution[p]
        total = None
        for edge in system.incoming[p]:
            value = system.contribution(p, edge, solution)
            if value is not None and not value.below(bound):
                raise Unverified(f"不满足覆盖条件 {edge.source} → {p} ({edge.kind})")
            total = join(total, value)
            record = {
                "source": str(edge.source) if edge.source else "cold",
                "target": str(p),
                "kind": edge.kind,
                "verified": True,
            }
            if edge.summary:
                record["summary"] = str(edge.summary)
            checks.append(record)
        if total != bound:
            slack.append(p)
    return slack, checks


def _cell(cell):
    return {"U": cell.unwritten, "J": str(cell.written)}


def _memory(state):
    return {g.name: _cell(c) for g, c in state.memory.items()}


def _invariant(system, p, state):
    record = {"point": str(p), "widening": p in system.widen, "reachable": state is not None}
    if state is not None:
        record["globals"] = _memory(state)
        slots = sorted(state.frame.items(), key=lambda item: item[0].name)
        record["locals"] = {
            k.name: str(v) for k, v in slots if isinstance(k, ir.instructions.AllocaInstr)
        }
        if system.options.explain:
            record["values"] = {
                k.name: str(v) for k, v in slots if not isinstance(k, ir.instructions.AllocaInstr)
            }
    return record


def collect(system, solution, checks, check_time):
    reads, writes, returns, invariants = [], [], [], []
    R, D = set(), set()

    def location(inst):
        at = system.program.locations.get(inst)
        return at.as_dict() if at else None

    def observe(inst, obj, cell):
        read = inst.opname == "load"
        if read and cell.unwritten:
            R.add(obj.name)
        (reads if read else writes).append(
            {
                "point": str(p),
                "object": obj.name,
                "location": location(inst),
                **_cell(cell),
                "interval": str(cell.value),
            }
        )

    for p in system.order:
        check_time()
        value = solution[p]
        invariants.append(_invariant(system, p, value))
        if value is None or p.block is None:
            continue
        body, last = system.segments[p]
        if last.opname == "unreachable":
            raise Unverified(f"可达的 unreachable 指令 {p}")
        state = execute(body, value, system.ranges, observe)
        if last.opname in ("ret", "ret void"):
            root = p.function is system.program.solve
            returns.append(
                {
                    "point": str(p),
                    "location": location(last),
                    "globals": _memory(state),
                    "root": root,
                }
            )
            if root:
                D.update(g.name for g, c in state.memory.items() if not c.written.below(ZERO))

    overlap = sorted(R & D)
    return {
        "status": "UNKNOWN" if overlap else "SAFE",
        "verified": True,
        "R": sorted(R),
        "D": sorted(D),
        "overlap": overlap,
        "reason": (
            "上近似存在交集，尚不能确认错误"
            if overlap
            else "所有边的覆盖条件均成立，R 与 D 的上近似不相交"
        ),
        "invariants": invariants,
        "checks": checks,
        "reads": reads,
        "writes": writes,
        "returns": returns,
    }
