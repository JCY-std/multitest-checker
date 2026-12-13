"""Installed command behavior, independent replay and strict input checking."""

import json
from pathlib import Path

import pytest

from multitest.cli import main
from multitest.frontend import compile_source
from multitest.inputs import load_json, parse_ranges, validate_pair
from multitest.spec import InvalidInput

EXAMPLES = Path(__file__).parents[1] / "examples"


@pytest.mark.parametrize("name", ["kmp", "dsu", "dijkstra"])
def test_simplification_preserves_first_read(capsys, name):
    src = EXAMPLES / (name + ".c")
    report = cli(capsys, src, code=1)
    assert report["simplification"]["attempts"] <= 64
    if "original_inputs" in report:
        from multitest.concrete import replay
        from multitest.simplify import _site

        p = compile_source(src.read_text(encoding="utf8"))
        original = replay(p, report["original_inputs"])
        assert _site(original["violation"]) == _site(report["violation"])
    assert report["comparison"]["continuous"]["status"] == "returned"


def cli(capsys, *args, code):
    result = main([str(arg) for arg in args] + ["--json", "-"])
    captured = capsys.readouterr()
    assert result == code, captured.out + captured.err
    return json.loads(captured.out)


def config(tmp_path, **settings):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps(settings), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    "name,obj,index,value,expected",
    [("kmp", "pat", 2, 1, 2), ("dijkstra", "dis", 2, 2, 2), ("dsu", "fa", 0, 1, 0)],
)
def test_handwritten_replay(capsys, name, obj, index, value, expected):
    file = name + ".c"
    witness = EXAMPLES / "witnesses" / (name + ".json")
    report = cli(capsys, EXAMPLES / file, "--replay", witness, code=1)
    event = report["violation"]
    assert (event["object"], event["index"], event["value"]) == (obj, index, value)
    assert report["comparison"]["continuous"]["result"] == 1
    assert report["comparison"]["cold"]["result"] == expected


def test_json_round_trip(tmp_path, capsys):
    src = tmp_path / "多测.c"
    src.write_text("int g; int solve(int n){int old=g; g=n; return old;}", encoding="utf8")
    ranges = src.with_suffix(".json")
    ranges.write_text('{"n":[1,7]}')
    witness = tmp_path / "proof.json"
    ir_path = tmp_path / "solve.ll"
    args = [str(src), "--json", str(witness), "--dump-ir", str(ir_path)]
    assert main(args) == 1
    assert "次轮违规读" in capsys.readouterr().out
    assert "load i32" in ir_path.read_text(encoding="utf8")
    initial = load_json(witness)
    assert initial["abstract"]["overlap"] == ["g"]
    assert initial["status"] == "BUG"
    replayed = cli(capsys, "--replay", witness, code=1)
    assert initial["violation"] == replayed["violation"]
    limited = cli(
        capsys, "--replay", witness, "--config", config(tmp_path, steps_per_call=0), code=2
    )
    assert limited["rounds"][0]["status"] == "steps_per_call"
    ranges.write_text('{"n":[1,8]}')
    assert "不匹配" in cli(capsys, "--replay", witness, code=3)["reason"]
    ranges.write_text('{"n":[1,7]}')
    src.write_text("int solve(int n){return n;}")
    assert "不匹配" in cli(capsys, "--replay", witness, code=3)["reason"]


def test_output_collision_and_invalid_input(tmp_path, capsys):
    src = tmp_path / "src.c"
    src.write_text("void solve(void){int x;}")
    src.with_suffix(".json").write_text("{}")
    assert main([str(src), "--json", str(src)]) == 3
    assert src.read_text() == "void solve(void){int x;}"
    assert "INVALID_INPUT" in capsys.readouterr().err
    invalid = cli(capsys, src, code=3)
    assert "src.c:1:" in invalid["reason"]


def test_duplicate_keys(tmp_path):
    path = tmp_path / "ranges.json"
    path.write_text('{"a":[1,3],"a":[2,3]}')
    with pytest.raises(InvalidInput, match="重复"):
        load_json(path)


