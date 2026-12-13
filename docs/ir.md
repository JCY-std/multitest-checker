# 从 Clang AST 到共享 LLVM IR

[技术文档](README.md) · [使用方法](../README.md) · [语言规范](semantics.md#language) · [SSA 值的生命周期](#ssa)

<a id="ir"></a>

## 工具链与语义边界

| 组件 | 采用的配置 | 职责 |
|---|---|---|
| Python | CPython 3.11 或 3.12，实验使用 3.12，测试用 `pytest` | 任意精度整数、工单算法、解释器、CLI、测试 |
| [libclang 18.1.1](https://pypi.org/project/libclang/18.1.1/) | `clang.cindex`，`-std=c11 -ffreestanding -nostdinc -pedantic-errors` | AST、类型、源码位置、声明引用。虚拟环境只安装提供绑定和动态库的 `libclang`，避免另装同名空间的 `clang` 包 |
| [llvmlite 0.43.0](https://llvmlite.readthedocs.io/en/v0.43.0/user-guide/ir/ir-builder.html) | `llvmlite.ir` 和 `binding`，实验环境的 LLVM 14.0.6 | 生成 LLVM 模块、校验、保留按对象访问的指令和 CFG |
| [z3-solver 5.4.1.0](https://pypi.org/project/z3-solver/5.4.1.0/) | Z3Py，`Int`、`Bool`、`Array` | 路径可行性、跨轮位置及非零约束、求模型 |

[编译入口](../src/multitest/frontend/__init__.py)通过 [libclang](https://clang.llvm.org/docs/LibClang.html) 取得带有类型和声明绑定的抽象语法树（AST），再按白名单显式生成 LLVM 指令。通过 [LLVM 模块校验](https://llvmlite.readthedocs.io/en/v0.43.0/user-guide/binding/modules.html) 后，[抽象解释](abstract.md#abstract)、[符号执行](symbolic.md#symbolic)和[具体重放](../src/multitest/concrete.py)读取同一份 `llvmlite.ir` 指令对象。Clang 与 llvmlite 之间只传 AST 信息，不跨版本传 LLVM 位码。无需另装 `clang.exe`，也不接受任意来源的 `.ll`。

保留源码中的每次读是判断多测清空错误的前提。普通 `clang -O0 -emit-llvm` 产物没有承诺逐个保留源码求值事件，已经折叠的常量和消失的读无法靠事后去掉标志恢复。[LLVM 整数加法](https://releases.llvm.org/14.0.0/docs/LangRef.html#add-instruction)和 [GEP](https://releases.llvm.org/14.0.0/docs/LangRef.html#getelementptr-instruction) 也有自己的位宽、指针和对象约束。即使移除 `nsw` 和 `inbounds`，也不能把原生执行当成数学语义。这里把 LLVM IR 用作带类型的指令和控制流表示，**结论只针对[约定的 C 子集及其数学语义](semantics.md#language)**。不使用 JIT、原生 LLVM 执行、优化 pass 或位向量来证明安全。

<a id="lowering"></a>

## 从声明绑定到指令

[源程序校验](../src/multitest/frontend/validate.py)在解析之前拒绝预处理指令、续行和三字符序列。随后检查 Clang 诊断和宏展开记录，结合原始 token 与 AST 辨认数组形参、运算符和限定符。仅剥去括号、左值取值和合法数组退化等已识别的包装节点，保留算术表达式树。Clang 的偏移按 UTF-8 字节计，提取源码片段时也按字节切片，中文注释不会使后续指令错位。

[IR 生成器](../src/multitest/frontend/lower.py)用被引用声明在源文件中的偏移关联对象。每个持久对象对应一个零初始化的 LLVM 全局变量。文件级变量保留原名，块内静态变量采用 `函数名.变量名.行.列`，从而保留内层遮蔽和同名静态量的独立身份。执行到静态声明时不会再次初始化。

| C 中的操作 | 指令和解释规则 |
|---|---|
| 自动标量与按值传递的形参 | 入口处用 `alloca` 建槽。形参在入口存入槽，局部初始化的 `store` 放在原声明处。循环再次执行声明时，初始化写会覆盖旧值。 |
| 标量读写 | 对已知的全局变量或本帧的槽发出 `load`、`store`。复合赋值和自增、自减均先读后写。 |
| 数值计算 | 整数用 `i32`，布尔用 `i1`。发出 `add/sub/mul/sdiv/srem/icmp/zext`，逻辑非可用与零比较实现。`zext i1` 的结果是 0 或 1。 |
| 数组寻址 | `getelementptr` 只允许持久数组的 `gep @A, 0, i` 或输入数组的 `gep %a, i`，解释成对象和数学下标。地址本身不触发元素读写。禁止指针合流、逃逸和间接调用。 |

例如 `a[i] += input[-1];` 只求一次左侧下标，复用同一地址完成读取和写回。即使给定数组长度为 1，右侧仍按 `input` 在 −1 处的输入值计算。再如 `2147483647 + 1` 保留为 `add i32 2147483647, 1`，解释得到 2147483648。生成时不折叠算术常量，不加 `nsw`、`nuw` 或 `inbounds`。

<a id="cfg"></a>

## 控制流与正常返回

控制流图（CFG）由 `br`、`ret` 和直接 `call` 构成。条件分支按 `llvmlite.ir` 层的 `(condition, true_block, false_block)` 顺序读取。校验所用的 `binding` 层有不同的操作数顺序，分析阶段只使用前者。

- **短路求值**　`&&` 和 `||` 生成条件边，只有需要求右值时才进入右侧块。若整个表达式要产生数值，则在汇合点用 `phi` 选择 0 或 1。直接作条件时，尽量让比较结果直接连接分支，便于[条件压缩](abstract.md#filter)。
- **循环边**　每个循环记录条件入口、循环体入口和出口。`while` 的 `continue` 回到条件入口，`for` 的 `continue` 先进入更新块，省略更新时也直接回到条件入口。条件内部可以包含多个短路块。`for (;;)` 和 `while (1)` 只生成通往循环体的条件边，显式 `break` 和 `return` 仍然生效。
- **无正常返回的调用**　生成器从各函数入口开始遍历 CFG，遇到尚未证实可返回的调用就暂存其续点。若某函数能到达显式返回或可自然结束的 `void` 出口，再恢复等待它的调用点。重复至队列为空即可求得结构上可正常返回的最小集合。没有递归基例的调用环不会凭空产生出口。
- **函数末尾**　可达的自然出口对 `void` 生成 `ret void`，对 `int` 报缺少返回值。结构上无法到达的开放块用 `unreachable` 封闭。此检查识别字面量条件和上述无返回调用，不能判定任意表达式的恒真性。

[校验器](../src/multitest/frontend/verify.py)先运行 `binding.parse_assembly(str(module)).verify()`，再核对项目的指令白名单、全局零初值、寻址形式、函数签名、除数和不可达性等约束。每条指令在 [Program](../src/multitest/spec.py) 中都有对应的源行、列和源码片段。文件名由分析报告保存，读写对象从地址操作数解析。缺失源位置或遇到未定义语义的指令时终止分析。

三个解释器共用前端，错误的读写顺序有可能同时影响符号搜索与重放。因此另用[前端测试](../tests/test_frontend.py)检查静态指令和 CFG，并用[差分测试](../tests/test_differential.py)核对四个样例及其变体的连续调用和冷启动返回值。测试直接使用预先核实的参考值，无需安装 GCC。

<a id="ssa"></a>

## SSA 值的生命周期

表达式结果使用静态单赋值形式（SSA），可变的源变量仍显式读写内存。三个解释器都**保留已死寄存器的槽位，不做活跃性分析**。按静态 SSA 名分配有限个槽，抽象分析中每个函数上下文的各程序点使用相同的槽布局。抽象状态用稀疏字典保存有约束的槽，缺失槽表示无约束。整条路径不可达另行表示。

- **定义与使用**。在通过校验的 SSA 中，普通使用由相应定义支配，[`phi` 的输入在对应前驱边上使用](https://releases.llvm.org/14.0.0/docs/LangRef.html#phi-instruction)。某值即使在后继块内没有显式使用，也可能仍是边上的输入。先在前驱快照上完成所有 `phi` 取值，再并行写目的槽，最后才进行抽象合流。例如回边交换两个槽时，逐个覆盖会使二者都取成同一个旧值。
- **循环与调用**。同一静态指令可能动态执行多次。执行 `%t = add ...` 时直接以本次计算结果覆盖 `%t`，不能与上一次迭代的旧值求交。只在程序点合流时合并不同路径的状态。递归实际执行时每帧独立，抽象调用只传实参和持久分量。符号执行保留先前路径条件所引用的不可变表达式，若使用辅助符号等式，则每次动态定义要用新符号。
- **读事件和条件过滤**。例如 `int unused = g;` 即使局部值此后不再使用，对 `g` 的读仍须计入检测。反向过滤只遍历当前条件实际依赖的定义，不能扫描全部旧寄存器并把过期约束施加给当前内存。
- **代价**。保留已死槽可能增加状态大小、比较次数和工单更新次数。所有参与状态比较的区间槽都应用相同的加宽与变窄规则，避免旧值在环上无界增长。按动态执行次数无限增加抽象槽会破坏终止性。
