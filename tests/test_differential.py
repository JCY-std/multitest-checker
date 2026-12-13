"""End-to-end comparisons on complete small input spaces."""

from itertools import product
from pathlib import Path

import pytest

from multitest.abstract import analyze
from multitest.checker import check
from multitest.concrete import Memory, replay, run
from multitest.frontend import compile_source
from multitest.inputs import load_json, parse_ranges
from multitest.spec import Options


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def array(*data):
    return {"default": data[0], "values": {str(i): v for i, v in enumerate(data)}}


EDITS = {
    "kmp": ("++count;", "++count;\n            p = nxt[p];"),
    "dijkstra": ("used[i] = 0;", "used[i] = 0;\n        dis[i] = 0;"),
    "dsu": ("fa[i] = 0;", "fa[i] = i;"),
    # Only the reset at function scope, not the one inside the loop.
    "kadane": ("\n    cur = 0;", "\n    "),
}


def sources(name):
    src = (EXAMPLES / f"{name}.c").read_text(encoding="utf-8")
    old, new = EDITS[name]
    assert src.count(old) == 1, f"{name}: expected exactly one edit site"
    return src, src.replace(old, new)


# Native reference triples: first return, second return, second in a fresh process.
@pytest.mark.parametrize(
    "name,original,variant",
    [
        ("kmp", (1, 1, 2), (1, 2, 2)),
        ("dijkstra", (1, 1, 2), (1, 2, 2)),
        ("dsu", (1, 1, 0), (1, 0, 0)),
        ("kadane", (1, 1, 1), (1, 2, 1)),
    ],
)
def test_original_and_mutant_match_native_reference(name, original, variant):
    if name == "kadane":
        pair = [{"n": 1, "a": array(1)}] * 2
    else:
        pair = load_json(EXAMPLES / "witnesses" / f"{name}.json")["inputs"]
    for source, expected in zip(sources(name), (original, variant), strict=True):
        program = compile_source(source)
        memory = Memory()
        first = run(program, pair[0], memory)
        second = run(program, pair[1], memory, stop_on_bug=False)
        cold = run(program, pair[1], Memory())
        assert (first.result, second.result, cold.result) == expected
        if expected[1] != expected[2]:
            assert second.violation
            ranges = parse_ranges(program, load_json(EXAMPLES / f"{name}.json"))
            assert check(program, ranges)["status"] == "BUG"
        else:
            assert second.violation is None


def small_inputs(name):
    if name == "kmp":
        words = [word for n in (1, 2) for word in product((1, 2), repeat=n)]
        for text, pat in product(words, repeat=2):
            yield {"n": len(text), "m": len(pat), "text": array(*text), "pattern": array(*pat)}
    elif name == "dijkstra":
        for n in (1, 2):
            for w in product((0, 1), repeat=n * n):
                yield {"n": n, "w": array(*w)}
    elif name == "dsu":
        for n, link in product((2, 3), (0, 1)):
            yield {"n": n, "link": link}


@pytest.mark.parametrize("name,count", [("kmp", 1296), ("dijkstra", 324), ("dsu", 16)])
def test_exhaustive_fixed_arrays(name, count):
    _, variant = sources(name)
    fixed = compile_source(variant)
    inputs = list(small_inputs(name))
    assert len(inputs) ** 2 == count
    for first, second in product(inputs, repeat=2):
        evidence = replay(fixed, [first, second])
        assert evidence["violation"] is None
        assert all(r["status"] == "returned" for r in evidence["rounds"])


# Generate 36 programs. Every path terminates in at most two loop iterations.
SETUP = ("", "g = 0;", "if(n>0) g=n;")
BODY = ("h = g+n;", "g += n;", "if(n<0) g=h; else h=g;", "for(int i=0;i<n;++i){g+=i+1; h=g;}")
END = ("", "g=0;", "if(n<1) {g=0; h=0;}")


@pytest.mark.parametrize("setup,body,end", list(product(SETUP, BODY, END)))
def test_complete_finite_inputs(setup, body, end):
    program = compile_source(f"int g;int h;void solve(int n){{{setup}{body}{end}}}")
    ranges = {"n": (-1, 2)}
    proof = analyze(program, ranges)
    assert proof["verified"]
    reads, dirty = set(), set()
    inputs = [{"n": n} for n in range(-1, 3)]
    for args in inputs:
        memory = Memory()
        cold = run(program, args, memory)
        assert cold.status == "returned"
        reads.update(g for g, _ in cold.reads)
        dirty.update(g for g, _ in memory.values)
    assert reads <= set(proof["R"]) and dirty <= set(proof["D"])
    outcomes = [replay(program, list(pair))["violation"] for pair in product(inputs, repeat=2)]
    bug = any(outcomes)
    assert bug == bool(reads & dirty)
    if bug:
        assert proof["status"] != "SAFE"
    for strategy in ("paired", "direct"):
        report = check(program, ranges, Options(strategy=strategy), "symbolic")
        assert not report["symbolic"]["stats"]["cutoffs"]
        assert report["status"] == ("BUG" if bug else "UNKNOWN")
