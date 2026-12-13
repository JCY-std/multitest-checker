"""Optional bounded reduction of an already replayed pair, independent of Z3."""

from dataclasses import replace

from .concrete import replay
from .spec import Options, Program, Ranges


def _site(event):
    if not event:
        return None
    read = event["read"]
    return event["object"], event["index"], read["function"], read["line"], read["column"]


def simplify(program: Program, ranges: Ranges, opts: Options, report: dict) -> None:
    """Prefer default arrays and scalar values near zero. Never change the alarm site."""
    target = _site(report["violation"])
    original = report["inputs"]
    pair = list(original)
    attempts = 0
    budget = 100_000
    # First remove *all* exceptions at once. Changing only one character
    # may destroy a match even though a uniform alphabet would preserve it.
    edits = [(None, None, None)]
    for i, inputs in enumerate(original):
        for name, arg in inputs.items():
            if isinstance(arg, dict):
                edits.extend((i, name, idx) for idx in arg["values"])
            else:
                edits.append((i, name, None))

    for i, name, idx in edits:
        if attempts >= 64 or budget <= 0:
            break
        if i is None:
            candidate = [
                {
                    k: {"default": v["default"], "values": {}} if isinstance(v, dict) else v
                    for k, v in row.items()
                }
                for row in pair
            ]
        else:
            candidate = list(pair)
            row = candidate[i] = pair[i].copy()
            if idx is None:
                lo, hi = ranges[name]
                row[name] = min(hi, max(lo, 0))
            else:
                array = row[name]
                values = array["values"].copy()
                values.pop(idx, None)
                row[name] = {"default": array["default"], "values": values}
        if candidate == pair:
            continue
        attempts += 1
        limits = replace(opts, compare=False, steps_per_call=min(budget, opts.steps_per_call))
        try:
            trial = replay(program, candidate, limits)
        except MemoryError:
            break
        budget -= sum(r["steps"] for r in trial["rounds"])
        if _site(trial["violation"]) == target:
            pair = candidate

    report["simplification"] = {"attempts": attempts, "changed": pair != original}
    if pair != original:
        evidence = replay(program, pair, opts)
        if _site(evidence["violation"]) != target:
            raise RuntimeError("simplified input lost its first violation")
        report.update(inputs=pair, original_inputs=original, **evidence)
