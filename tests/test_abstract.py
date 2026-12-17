import json
from pathlib import Path

from llvmlite import ir
import pytest

from multitest.abstract import analyze, solver
from multitest.abstract.domain import ONE, ZERO, State
from multitest.abstract.transfer import enter_block
from multitest.concrete import Memory, run
from multitest.frontend import compile_source
from multitest.spec import Options, Program


def check(source, ranges=None, **options):
    result = analyze(compile_source(source), ranges or {}, Options(**options))
    assert result["verified"], result["reason"]
    assert len(result["checks"]) == result["stats"]["edges"]
    assert all(c["verified"] for c in result["checks"])
    assert (result["status"] == "SAFE") == set(result["R"]).isdisjoint(result["D"])
    json.dumps(result, allow_nan=False)
    return result


@pytest.mark.parametrize(
    "body,reads,dirty",
    [
        ("g++;", ["g"], ["g"]),
        ("g++; g=0;", ["g"], []),
        ("g=0; g++;", [], ["g"]),
        ("int unused=g; g=1;", ["g"], ["g"]),
        ("int x=g; g=1; if(x==0)return;", ["g"], ["g"]),
        ("if(0 && g)g=1; g=2;", [], ["g"]),
        ("int b=1 || g; g=b;", [], ["g"]),
        ("g=-5/2+2; h=-5%2+1;", [], []),
        ("g=2147483647+1; if(g>0)h=1;", [], ["g", "h"]),
        ("for(;;){h=g+1;}", ["g"], []),
        ("while(1){h=g+1;return;}", ["g"], ["h"]),
        ("g=1; while(1){break;} g=0;", [], []),
    ],
)
def test_scalar_events(body, reads, dirty):
    out = check("int g; int h; void solve(void){" + body + "}")
    assert out["R"] == reads and out["D"] == dirty


def test_kadane_nonempty_disjoint_and_conditional_reset():
    src = (Path(__file__).parents[1] / "examples" / "kadane.c").read_text(encoding="utf8")
    ranges = {"n": (1, 8), "a": (-2, 2)}
    prefix, suffix = src.rsplit("cur = 0;", 1)
    for reset in ("cur = 0;", "if(cur>0)cur=0;"):
        out = check(prefix + reset + suffix, ranges)
        assert out["status"] == "SAFE"
        assert out["R"] == ["cur"] and out["D"] == ["best"]
        header = next(i for i in out["invariants"] if i["widening"])
        assert header["globals"]["cur"] == {"U": True, "J": "[0, inf]"}
        assert header["locals"]["i.addr"] == "[0, 8]"
        assert any(r["object"] == "cur" and r["U"] for r in out["reads"])
        assert out["writes"][-1]["location"]["line"] > 0
    assert check(prefix + suffix, ranges)["overlap"] == ["cur"]


@pytest.mark.parametrize(
    "guard,impossible",
    [
        ("n+1>1", "n<1"),
        ("1-n<1", "n<=0"),
        ("n*(-2)>1", "n>=0"),
        ("n*3<1", "n>0"),
        ("n!= -2", "n< -1"),
        ("!(n<0)", "n<0"),
        ("n>0 && x*n>0", "x<1"),
        ("(n>0)==1", "n<=0"),
    ],
)
def test_backward_filter(guard, impossible):
    source = f"""int g; int solve(int x, int n){{
        if({guard}){{if({impossible})return g;}}
        g=n;return g;
    }}"""
    ranges = {"n": (-2, 2), "x": (-2, 2)}
    assert check(source, ranges, filter_rounds=0)["status"] == "UNKNOWN"
    assert check(source, ranges)["status"] == "SAFE"


def test_unwritten_paths_and_false_positive_are_not_bugs():
    src = "int g;int solve(int n){if(n>0)g=7;if(n>0)return g;return 0;}"
    out = check(src, {"n": (-1, 1)})
    assert out["status"] == "UNKNOWN" and out["overlap"] == ["g"]
    assert out["reads"][0]["U"] and out["reads"][0]["J"] == "[7, 7]"


@pytest.mark.parametrize("diverge", ["for(;;){h=g+1;}", "h=g+1; f();"])
def test_diverging_prefix(diverge):
    src = f"""int g;int h;void f(void){{{diverge}}}
        void solve(int b){{if(b){{g=1;return;}}f();h=42;}}
    """
    out = check(src, {"b": (0, 1)})
    assert out["R"] == out["D"] == ["g"]
    assert not any(w["interval"] == "[42, 42]" for w in out["writes"])
    assert check(src, {"b": (0, 0)})["D"] == []


@pytest.mark.parametrize("depth", [0, 1, 2])
def test_mutual_recursion_preserves_frames_and_writes(depth):
    src = """
        int g;
        void a(int n);
        void b(int n){if(n>0)a(n-1);else g=3;}
        void a(int n){b(n);}
        int solve(int n){int y=1; a(n);if(y==1)return g;return 0;}
    """
    out = check(src, {"n": (0, 100)}, context_depth=depth, call_depth=1, loop_bound=0)
    assert out["R"] == [] and out["D"] == ["g"]
    assert all("summary" in c for c in out["checks"] if c["kind"] == "resume")


def test_call_context_precision_and_block_static_identity():
    src = """int g;
        int id(int n){return n;}
        int solve(void){int x=id(0);int y=id(1);if(x)return g;g=y;return g;}
    """
    assert check(src, context_depth=0)["status"] == "UNKNOWN"
    assert check(src, context_depth=1)["status"] == "SAFE"
    out = check("int f(void){static int x;return x;}void solve(void){static int x; x=f();x=1;}")
    assert out["R"][0].startswith("f.x.") and out["D"][0].startswith("solve.x.")


