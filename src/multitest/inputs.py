"""Strict JSON input contracts and replay provenance."""

import hashlib
import json
import re
from pathlib import Path

from .numbers import decimal, parse_integer
from .spec import Inputs, InvalidInput, Program, Ranges


def _object(pairs):
    result = {}
    for name, val in pairs:
        if name in result:
            raise InvalidInput(f"JSON 键重复：{name}")
        result[name] = val
    return result


def load_json(path: Path):
    try:
        return json.loads(
            path.read_text(encoding="utf-8-sig"), object_pairs_hook=_object, parse_int=parse_integer
        )
    except ValueError as exc:
        raise InvalidInput(f"{path}：{exc}") from exc


def dump_json(data) -> str:
    try:
        return json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
    except ValueError as exc:
        if "integer string conversion" not in str(exc):
            raise

    # Keep JSON *numbers* even above CPython's decimal conversion limit. Use
    # the standard encoder for strings and do not relax interpreter settings.
    def encode(obj):
        if type(obj) is int:
            return decimal(obj)
        if isinstance(obj, dict):
            return "{" + ",".join(encode(k) + ":" + encode(v) for k, v in obj.items()) + "}"
        if isinstance(obj, (list, tuple)):
            return "[" + ",".join(map(encode, obj)) + "]"
        return json.dumps(obj, ensure_ascii=False, allow_nan=False)

    return encode(data)


def _keys(obj, expected, label):
    if not isinstance(obj, dict):
        raise InvalidInput(f"{label} 必须为 JSON 对象")
    if set(obj) != set(expected):
        missing = sorted(set(expected) - set(obj))
        extra = sorted(set(obj) - set(expected))
        raise InvalidInput(f"{label} 字段不匹配，缺少 {missing}，多余 {extra}")


def parse_ranges(program: Program, data: dict) -> Ranges:
    args = [arg.name for arg in program.solve.args]
    _keys(data, args, "参数范围")
    ranges = {}
    for name in args:
        entry = data[name]
        if not isinstance(entry, list) or len(entry) != 2:
            raise InvalidInput(f"{name} 的范围应为 [下界, 上界]")
        a, b = entry
        if type(a) is not int or type(b) is not int or a > b:
            raise InvalidInput(f"{name} 需要有效的整数闭区间")
        ranges[name] = (a, b)
    return ranges


def validate_pair(program: Program, ranges: Ranges, pair: list[Inputs]) -> None:
    """Validate all explicit entries, including ones not eventually accessed."""
    if not isinstance(pair, list) or len(pair) != 2:
        raise InvalidInput("inputs 应当包含恰好两组参数")
    for number, inputs in enumerate(pair, 1):
        _keys(inputs, ranges, f"第 {number} 轮参数")
        for name, (lo, hi) in ranges.items():
            val = inputs[name]
            if name in program.input_arrays:
                _keys(val, ("default", "values"), name)
                values = val["values"]
                if not isinstance(values, dict) or not all(
                    isinstance(k, str) and re.fullmatch(r"0|-?[1-9][0-9]*", k) for k in values
                ):
                    raise InvalidInput(f"{name}.values 必须是以十进制整数为下标的对象")
                entries = (val["default"], *values.values())
            else:
                entries = (val,)
            for item in entries:
                if type(item) is not int or not lo <= item <= hi:
                    raise InvalidInput(f"第 {number} 轮 {name} 的值超出整数范围或类型错误")


def fingerprint(source: str, ranges: Ranges) -> dict:
    config = json.dumps(
        {k: [decimal(lo), decimal(hi)] for k, (lo, hi) in ranges.items()},
        sort_keys=True,
        separators=(",", ":"),
    )
    return {
        "source_sha256": hashlib.sha256(source.encode("utf-8")).hexdigest(),
        "ranges_sha256": hashlib.sha256(config.encode("utf-8")).hexdigest(),
    }
