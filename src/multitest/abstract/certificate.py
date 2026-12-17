"""Recompute all proof obligations and observable events from a final solution."""

from math import inf

from llvmlite import ir

from .arrays import Layout, Region
from .domain import ZERO, Cell, Unverified, join
from .transfer import execute


def consistent(program, proof):
    """Cross-check the public location labels and verdict before dispatch."""
    if not proof["verified"]:
        return False
    arrays = {g.name: g for g in program.globals if isinstance(g.value_type, ir.ArrayType)}
    labels = {g.name for g in program.globals if g.name not in arrays}
    partitions = {base: [] for base in arrays.values()}
    regions = proof.get("regions", {})
    if not isinstance(regions, dict):
        return False
    for label, entry in regions.items():
        if not isinstance(entry, dict) or entry.keys() != {"object", "lo", "hi"}:
            return False
        if not isinstance(entry["object"], str):
            return False
        base = arrays.get(entry["object"])
        lo, hi = entry["lo"], entry["hi"]
        if base is None or any(x is not None and type(x) is not int for x in (lo, hi)):
            return False
        region = Region(base, -inf if lo is None else lo, inf if hi is None else hi)
        if label != region.name or label in labels:
            return False
        partitions[base].append(region)
        labels.add(label)
    # JSON object order carries no meaning. In particular, a[10] may precede a[2].
    layout = Layout({g: tuple(sorted(rs, key=lambda r: r.lo)) for g, rs in partitions.items()})
    if not layout.valid(program):
        return False
    reads, dirty = set(proof["R"]), set(proof["D"])
    overlap = reads & dirty
    return (
        (reads | dirty) <= labels
        and set(proof["overlap"]) == overlap
        and (proof["status"] == "SAFE") == (not overlap)
    )


def verify(system, solution, check_time):
    """Check each contribution separately, including seed and both call edges."""
    if not system.layout.valid(system.program):
        raise Unverified("持久数组分区未完整覆盖整数下标")
    keys = set(system.layout.locations(system.program))
    if system.seed.memory != dict.fromkeys(keys, Cell()):
        raise Unverified("冷启动持久位置或初值不完整")
    # Check every state before using any of them as an input to an edge.
    for p in system.order:
        check_time()
        state = solution[p]
        if state is not None and state.memory.keys() != keys:
            raise Unverified(f"持久位置不完整 {p}")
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

    def observe(inst, obj, cell, index=None):
        check_time()
        read = inst.opname == "load"
        if read and cell.unwritten:
            R.add(obj)
        record = {
            "point": str(p),
            "object": obj.name,
            "location": location(inst),
            **_cell(cell),
            "interval": str(cell.value),
        }
        if isinstance(obj, Region):
            record.update(object=obj.base.name, region=obj.name, index_interval=str(index))
        (reads if read else writes).append(record)

    for p in system.order:
        check_time()
        value = solution[p]
        invariants.append(_invariant(system, p, value))
        if value is None or p.block is None:
            continue
        body, last = system.segments[p]
        if last.opname == "unreachable":
            raise Unverified(f"可达的 unreachable 指令 {p}")
        state = execute(body, value, system.ranges, system.layout, observe)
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
                D.update(g for g, c in state.memory.items() if not c.written.below(ZERO))

    def labels(keys):
        return [key.name for key in system.seed.memory if key in keys]

    overlap = labels(R & D)
    report = {
        "status": "UNKNOWN" if overlap else "SAFE",
        "verified": True,
        "R": labels(R),
        "D": labels(D),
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
    if system.layout.partitions:
        report["regions"] = {
            key.name: key.as_dict() for key in system.seed.memory if isinstance(key, Region)
        }
    check_time()
    return report
