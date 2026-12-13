"""Compare the cold-event join and directly chained symbolic execution."""

import json
from pathlib import Path

from llvmlite import ir
import pytest
import z3

from multitest.concrete import replay
from multitest.frontend import compile_source
from multitest.spec import Location, Loop, Options, Program
from multitest.symbolic import search


@pytest.fixture(params=["paired", "direct"])
def strategy(request):
    return request.param


def check(strategy, source, ranges=None, **options):
    program = compile_source(source) if isinstance(source, str) else source
    opts = Options(strategy=strategy, **options)
    result = search(program, ranges or {}, opts)
    # The JSON round trip matters for negative and very large array keys.
    result = json.loads(json.dumps(result))
    if result["inputs"] is not None:
        trace = replay(program, result["inputs"], opts)
        assert trace["rounds"][0]["status"] == "returned"
        assert trace["violation"], result
        result["hit"] = trace["violation"]
    return result


def test_same_path_requires_different_namespaces(strategy):
    result = check(
        strategy,
        """
        int x[2];
        int solve(int i) {
            int v = x[1-i];
            x[i] = 1;
            return v;
        }
    """,
        {"i": (0, 1)},
    )
    first, second = result["inputs"]
    assert first["i"] == 1 - second["i"] == result["hit"]["index"]


def test_model_includes_nested_accesses_and_huge_integer(strategy):
    result = check(
        strategy,
        """
        int x[1];
        int solve(const int a[], int b[]) {
            if (a[-1] == 4) {
                x[0-2147483647-2] = 2147483647 + 1;
                return 0;
            }
            if (a[-1] == 3 && b[-a[-1]] == 1)
                return x[-2147483647-2];
            return 0;
        }
    """,
        {"a": (2, 4), "b": (0, 1)},
    )
    first, second = result["inputs"]
    assert first["a"]["values"] == {"-1": 4}
    assert second["a"]["values"] == {"-1": 3}
    assert second["b"] == {"default": 0, "values": {"-3": 1}}
    assert result["hit"]["index"] == -2147483649
    assert result["hit"]["value"] == 2147483648


@pytest.mark.parametrize(
    "body",
    [
        "x[i+1] = 9; return x[1+i];",
        "x[i] = 8; x[i] = 0; return x[j];",
        "x[i] = 8; return y[i];",
        "if (i == j) { x[i] = 0; return x[j]; } x[i] = 1; return 0;",
        "if (i) x[0] = 3; if (i) return x[0]; return 0;",
        "int unused = 0 && x[1]; x[1] = 7; return unused;",
        "x[0] = 9; if (a[i] != a[j] && i == j) return x[1]; x[1] = 2; return 0;",
        "if (a[i] > 1) return x[0]; x[0] = 1; return 0;",
    ],
)
def test_no_candidate_for_infeasible_or_overwritten_read(strategy, body):
    source = f"int x[3]; int y[3]; int solve(int i, int j, int a[]) {{ {body} }}"
    result = check(strategy, source, {"i": (0, 1), "j": (0, 1), "a": (0, 1)})
    assert result["inputs"] is None
    assert not result["stats"]["cutoffs"]


def test_read_prefix_survives_a_nonreturning_call(strategy):
    result = check(
        strategy,
        """
        int g;
        void spin(void) { int unused = g; for (;;) {} }
        void solve(int b) {
            if (b) { g = 3; return; }
            spin();
        }
    """,
        {"b": (0, 1)},
        loop_bound=0,
    )
    assert result["inputs"] == [{"b": 1}, {"b": 0}]
    assert result["hit"]["read"]["stack"] == ["solve", "spin"]


def test_truncated_path_cannot_supply_exit(strategy):
    result = check(
        strategy,
        """
        int g;
        void solve(int b) { if (b) { g = 1; for (;;) {} } int x = g; }
    """,
        {"b": (0, 1)},
        loop_bound=1,
    )
    assert result["inputs"] is None
    assert "loop_bound" in result["stats"]["cutoffs"]