@pytest.mark.parametrize(
    "spec",
    [
        [],
        {},
        {"x": [False, 2]},
        {"x": [0.1, 1]},
        {"x": [2, 1]},
        {"z": [1, 1]},
        {"x": [1, 1], "unexpected": [0, 0]},
        {"x": {"min": 1, "max": 2}},
    ],
)
def test_invalid_ranges(spec):
    with pytest.raises(InvalidInput):
        parse_ranges(compile_source("void solve(int x){}"), spec)


def test_array_parameter_uses_the_same_interval_format():
    p = compile_source("void solve(const int a[]){}")
    assert parse_ranges(p, {"a": [-1, 2]}) == {"a": (-1, 2)}
    with pytest.raises(InvalidInput):
        parse_ranges(p, {"a": {"element_min": -1, "element_max": 2}})


@pytest.mark.parametrize(
    "array",
    [
        [1],
        {"default": 0, "values": {"01": 1}},
        {"default": 0, "values": {"0": False}},
        {"default": -2, "values": {}},
        {"default": 1, "values": {"-1": 9}},
        {"default": 1, "values": {"-0": 0}},
        {"default": 0, "values": []},
    ],
)
def test_invalid_witness(array):
    p = compile_source("int solve(int a[]){return a[1];}")
    with pytest.raises(InvalidInput):
        validate_pair(p, {"a": (-1, 1)}, [{"a": array}] * 2)


def test_tristate_and_diagnostics(tmp_path, capsys):
    kat = EXAMPLES / "kadane.c"
    assert cli(capsys, kat, code=0)["abstract"]["D"] == ["best"]
    limited = cli(
        capsys, kat, "--config", config(tmp_path, engine="symbolic", max_states=0), code=2
    )
    assert "max_states" in limited["symbolic"]["stats"]["cutoffs"]
    proof = cli(capsys, EXAMPLES / "kmp.c", "--config", config(tmp_path, engine="abstract"), code=2)
    assert proof["status"] == "UNKNOWN"
    invalid = cli(capsys, kat, "--config", config(tmp_path, context_depth=3), code=3)
    assert invalid["status"] == "INVALID_INPUT"
    result = cli(capsys, EXAMPLES / "diverge.c", code=1)
    assert result["abstract"]["D"] == ["g"]
    assert result["comparison"]["cold"]["status"] == "loop_bound"
    both = cli(capsys, EXAMPLES / "filter.c", "--config", config(tmp_path, engine="both"), code=0)
    assert both["status"] == "SAFE"


def test_large_decimal_and_resource_cut(tmp_path, capsys):
    src = tmp_path / "big.c"
    src.with_suffix(".json").write_text("{}")

    def write_program(n):
        src.write_text("int g;void solve(void){int old=g;int x=2147483647;" + "x*=x;" * n + "g=x;}")

    write_program(9)
    witness = tmp_path / "out.json"
    assert main([str(src), "--json", str(witness)]) == 1
    assert "BUG" in capsys.readouterr().out
    assert load_json(witness)["violation"]["value"] == 2147483647**512
    assert main(["--replay", str(witness)]) == 1
    capsys.readouterr()
    write_program(12)
    report = cli(capsys, src, code=2)
    assert "integer_bits" in report["symbolic"]["stats"]["cutoffs"]


def test_unsound_witness_cannot_be_reported(tmp_path, monkeypatch, capsys):
    import multitest.symbolic

    monkeypatch.setattr(
        multitest.symbolic,
        "search",
        lambda *args: {
            "inputs": [{"n": 1}] * 2,
            "query": "bad query",
            "reason": "fake",
            "stats": {},
        },
    )
    report = cli(
        capsys, EXAMPLES / "filter.c", "--config", config(tmp_path, engine="symbolic"), code=4
    )
    assert report["query"] == "bad query" and report["status"] == "INTERNAL_ERROR"
