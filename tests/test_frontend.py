"""C subset, object identity, evaluation order and emitted CFG regression tests."""

from pathlib import Path

from llvmlite import binding, ir
import pytest

from multitest.frontend import compile_source, verify
from multitest.spec import InvalidInput


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def instructions(p, op, fn="solve"):
    return [i for b in p.module.get_global(fn).blocks for i in b.instructions if i.opname == op]


@pytest.mark.parametrize(
    "name,arrays,inputs,loops",
    [
        ("dijkstra", {"dis", "used"}, {"w"}, 4),
        ("dsu", {"fa"}, set(), 1),
        ("kadane", set(), {"a"}, 1),
        ("kmp", {"pat", "nxt"}, {"text", "pattern"}, 5),
    ],
)
def test_examples(name, arrays, inputs, loops):
    path = EXAMPLES / (name + ".c")
    p = compile_source(path.read_text(encoding="utf-8"), str(path))
    assert p.arrays == arrays
    assert p.input_arrays == inputs
    assert len(p.loops) == loops
    assert set(p.locations) == {
        inst for fn in p.module.functions for b in fn.blocks for inst in b.instructions
    }
    with binding.parse_assembly(str(p.module)) as module:
        module.verify()


def test_utf8_object_identity_and_scope():
    p = compile_source(
        """int 值;
        int foo(void) { static int 值 = 0; return 值; }
        int solve(int 参) {
            /* 遮蔽 */ int t = 值;
            { static int 值; 值 = t /* 加 */ + 参; }
            { static int 值; 值++; }
            return foo();
        }""",
        "含中文的文件.c",
    )
    assert p.solve.args[0].name == "参"
    assert len(p.globals) == 4
    assert len({g.name for g in p.globals}) == 4
    assert p.globals[0].name == "值"
    assert p.globals[1].name.startswith("foo.值.")
    assert all(g.name.startswith("solve.值.") for g in p.globals[2:])
    assert instructions(p, "load", "foo")[0].operands[0] is p.globals[1]
    first_load = instructions(p, "load")[0]
    assert first_load.operands[0] is p.globals[0]
    assert p.locations[first_load].text == "值"
    assert p.locations[first_load].line == 4
    assert p.locations[instructions(p, "add")[0]].text == "t /* 加 */ + 参"
    # Only the explicit assignments write to persistent objects.
    stores = [s.operands[1] for s in instructions(p, "store") if s.operands[1] in p.globals]
    assert stores == list(p.globals[2:])
    assert not instructions(p, "store", "foo")


def test_lvalue_order_single_evaluation_and_no_folding():
    p = compile_source(
        """int a[3] = {0}; int i;
        int solve(const int input[]) {
            a[i] += input[-1];
            int unused = i;
            return (2147483647 + 1) / 3 % 2;
        }"""
    )
    a, i = p.globals
    items = list(p.solve.entry_basic_block.instructions)
    left, right = instructions(p, "getelementptr")
    assert not left.inbounds and not right.inbounds
    assert left.operands[0] is a and left.operands[1] == ir.IntType(32)(0)
    assert right.operands[0] is p.solve.args[0]
    loads = instructions(p, "load")
    assert [inst.operands[0] for inst in loads] == [i, left, right, i]
    assert items.index(loads[1]) < items.index(right)
    assert instructions(p, "store")[0].operands[1] is left
    assert all(not i.flags for i in items)
    add = instructions(p, "add")[-1]
    assert [i.constant for i in add.operands] == [2147483647, 1]
    assert instructions(p, "sdiv")[0].operands[0] is add
    assert instructions(p, "srem")[0].operands[0] is instructions(p, "sdiv")[0]


def test_short_circuit_in_conditions_and_values():
    p = compile_source("int g; int solve(int n) { if (n < 1 && g) return 5; return n || g; }")
    cond, yes, no = p.solve.entry_basic_block.terminator.operands
    assert cond.op == "slt"
    g = p.globals[0]
    loads = [inst for inst in instructions(p, "load") if inst.operands[0] is g]
    assert loads[0].parent is yes
    assert no is not yes
    assert no.terminator.operands[2] is loads[1].parent
    (phi,) = instructions(p, "phi")
    assert {value.constant for value, _ in phi.incomings} == {0, 1}
    assert all(pred.terminator.operands[0] is phi.parent for _, pred in phi.incomings)


def test_loop_targets_and_lifetime():
    p = compile_source(
        """int solve(int n) {
            for (int i = 0; i < n; ++i) {
                int copy = i;
                while(copy) { if(copy == 2) break; --copy; continue; }
                if (copy) continue;
                break;
            }
            return n;
        }"""
    )
    outer, inner = p.loops
    assert outer.header.terminator.operands[1:] == [outer.body, outer.exit]
    assert inner.header.terminator.operands[1:] == [inner.body, inner.exit]
    targets = [i.operands[0] for i in instructions(p, "br") if p.locations[i].text == "continue"]
    assert inner.header in targets
    (step,) = [b for b in targets if b is not inner.header]
    assert step.terminator.operands[0] is outer.header
    assert {i.operands[0] for i in instructions(p, "br") if p.locations[i].text == "break"} == {
        outer.exit,
        inner.exit,
    }
    slots = instructions(p, "alloca")
    assert all(slot.parent is p.solve.entry_basic_block for slot in slots)
    assert any(i.opname == "store" and i.operands[1] is slots[-1] for i in outer.body.instructions)


