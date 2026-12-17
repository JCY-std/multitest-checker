"""Compact, source-oriented CLI output. JSON keeps the full evidence."""

from .numbers import decimal


def _where(loc):
    return f"{loc['line']}:{loc['column']}"


def _outcome(run):
    if run["status"] != "returned":
        return "截断于 " + run["status"]
    return "void" if run["result"] is None else decimal(run["result"])


def _arguments(inputs):
    args = []
    for name, value in inputs.items():
        if isinstance(value, dict):
            entries = [f"[{k}]={decimal(v)}" for k, v in value["values"].items()]
            value = "{" + ", ".join([f"默认 {decimal(value['default'])}", *entries]) + "}"
        else:
            value = decimal(value)
        args.append(f"{name}={value}")
    return ", ".join(args)


def render(report: dict) -> str:
    lines = [f"{report['status']}  {report['reason']}"]
    if report["status"] != "BUG" and (proof := report.get("abstract")):
        if proof["verified"]:
            for name, meaning in [("R", "可能在写前读取"), ("D", "正常返回时可能非零")]:
                objects = ", ".join(proof[name])
                lines.append(f"  {name} 的上近似（{meaning}） = {{{objects}}}")
            overlap = proof["overlap"]
            if overlap:
                lines.append("  可能重叠的对象  " + ", ".join(overlap))
            lines.append(f"  已检查 {len(proof['checks'])} 条方程依赖")
        elif report["engine"] != "abstract":
            lines.append(f"  上近似  {proof['reason']}")
        if proof["verified"] and proof["overlap"]:
            # Give one source location per suspect, even when the analysis
            # cannot produce concrete inputs. Do not label these reads as bugs.
            pending = set(proof["overlap"])
            for read in proof["reads"]:
                name = read.get("region", read["object"])
                if read["U"] and read["location"] and name in pending:
                    lines.append(
                        f"  可能在写前读取 {name}  {report['source']}:{_where(read['location'])}"
                    )
                    pending.discard(name)
    if event := report.get("violation"):
        for i, inputs in enumerate(report["inputs"], 1):
            lines.append(f"  第 {i} 轮  solve({_arguments(inputs)})")
        index = "" if event["index"] is None else f"[{decimal(event['index'])}]"
        lines.append(f"  残留值  {event['object']}{index} = {decimal(event['value'])}")
        for key, label in [("write", "首轮末次写"), ("read", "次轮违规读")]:
            site = event[key]
            lines.append(
                f"  {label}  {report['source']}:{_where(site)}  {site['text']}"
                f"  ({' → '.join(site['stack'])})"
            )
        comparison = report.get("comparison", {})
        if "cold" in comparison:
            lines.append(
                f"  次轮返回值  连续调用 {_outcome(comparison['continuous'])}，"
                f"冷启动 {_outcome(comparison['cold'])}"
            )
    if report["status"] == "UNKNOWN" and (search := report.get("symbolic")):
        stats = search["stats"]
        for key, count in stats["cutoffs"].items():
            limit = report["options"].get(key)
            bound = key if limit is None else f"{key}={decimal(limit)}"
            loc = stats["cutoff_locations"].get(key)
            site = f"，首次在 {report['source']}:{_where(loc)}" if loc else ""
            lines.append(f"  搜索截断  {bound}，共 {count} 次{site}")
    return "\n".join(lines)
