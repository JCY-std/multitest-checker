"""Validate analysis settings and replay budgets from JSON files."""

from dataclasses import asdict, dataclass
import math
from pathlib import Path

from .inputs import load_json
from .spec import InvalidInput, Options

REPLAY_KEYS = ("loop_bound", "call_depth", "steps_per_call")
ENGINES = ("auto", "abstract", "symbolic", "both")
STRATEGIES = ("paired", "direct")
DEFAULTS = dict(asdict(Options(compare=True)), engine="auto", simplify=True)
del DEFAULTS["explain"]  # SSA details are included automatically in JSON reports.


@dataclass(frozen=True)
class Settings:
    options: Options
    engine: str
    simplify: bool


def _validated(key, value):
    default = DEFAULTS[key]
    if isinstance(default, bool):
        if type(value) is not bool:
            raise InvalidInput(f"{key} 应为 true 或 false")
    elif isinstance(default, int):
        if type(value) is not int or value < 0:
            raise InvalidInput(f"{key} 应为非负整数")
    elif isinstance(default, float):
        if type(value) not in (int, float) or value < 0:
            raise InvalidInput(f"{key} 应为非负有限数值")
        try:
            if math.isfinite(value):
                return float(value)
        except OverflowError:
            pass
        raise InvalidInput(f"{key} 应为非负有限数值")
    else:
        choices = ENGINES if key == "engine" else STRATEGIES
        if value not in choices:
            raise InvalidInput(f"{key} 应为 {' / '.join(choices)}")
    return value


def settings(path: Path | None, saved=None, *, include_ssa=False) -> Settings:
    # A witness can supply replay limits, never select an engine or change output.
    values = DEFAULTS.copy()
    if saved:
        values.update({key: saved[key] for key in REPLAY_KEYS if key in saved})
    if path:
        config = load_json(path)
        if not isinstance(config, dict):
            raise InvalidInput("分析设置应为 JSON 对象")
        unknown = config.keys() - DEFAULTS.keys()
        if unknown:
            raise InvalidInput("未知分析设置 " + ", ".join(sorted(unknown)))
        values.update(config)
    values = {k: _validated(k, v) for k, v in values.items()}
    engine = values.pop("engine")
    simplify = values.pop("simplify")
    options = Options(explain=include_ssa, **values)
    if options.context_depth > 2 or options.seed >= 2**32:
        raise InvalidInput("context_depth 应为 0 到 2，seed 应为无符号 32 位整数")
    if options.call_depth < 1:
        raise InvalidInput("call_depth 至少为 1（根帧）")
    return Settings(options, engine, simplify)
