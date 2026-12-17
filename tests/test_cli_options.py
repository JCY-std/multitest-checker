"""Command-line options, saved reports, settings and diagnostics."""

import json
from pathlib import Path

import pytest

from multitest.cli import main


def write_json(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def report(capsys, *args, code=1):
    status = main([*map(str, args), "--json", "-"])
    captured = capsys.readouterr()
    assert status == code, captured.out + captured.err
    # No human-readable prelude or footer may be mixed into piped JSON.
    return json.loads(captured.out)


@pytest.fixture
def counter(tmp_path):
    source = tmp_path / "counter.c"
    source.write_text("int g; int solve(int n){int old=g; g=n; return old;}", encoding="utf-8")
    write_json(source.with_suffix(".json"), {"n": [1, 4]})
    return source


def test_implicit_ranges_simplify_and_compare_by_default(counter, capsys):
    result = report(capsys, counter)
    assert result["status"] == "BUG"
    assert result["ranges"] == {"n": [1, 4]}
    assert result["inputs"] == [{"n": 1}, {"n": 1}]
    assert "simplification" in result
    assert result["comparison"]["continuous"]["result"] == 1
    assert result["comparison"]["cold"]["result"] == 0


def test_ranges_override_sidecar_and_support_arrays(tmp_path, capsys):
    source = tmp_path / "array.c"
    source.write_text(
        "int g; int solve(int i,const int a[]){int old=g; g=a[i]; return old;}",
        encoding="utf-8",
    )
    write_json(source.with_suffix(".json"), {"i": [0, 0], "a": [0, 0]})
    bounds = write_json(tmp_path / "bounds.json", {"i": [-1, -1], "a": [2, 3]})
    result = report(capsys, source, "--ranges", bounds)
    assert result["ranges"] == {"i": [-1, -1], "a": [2, 3]}
    assert result["violation"]["value"] == 2


def test_array_proof_and_suspect_read_location(tmp_path, capsys):
    src = tmp_path / "table.c"
    src.write_text("int a[4];\nint solve(int i){int old=a[0];a[i]=1;return old;}", encoding="utf8")
    bounds = write_json(src.with_suffix(".json"), {"i": [1, 3]})
    result = report(capsys, src, code=0)
    proof = result["abstract"]
    assert "symbolic" not in result
    assert proof["R"] == ["a[0]"] and proof["D"] == ["a[1]", "a[2]", "a[3]"]
    assert proof["regions"]["a[-inf..-1]"] == {"object": "a", "lo": None, "hi": -1}
    assert proof["regions"]["a[4..inf]"] == {"object": "a", "lo": 4, "hi": None}
    assert set(proof["returns"][0]["globals"]) == set(proof["regions"])

    write_json(bounds, {"i": [0, 3]})
    settings = write_json(tmp_path / "abstract.json", {"engine": "abstract"})
    assert main([str(src), "--config", str(settings)]) == 2
    assert f"可能在写前读取 a[0]  {src}:2:" in capsys.readouterr().out
    bug = report(capsys, src)
    assert bug["violation"]["object"] == "a" and bug["violation"]["index"] == 0


def test_no_parameters_need_no_ranges_file(tmp_path, capsys):
    src = tmp_path / "empty.c"
    src.write_text("int g; int solve(void){g++; return g;}", encoding="utf-8")
    result = report(capsys, src)
    assert result["inputs"] == [{}, {}]
    assert result["comparison"]["continuous"]["result"] == 2
    assert result["comparison"]["cold"]["result"] == 1
    assert not src.with_suffix(".json").exists()
    missing = tmp_path / "absent.json"
    assert report(capsys, src, "--ranges", missing, code=3)["status"] == "INVALID_INPUT"


def test_missing_bounds_point_to_signature_and_expected_file(tmp_path, capsys):
    source = tmp_path / "unconfigured.c"
    source.write_text("int solve(int i, const int data[]){return data[i];}", encoding="utf8")
    result = report(capsys, source, code=3)
    assert "unconfigured.json" in result["reason"] and "data" in result["reason"]


def test_proof_explains_itself_and_saved_report_includes_ssa(tmp_path, capsys):
    source = Path(__file__).parents[1] / "examples" / "kadane.c"
    assert main([str(source)]) == 0
    summary = capsys.readouterr().out
    assert "可能在写前读取" in summary and "{cur}" in summary
    assert "正常返回时可能非零" in summary and "{best}" in summary
    assert "已检查" in summary

    output = tmp_path / "proof.json"
    assert main([str(source), "--json", str(output)]) == 0
    assert capsys.readouterr().out == summary
    proof = json.loads(output.read_text(encoding="utf8"))["abstract"]
    assert proof["verified"] and proof["checks"]
    assert any(p.get("values") for p in proof["invariants"])


def test_default_unknown_identifies_suspect_and_read(capsys):
    examples = Path(__file__).parents[1] / "examples"
    settings = examples / "settings" / "no-narrowing.json"
    assert main([str(examples / "narrow.c"), "--config", str(settings)]) == 2
    text = capsys.readouterr().out
    assert "UNKNOWN" in text and "可能在写前读取 g" in text and "narrow.c:4:15" in text


def test_default_unknown_distinguishes_budget_from_cutoff_count(tmp_path, capsys):
    source = Path(__file__).parents[1] / "examples" / "kmp.c"
    config = write_json(tmp_path / "settings.json", {"loop_bound": 0})
    assert main([str(source), "--config", str(config)]) == 2
    text = capsys.readouterr().out
    assert "loop_bound=0" in text and "共 1 次" in text and "kmp.c:6:" in text


def test_config_controls_analysis_and_search_limits(counter, capsys):
    settings = write_json(
        counter.parent / "settings.json",
        {
            "engine": "symbolic",
            "strategy": "direct",
            "max_states": 0,
            "seed": 7,
            "simplify": False,
            "compare": False,
        },
    )
    limited = report(capsys, counter, "--config", settings, code=2)
    assert limited["status"] == "UNKNOWN"
    assert limited["engine"] == "symbolic"
    assert "max_states" in limited["symbolic"]["stats"]["cutoffs"]
    options = json.loads(settings.read_text(encoding="utf8"))
    write_json(settings, dict(options, engine="both", max_states=30))
    result = report(capsys, counter, "--config", settings)
    assert result["engine"] == "both"
    assert result["options"]["max_states"] == 30
    assert result["options"]["seed"] == 7
    assert result["options"]["strategy"] == "direct"
    assert not result.get("comparison") and not result.get("simplification")


def test_saved_report_replays_from_another_directory(counter, capsys, monkeypatch):
    root = counter.parent
    monkeypatch.chdir(root)
    output = Path("reports") / "result.json"
    output.parent.mkdir()
    assert main([counter.name, "--json", str(output)]) == 1
    assert "BUG" in capsys.readouterr().out
    saved = json.loads(output.read_text(encoding="utf-8"))

    other = root / "elsewhere"
    other.mkdir()
    monkeypatch.chdir(other)
    path = Path("..") / output
    replayed = report(capsys, "--replay", path)
    assert replayed["engine"] == "replay"
    assert replayed["inputs"] == saved["inputs"]
    assert replayed["violation"] == saved["violation"]
    counter.write_text("int solve(int n){return n;}", encoding="utf-8")
    assert main(["--replay", str(path)]) == 3
    captured = capsys.readouterr()
    assert "INVALID_INPUT" in captured.out + captured.err


@pytest.mark.parametrize("explicit_source", [False, True])
def test_report_remembers_custom_ranges_and_rechecks_them(
    counter, capsys, monkeypatch, explicit_source
):
    monkeypatch.chdir(counter.parent)
    for folder in ("config", "reports", "elsewhere"):
        Path(folder).mkdir()
    bounds = write_json(Path("config/bounds.json"), {"n": [8, 9]})
    assert main([counter.name, "--ranges", str(bounds), "--json", "reports/case.json"]) == 1
    capsys.readouterr()

    monkeypatch.chdir("elsewhere")
    args = ("--replay", "../reports/case.json")
    if explicit_source:
        moved = counter.rename(Path("moved.c"))
        args = (moved, *args)
    replayed = report(capsys, *args)
    assert replayed["violation"]["value"] == 8
    assert replayed["ranges"] == {"n": [8, 9]}
    # The fingerprint depends on the bounds, not whitespace.
    (Path("..") / bounds).write_text('{"n":[8,9]}', encoding="utf8")
    assert report(capsys, *args)["inputs"] == replayed["inputs"]
    # The input pair is still legal after widening. Only the fingerprint changed.
    write_json(Path("..") / bounds, {"n": [8, 10]})
    assert report(capsys, *args, code=3)["status"] == "INVALID_INPUT"
    override = write_json(Path("override.json"), {"n": [8, 9]})
    assert report(capsys, *args, "--ranges", override)["inputs"] == replayed["inputs"]


@pytest.mark.parametrize("output", ["--json", "--dump-ir"])
def test_replay_with_explicit_source_protects_saved_ranges(counter, capsys, output):
    bounds = write_json(counter.parent / "bounds.json", {"n": [8, 9]})
    witness = counter.parent / "result.json"
    assert main([str(counter), "--ranges", str(bounds), "--json", str(witness)]) == 1
    capsys.readouterr()
    original = bounds.read_bytes()
    assert main([str(counter), "--replay", str(witness), output, str(bounds)]) == 3
    assert bounds.read_bytes() == original
    assert "不同路径" in capsys.readouterr().err


def test_handwritten_pair_uses_explicit_source_and_ranges(counter, capsys, monkeypatch):
    other = counter.parent / "manual"
    other.mkdir()
    monkeypatch.chdir(other)
    write_json(Path("pair.json"), {"inputs": [{"n": 9}, {"n": 8}]})
    write_json(Path("custom.json"), {"n": [8, 9]})
    args = ("../counter.c", "--replay", "pair.json")
    assert report(capsys, *args, code=3)["status"] == "INVALID_INPUT"
    result = report(capsys, *args, "--ranges", "custom.json")
    assert result["violation"]["value"] == 9
    assert result["comparison"]["continuous"]["result"] == 9


def test_handwritten_replay_keeps_supplied_values(counter, capsys):
    inputs = [{"n": 4}, {"n": 2}]
    witness = write_json(counter.parent / "pair.json", {"inputs": inputs})
    result = report(capsys, counter, "--replay", witness)
    assert result["inputs"] == inputs
    assert result["violation"]["value"] == 4


def test_named_replay_accepts_handwritten_inputs_and_ranges(counter, capsys):
    bounds = write_json(counter.parent / "alt.json", {"n": [5, 9]})
    inputs = [{"n": 8}, {"n": 6}]
    pair = write_json(counter.parent / "pair.json", {"inputs": inputs})
    for args in [(counter, "--replay", pair), ("--replay", pair, counter)]:
        result = report(capsys, *args, "--ranges", bounds)
        assert result["engine"] == "replay" and result["inputs"] == inputs
        assert result["violation"]["value"] == 8
    missing = report(capsys, "--replay", pair, code=3)
    assert "源文件.c --replay" in missing["reason"]


def test_replay_rejects_ambiguous_or_overwritten_inputs(counter, capsys):
    pair = write_json(counter.parent / "pair.json", {"inputs": [{"n": 2}, {"n": 1}]})
    args = (counter, "--replay", pair)
    assert report(capsys, *args, "--replay", pair, code=3)["status"] == "INVALID_INPUT"
    original = pair.read_bytes()
    assert main([*map(str, args), "--json", str(pair)]) == 3
    assert pair.read_bytes() == original


def test_config_overrides_saved_replay_limits(counter, capsys):
    witness = write_json(
        counter.parent / "pair.json",
        {"inputs": [{"n": 2}, {"n": 1}], "options": {"steps_per_call": 0}},
    )
    limited = report(capsys, counter, "--replay", witness, code=2)
    assert limited["rounds"][0]["status"] == "steps_per_call"
    config = write_json(counter.parent / "config.json", {"steps_per_call": 100, "compare": False})
    result = report(capsys, counter, "--replay", witness, "--config", config)
    assert result["rounds"][1]["status"] == "violation"
    assert "comparison" not in result


def test_invalid_handwritten_replay(counter, capsys):
    witness = write_json(counter.parent / "pair.json", {"inputs": [{"n": 1}, {"n": 5}]})
    result = report(capsys, counter, "--replay", witness, code=3)
    assert result["status"] == "INVALID_INPUT"


@pytest.mark.parametrize("interval", [[True, 2], [2, 1], [1, 2, 3]])
def test_compact_ranges_reject_invalid_endpoints(counter, capsys, interval):
    write_json(counter.with_suffix(".json"), {"n": interval})
    result = report(capsys, counter, code=3)
    assert result["status"] == "INVALID_INPUT"


@pytest.mark.parametrize("data", [{"max_state": 1}, {"compare": 1}])
def test_settings_reject_unknown_keys_and_wrong_types(counter, data):
    settings = write_json(counter.parent / "settings.json", data)
    assert main([str(counter), "--config", str(settings)]) == 3


def test_output_cannot_overwrite_inputs(counter):
    settings = write_json(counter.parent / "settings.json", {"seed": 1})
    bounds = counter.with_suffix(".json")
    witness = write_json(counter.parent / "pair.json", {"inputs": [{"n": 2}, {"n": 3}]})
    for target in (counter, bounds, settings, witness):
        args = (
            [str(counter), "--replay", str(witness)]
            if target == witness
            else [str(counter), "--config", str(settings)]
        )
        original = target.read_bytes()
        assert main([*args, "--json", str(target)]) == 3
        assert target.read_bytes() == original


@pytest.mark.parametrize(
    "args",
    [
        ["check", "source.c"],
        ["replay", "bug.json"],
        ["source.c", "bounds.json"],
        ["source.c", "--witness", "pair.json"],
        ["source.c", "--simplify"],
        ["source.c", "--explain"],
        ["source.c", "--engine", "symbolic"],
        ["source.c", "--loop-bound", "4"],
        ["source.c", "--no-narrowing"],
        ["source.c", "--conf", "settings.json"],
        ["source.c", "-o", "-"],
        ["source.c", "-c", "settings.json"],
        ["source.c", "-v"],
        ["-h"],
    ],
)
def test_parser_rejects_alternate_spellings(args, capsys):
    with pytest.raises(SystemExit) as error:
        main(args)
    assert error.value.code == 3
    assert "INVALID_INPUT" in capsys.readouterr().err


def test_help_lists_the_canonical_options(capsys):
    with pytest.raises(SystemExit) as help_exit:
        main(["--help"])
    assert help_exit.value.code == 0
    text = capsys.readouterr().out
    for option in (
        "--replay",
        "--ranges",
        "--json",
        "--config",
        "--dump-ir",
        "--version",
        "--help",
    ):
        assert option in text
    assert main([]) == 0
    assert capsys.readouterr().out == text
