"""Orchestration: only verified invariants or concrete executions justify a verdict."""

from dataclasses import asdict
from time import perf_counter

from .concrete import replay
from .inputs import validate_pair
from .spec import InvalidInput, Options, Program, Ranges


def check(
    program: Program,
    ranges: Ranges,
    options: Options = Options(),
    engine: str = "auto",
) -> dict:
    """Check one verified LLVM module with already parsed ranges."""
    if engine not in ("auto", "abstract", "symbolic", "both"):
        raise InvalidInput(f"未知分析引擎 {engine}")
    start = perf_counter()
    result = {"options": asdict(options), "engine": engine}

    def finish(status, reason):
        result.update(status=status, reason=reason, elapsed_s=perf_counter() - start)
        return result

    safe = False
    if engine != "symbolic":
        from .abstract import analyze
        from .abstract.certificate import consistent

        proof = analyze(program, ranges, options)
        result["abstract"] = proof
        safe = proof["status"] == "SAFE"
        if (safe or proof["verified"]) and not consistent(program, proof):
            return finish("INTERNAL_ERROR", "上近似结论与分区或证明条件冲突")
        if engine == "abstract" or (safe and engine == "auto"):
            return finish(proof["status"], proof["reason"])

    from .symbolic import search

    abstract = result.get("abstract", {})
    regions = abstract.get("regions", {})
    preferred = frozenset(
        regions[key]["object"] if key in regions else key for key in abstract.get("overlap", ())
    )
    symbolic = search(program, ranges, options, preferred)
    inputs = symbolic.pop("inputs")
    query = symbolic.pop("query", None)
    result["symbolic"] = symbolic
    if inputs is None:
        if safe:
            return finish("SAFE", result["abstract"]["reason"])
        return finish("UNKNOWN", symbolic["reason"])

    result["inputs"] = inputs
    try:
        validate_pair(program, ranges, inputs)
    except InvalidInput as exc:
        result["query"] = query
        return finish("INTERNAL_ERROR", f"模型不满足参数约束：{exc}")
    trace = replay(program, inputs, options)
    result.update(trace)
    if not trace["violation"] or safe:
        result["query"] = query
        reason = "重放结果与安全证明冲突" if safe else "求解器模型未能重现违规读"
        return finish("INTERNAL_ERROR", reason)
    return finish("BUG", "第二轮在本轮首次写入前读到非零持久值，已连续重放确认")
