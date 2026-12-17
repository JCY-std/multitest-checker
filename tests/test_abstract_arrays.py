"""Persistent array semantics and checked proofs, through the public APIs."""

import json
from pathlib import Path

import pytest

from multitest.abstract import analyze, solver
from multitest.abstract.arrays import Layout
from multitest.abstract.certificate import consistent
from multitest.checker import check
from multitest.frontend import compile_source
from multitest.inputs import load_json, parse_ranges
from multitest.spec import Options


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def proof(source, ranges=None, **options):
    result = analyze(compile_source(source), ranges or {}, Options(**options))
    assert result["verified"], result["reason"]
    assert set(result["overlap"]) == set(result["R"]) & set(result["D"])
    assert result["status"] == ("UNKNOWN" if result["overlap"] else "SAFE")
    return result


def test_disjoint_dynamic_index_ranges():
    src = "int a[200]; int solve(int i,int j){a[i]=1;return a[j];}"
    out = proof(src, {"i": (100, 149), "j": (150, 199)})
    assert out["R"] == ["a[150..199]"] and out["D"] == ["a[100..149]"]
    (read,) = out["reads"]
    assert read["object"] == "a" and read["region"] == "a[150..199]"
    assert read["index_interval"] == "[150, 199]" and read["U"]


def test_region_order_is_numeric_and_json_field_order_is_irrelevant():
    program = compile_source("int a[16];void solve(void){a[10]=1;a[2]=1;}")
    result = analyze(program, {})
    assert result["D"] == ["a[2]", "a[10]"]
    assert consistent(program, json.loads(json.dumps(result, sort_keys=True)))


@pytest.mark.parametrize("fault", ["state", "seed", "layout"])
def test_certificate_rejects_lost_regions(monkeypatch, fault):
    program = compile_source("int a[2];int solve(void){a[0]=1;return a[0];}")
    ascend = solver.ascend

    def corrupt(system, *args):
        solution = ascend(system, *args)
        if fault == "layout":
            (base,) = program.globals
            system.layout = Layout({base: system.layout.partitions[base][1:]})
        elif fault == "seed":
            system.seed.memory.popitem()
        else:
            solution[system.root] = solution[system.root].copy()
            solution[system.root].memory.popitem()
        return solution

    monkeypatch.setattr(solver, "ascend", corrupt)
    result = analyze(program, {})
    assert not result["verified"] and result["status"] == "UNKNOWN"


@pytest.mark.parametrize("fault", ["no_tail", "bad_label", "false_overlap"])
def test_dispatch_rejects_inconsistent_array_evidence(monkeypatch, fault):
    import multitest.abstract

    program = compile_source("int a[1];int solve(void){a[0]=1;return a[0];}")
    result = analyze(program, {})
    assert result["status"] == "SAFE"
    if fault == "no_tail":
        del result["regions"]["a[1..inf]"]
    elif fault == "bad_label":
        result["D"] = ["a[3]"]
    else:
        result["overlap"] = ["a[0]"]
    monkeypatch.setattr(multitest.abstract, "analyze", lambda *args: result)
    assert check(program, {})["status"] == "INTERNAL_ERROR"


def test_only_object_names_are_passed_to_symbolic_search(monkeypatch):
    import multitest.symbolic

    program = compile_source("int a[2];void solve(int i){++a[i];}")
    search = multitest.symbolic.search

    def inspect(p, ranges, opts, preferred):
        assert preferred == {"a"}
        return search(p, ranges, opts, preferred)

    monkeypatch.setattr(multitest.symbolic, "search", inspect)
    result = check(program, {"i": (0, 1)}, engine="both")
    assert result["abstract"]["overlap"] == ["a[0]", "a[1]"]
    assert result["status"] == "BUG"


def test_negative_and_unbounded_indices_survive_compound_writes():
    big = 2**80
    src = "int a[1]; void solve(int i){a[-7]=3; ++a[-7]; a[i]+=2;}"
    out = proof(src, {"i": (big, big)})
    assert out["R"] == [f"a[{big}]"]
    assert out["D"] == ["a[-7]", f"a[{big}]"]
    assert [w["J"] for w in out["writes"]] == ["[3, 3]", "[4, 4]", "[2, 2]"]