@pytest.mark.parametrize(
    "source",
    [
        "int solve(void){for(;;){}}",
        "int solve(void){while(1){if (0) break;}}",
        "void spin(void){while(1){}} int solve(void){spin();}",
        "void f(void); void h(void){f();} void f(void){h();} int solve(void){f();}",
    ],
)
def test_no_fictitious_return(source):
    p = compile_source(source)
    assert not instructions(p, "ret")
    assert instructions(p, "unreachable")


@pytest.mark.parametrize(
    "source",
    [
        "void solve(void){}",
        "void solve(void){return;}",
        "int solve(void){while(1){return 5;}}",
        "int solve(int a[]){return a[-2147483647];}",
        "int solve(int i){for(;i;){i--;}return i;}",
        "int solve(int i){for(i=1;;i+=1){if(i>4)break;}return i;}",
        "int solve(int i){for(;;--i){if(i)continue; return 0;}}",
        "int f(int); int solve(void){int x = f(1);x = f(x);return f(x);} int f(int n){return n;}",
        "int solve(int, const int []); int solve(int x, const int s[]){return s[x];}",
        "void f(void){} int solve(void){f();return 0;}",
        "int g; int solve(int i){g=0;g+=i;g-=i;g*=i;g/=2;g%=2;++g;--g;g++;g--;return !g;}",
        "int solve(void){/* #define ignore 1 */ return 0;}",
    ],
)
def test_supported_forms(source):
    compile_source(source)


@pytest.mark.parametrize(
    "source",
    [
        "",
        "int solve() {return 0;}",
        "int solve(int x, ...){return x;}",
        "int solve(void){return solve();}",
        "int other(void); int solve(void){return other();}",
        "int solve(int x){if(x)return 1;}",
        "void f(void){} int solve(void){f();}",
        "int f(int x){if(x)return 1;return f(1);} int solve(void){f(1);}",
        "void solve(void){return 1;}",
        "int g; int g; int solve(void){return g;}",
        "int g=1; int solve(void){return g;}",
        "int a[2]={0,1}; int solve(void){return 0;}",
        "int a[1+1]; int solve(void){return 0;}",
        "int a[2][3]; int solve(void){return 0;}",
        "int solve(void){int i=0, j=1;return i;}",
        "int solve(void){int x;return 0;}",
        "int solve(void){return 0; int x;}",
        "int solve(void){int x=x;return x;}",
        "int solve(int x){int a[x];return 0;}",
        "int solve(void){int a[4]={0};return 0;}",
        "int solve(void){static int a=1;return a;}",
        "int solve(void){volatile int a=1;return a;}",
        "int solve(void){int x=0;int *p=&x;return *p;}",
        "int solve(int a[]){a[0]++;return 0;}",
        "int solve(int a[]){a=a;return 0;}",
        "int solve(int *a){return a[0];}",
        "int solve(int a[]){return *(a+1);}",
        "int solve(int a[3]){return 0;}",
        "int f(int a[]){return a[0];} int solve(int a[]){return f(a);}",
        "int solve(int x){return (int)x;}",
        "int solve(void){return 2147483648;}",
        "int solve(void){return 0x15;}",
        "int solve(void){return 01;}",
        "int solve(int x){return x/(x+1);}",
        "int solve(int x){x%=0;return x;}",
        "int solve(int x){return x / -3;}",
        "int solve(int x){return x & 1;}",
        "int solve(int x){return x++;}",
        "int solve(int x){if(x=1)return 1;return 0;}",
        "int solve(int x){return x?x:1;}",
        "int solve(int x){return (x,1);}",
        "int solve(int x){return sizeof(x);}",
        "void solve(void){do{}while(0);}",
        "void solve(void){goto end;end:return;}",
        "int f(void){return 1;} int solve(void){return f()+1;}",
        "int f(void){return 1;} int a[2];void solve(void){a[0]=f();}",
        "int f(int x){return x;} int solve(void){return f(f(0));}",
        "int solve(void){return __LINE__;}",
        "#include <stddef.h>\nint solve(void){return 0;}",
        "#define N 1\nint solve(void){return N;}",
        "int solve(void){return 1;}" + "\\\n",
        "int solve(void){return 0;} // ??=",
    ],
)
def test_unsupported_input_has_source_location(source):
    with pytest.raises(InvalidInput, match=r"^程序\.c:\d+:\d+:"):
        compile_source(source, "程序.c")


def test_project_verifier_requires_source_locations():
    p = compile_source("int solve(int n){return n+1;}")
    del p.locations[instructions(p, "add")[0]]
    with pytest.raises(RuntimeError, match="missing source location"):
        verify(p)


def test_project_verifier_checks_assumptions_absent_from_native_llvm():
    p = compile_source("int g; int solve(void){return g+1;}")
    g = p.globals[0]
    g.initializer = ir.IntType(32)(1)
    with pytest.raises(RuntimeError, match="persistent object"):
        verify(p)
    g.initializer = ir.IntType(32)(0)
    instructions(p, "add")[0].flags.append("nsw")
    with pytest.raises(RuntimeError, match="IR flags"):
        verify(p)