def test_recursive_frames_and_c_division(strategy):
    source = """
        int f(int i) {
            if (i == 0) return 1;
            int t = f(i - 1);
            return i * t;
        }
        int solve(int i) {
            static int g;
            int old = g;
            int k = f(3);
            if (i / 2 == -2 && i % 2 == -1) g = k;
            return old;
        }
    """
    result = check(strategy, source, {"i": (-6, -4)}, call_depth=5)
    assert result["inputs"][0] == {"i": -5}
    assert result["hit"]["value"] == 6
    limited = check(strategy, source, {"i": (-6, -4)}, call_depth=4)
    assert limited["inputs"] is None
    assert limited["stats"]["cutoffs"]["call_depth"]


def test_nested_loop_bound_per_dynamic_instance(strategy):
    source = """
        int g;
        void solve(void) {
            for (int i = 0; i < 2; i++) {
                for (int j = 0; j < 2; j++) {
                    if (j == 0) continue;
                    if (i == 1) g++;
                }
            }
        }
    """
    assert check(strategy, source, loop_bound=2)["hit"]["value"] == 1
    limited = check(strategy, source, loop_bound=1)
    assert limited["inputs"] is None
    assert limited["stats"]["cutoff_locations"]["loop_bound"]["line"] > 0


def test_parallel_loop_phis(strategy):
    # x,y initially 1,2. One back edge swaps them, so the stored value must be 21.
    i32 = ir.IntType(32)
    module = ir.Module()
    g = ir.GlobalVariable(module, i32, "g")
    g.initializer = i32(0)
    fn = ir.Function(module, ir.FunctionType(ir.VoidType(), ()), "solve")
    entry, head, body, end = [fn.append_basic_block(n) for n in ("entry", "head", "body", "end")]
    b = ir.IRBuilder(entry)
    b.load(g)
    b.branch(head)
    b.position_at_end(head)
    x, y = b.phi(i32), b.phi(i32)
    x.add_incoming(i32(1), entry)
    y.add_incoming(i32(2), entry)
    x.add_incoming(y, body)
    y.add_incoming(x, body)
    b.cbranch(b.icmp_signed("==", x, i32(1)), body, end)
    b.position_at_end(body)
    b.branch(head)
    b.position_at_end(end)
    b.store(b.add(b.mul(x, i32(10)), y), g)
    b.ret_void()
    locations = {i: Location(1, 1) for block in fn.blocks for i in block.instructions}
    program = Program(module, locations, [Loop(head, body, end)])
    assert check(strategy, program, loop_bound=1)["hit"]["value"] == 21


@pytest.mark.parametrize(
    "limit",
    [
        "timeout_s",
        "max_states",
        "max_pairs",
        "steps_per_call",
        "solver_timeout_ms",
    ],
)
def test_zero_budget(strategy, limit):
    result = check(strategy, "int g; void solve(void) { g++; }", **{limit: 0})
    assert result["inputs"] is None
    assert limit in result["stats"]["cutoffs"]


def test_unknown_is_never_a_witness(strategy, monkeypatch):
    monkeypatch.setattr(z3.Solver, "check", lambda self: z3.unknown)
    result = check(strategy, "int g; void solve(void) { g++; }")
    assert result["inputs"] is None
    assert result["stats"]["solver_unknown"] == 1


@pytest.mark.parametrize(
    "name,ranges,obj,index",
    [
        ("kmp", {"n": (1, 8), "m": (1, 8), "text": (1, 2), "pattern": (1, 2)}, "pat", 2),
        ("dijkstra", {"n": (1, 8), "w": (0, 3)}, "dis", 2),
        ("dsu", {"n": (2, 8), "link": (0, 1)}, "fa", 0),
    ],
)
def test_reproducible_examples(name, ranges, obj, index):
    path = Path(__file__).resolve().parents[1] / "examples" / f"{name}.c"
    program = compile_source(path.read_text(encoding="utf-8"))
    first = check("paired", program, ranges)
    assert first["hit"]["object"] == obj
    assert first["hit"]["index"] == index
    assert first["inputs"] == check("paired", program, ranges)["inputs"]