def test_weak_zero_preserves_nonzero_in_another_element():
    # i=1 skips a[0], even though both candidate regions are singletons.
    src = "int a[2]; void solve(int i){int x=a[0]; a[0]=1; a[i]=0;}"
    out = proof(src, {"i": (0, 1)})
    assert out["overlap"] == ["a[0]"]
    assert {w["region"] for w in out["writes"] if w["index_interval"] == "[0, 1]"} == {
        "a[0]",
        "a[1]",
    }

    # Singleton indices 20 and 21 are computed by the IR, in one coarse region.
    src = "int a[32]; void solve(int i){int x=a[i+20]; a[i+20]=1; a[i+21]=0;}"
    out = proof(src, {"i": (0, 0)})
    first, last = out["writes"]
    assert out["overlap"] == [first["region"]] == [last["region"]]
    assert last["U"] and last["J"] == "[0, 1]"


def test_branch_filters_the_index_but_not_all_elements_of_a_load():
    src = "int a[2]; int solve(int i){if(i==1){a[i]=7;return a[i];}return a[0];}"
    ranges = {"i": (0, 1)}
    out = proof(src, ranges)
    assert out["R"] == ["a[0]"] and out["D"] == ["a[1]"]
    assert proof(src, ranges, filter_rounds=0)["status"] == "UNKNOWN"

    # The guard holds for i=0 with a[1] still nonzero.
    src = "int a[2]; void solve(int i){int x=a[1]; a[1]=1; if(a[i]==0)return; a[1]=0;}"
    assert proof(src, ranges)["overlap"] == ["a[1]"]


def test_read_joins_candidate_values_and_only_root_returns_contribute_to_d():
    src = """int a[2]; int b[2];
        void prepare(void){a[0]=1;a[1]=2;}
        void solve(int i){
            prepare();
            if(a[i]==1)++b[0];else ++b[1];
            a[0]=0;a[1]=0;
        }
    """
    out = proof(src, {"i": (0, 1)})
    assert out["R"] == out["D"] == ["b[0]", "b[1]"]


def test_short_circuit_rhs_preserves_address_and_skips_dead_read():
    src = """int a[3]; int solve(int i){
        a[i+1]=(i>0 && i<2);
        if(0 && a[0])return 0;
        return a[2];
    }"""
    out = proof(src, {"i": (1, 1)})
    assert out["R"] == [] and out["D"] == ["a[2]"]
    assert [r["region"] for r in out["reads"]] == ["a[2]"]


def test_distinct_static_arrays_and_read_only_input_with_the_same_name():
    src = """int a[1];
        int read_old(void){static int a[1]; return a[0];}
        void set(int x){a[0]=x;}
        int solve(const int a[]){int old=read_old();set(a[0]);return old;}
    """
    out = proof(src, {"a": (3, 3)})
    assert out["D"] == ["a[0]"]
    (read,) = out["reads"]
    assert read["object"].startswith("read_old.a.")
    assert out["R"] == [read["region"]]
    assert out["writes"][0]["J"] == "[3, 3]"


def test_recursive_array_write_reaches_the_caller():
    src = """int a[1];
        void init(int n){if(n>0)init(n-1);else a[0]=7;}
        int solve(int n){init(n);return a[0];}
    """
    out = proof(src, {"n": (0, 100)}, call_depth=1, context_depth=0)
    assert out["R"] == [] and out["D"] == ["a[0]"]
    assert out["reads"][0]["interval"] == "[7, 7]"


def test_read_in_diverging_helper_and_only_normal_root_returns():
    src = """int a[1];
        void spin(void){for(;;){int x=a[-1];a[0]=2;}}
        void solve(int b){if(b){a[-1]=1;return;}spin();}
    """
    out = proof(src, {"b": (0, 1)})
    assert out["R"] == out["D"] == ["a[-1]"]
    out = proof(src, {"b": (0, 0)})
    assert out["R"] == ["a[-1]"] and out["D"] == []


@pytest.mark.parametrize(
    "name,reads,dirty",
    [("even_sum", [], ["cnt[0]", "cnt[1]"]), ("pairs", ["cnt[0]", "cnt[1]"], ["ans"])],
)
def test_bucket_examples_and_missing_reset(name, reads, dirty):
    src = (EXAMPLES / f"{name}.c").read_text(encoding="utf-8")
    program = compile_source(src)
    ranges = parse_ranges(program, load_json(EXAMPLES / f"{name}.json"))
    result = check(program, ranges, Options(loop_bound=0))
    assert result["status"] == "SAFE" and "symbolic" not in result
    assert result["abstract"]["R"] == reads and result["abstract"]["D"] == dirty

    assert src.count("cnt[1] = 0;") == 1
    mutant = compile_source(src.replace("cnt[1] = 0;", ""))
    bug = check(mutant, ranges)
    assert bug["abstract"]["overlap"] == ["cnt[1]"]
    assert bug["status"] == "BUG"
    assert (bug["violation"]["object"], bug["violation"]["index"]) == ("cnt", 1)