LOOP = """int g; int solve(int x){
    int i=0; if(x>0)i=1;
    while(i<3*3)i++;
    if(i>3*3)return g;
    g=1;return 0;
}"""

RECURSE = """int g; int f(int x){
    if(x<=0)return 0;
    int y=f(x-1);
    if(y<3*3)return y+1;
    return 0;
}
int solve(void){int i=f(5);if(i>3*3)return g;g=i;return 0;}"""


@pytest.mark.parametrize("source,ranges", [(LOOP, {"x": (-1, 1)}), (RECURSE, {})])
def test_narrow_propagates_to_joins_and_recursive_resumes(source, ranges):
    # 9 is computed in the IR, not one of the widening thresholds.
    assert check(source, ranges, context_depth=0, narrowing=False)["overlap"] == ["g"]
    out = check(source, ranges, context_depth=0)
    assert out["status"] == "SAFE" and out["R"] == []
    assert out["stats"]["narrow_updates"] > 1
    assert not out["stats"]["narrow_fallback"]


def test_no_proof_from_a_corrupt_postfixpoint_or_timeout(monkeypatch):
    p = compile_source(LOOP)
    ranges = {"x": (-1, 1)}
    assert not analyze(p, ranges, Options(abstract_timeout_s=0))["verified"]

    def interrupted(*args):
        raise TimeoutError("injected")

    monkeypatch.setattr(solver, "descend", interrupted)
    rollback = analyze(p, ranges)
    assert rollback["stats"]["narrow_fallback"] and rollback["verified"]
    assert rollback["status"] == "UNKNOWN" and rollback["R"] == ["g"]
    monkeypatch.setattr(solver, "ascend", lambda system, *_: dict.fromkeys(system.order))
    rejected = analyze(p, ranges)
    assert not rejected["verified"] and rejected["status"] == "UNKNOWN"


def test_unused_persistent_array_has_no_events():
    out = check("int a[1];void solve(void){}")
    assert out["status"] == "SAFE" and out["R"] == out["D"] == []
    assert list(out["regions"]) == ["a[-inf..-1]", "a[0]", "a[1..inf]"]


def test_integer_larger_than_python_decimal_string_default_limit():
    src = "int g;void solve(void){int x=2147483647;" + "x*=x;" * 9 + "g=x;}"
    out = check(src)
    assert out["D"] == ["g"]
    lo, hi = out["writes"][0]["interval"][1:-1].split(", ")
    assert lo == hi and lo.isdecimal() and len(lo) > 4300


def test_integer_budget_exhaustion_cannot_prove_safety():
    src = "int g;void solve(void){int x=2147483647;" + "x*=x;" * 12 + "g=x;}"
    out = analyze(compile_source(src), {})
    assert not out["verified"] and out["status"] == "UNKNOWN"


def test_parallel_phis_and_self_edge_narrowing_without_loop_metadata():
    i32 = ir.IntType(32)
    mod = ir.Module()
    solve = ir.Function(mod, ir.FunctionType(i32, []), "solve")
    entry, body, end = [solve.append_basic_block(k) for k in ("entry", "body", "end")]
    b = ir.IRBuilder(entry)
    b.branch(body)
    b.position_at_end(body)
    x, y, i = [b.phi(i32, k) for k in ("x", "y", "i")]
    next_i = b.add(i, i32(1))
    for phi, first, later in ((x, 0, y), (y, 1, x), (i, 0, next_i)):
        phi.add_incoming(i32(first), entry)
        phi.add_incoming(later, body)
    b.cbranch(b.icmp_signed("<=", next_i, b.mul(i32(3), i32(3))), body, end)
    b.position_at_end(end)
    b.ret(i)
    state = enter_block(State({}, {x: ZERO, y: ONE, next_i: ONE}), body, body)
    assert (state.get(x), state.get(y)) == (ONE, ZERO)
    result = analyze(Program(mod, {}, []), {}, Options(explain=True))
    assert result["verified"] and result["stats"]["narrow_steps"] > 1
    header = next(v for v in result["invariants"] if v["widening"])
    assert header["values"]["i"] == "[0, 9]"


@pytest.mark.parametrize(
    "body",
    [
        "if(n<0)g=0;else g++; if(g*h>0)h=1;",
        "if(n>0)g=n; else h=-n; if(h<0)g=1; else h=g;",
        "for(int i=0;i<n;i++){if(i%2)continue;h+=g;g=i+1;} if(h>0)h=0;",
        "int b=g && h; if(b || n==0)g=n; if(n>1)return; h=g;",
        "if(n*2<1){g+=n;if(g<0)h=n;}else if(n/2>0)g=h;",
        "if(n>0)g=n;else for(;;){h=g+1;}",
    ],
)
def test_cold_events_contain_concrete_executions(body):
    p = compile_source("int g;int h;void solve(int n){" + body + "}")
    out = analyze(p, {"n": (-3, 3)})
    assert out["verified"]
    for n in range(-3, 4):
        memory = Memory()
        cold = run(p, {"n": n}, memory)
        assert {g for g, _ in cold.reads} <= set(out["R"])
        if cold.status == "returned":
            assert {g for g, _ in memory.values} <= set(out["D"])
            if out["status"] == "SAFE":
                for m in range(-3, 4):
                    replay = run(p, {"n": m}, Memory(memory.values.copy()))
                    assert replay.violation is None
