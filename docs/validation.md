# 验证方法与工程参考

[文档目录](README.md) · [使用说明](../README.md) · [项目报告](../report.md) · [固定样例](#evidence) · [自动验收](#delivery) · [工程结构](#modules) · [课程资料](#course)

在仓库根目录运行 `python -m pytest -q` 执行完整测试。排查单个结论时，可以先运行对应的测试。以下命令使用 [README](../README.md) 中的测试环境。

| 要核对的内容 | 测试命令 |
|---|---|
| 原程序和变体的固定返回值 | `python -m pytest -q tests/test_differential.py::test_original_and_mutant_match_native_reference` |
| 三个数组反例的对象、下标、值和返回值对比 | `python -m pytest -q tests/test_cli.py::test_handwritten_replay` |
| 最大子段和的循环不变式、两种清零方式和漏清零的变体 | `python -m pytest -q tests/test_abstract.py::test_kadane_nonempty_disjoint_and_conditional_reset` |
| 修复后数组程序的小范围穷举及标量程序的两引擎对照 | `python -m pytest -q tests/test_differential.py` |

<a id="evidence"></a>

## 固定样例与变体

[差分测试](../tests/test_differential.py)中的 `EDITS` 给出四处源码替换。每份样例都先检查替换点唯一，再在内存中生成变体，原文件保持不变。前三例读取仓库中的[两轮输入](../examples/witnesses/)，最大子段和使用测试内构造的两组相同输入。

下表三元组依次为**首轮返回、连续调用的次轮返回、冷启动次轮返回**。前两次共用同一个 `Memory`，第三次用全零内存单独执行第二组输入。测试使用具体 LLVM 解释器，将结果与测试文件中的固定参考值比较。为取得完整的连续次轮返回值，测试设置 `stop_on_bug=False`，同时保留首次违规读记录。

| 程序与参数范围 | 第一轮 → 第二轮 | 原程序 | 对照变体 |
|---|---|---|---|
| [KMP](../examples/kmp.c)，$1\le n,m\le8$，字符为 1 或 2 | `(2,2,[1,1],[1,1])` → `(2,1,[1,1],[1])` | (1, 1, 2) | 补回退后 (1, 2, 2) |
| [朴素 Dijkstra](../examples/dijkstra.c)，$1\le n\le8$，矩阵元素 0 到 3 | `(2,[0,1,0,0])` → `(2,[0,2,0,0])` | (1, 1, 2) | 补清零后 (1, 2, 2) |
| [并查集](../examples/dsu.c)，$2\le n\le8$，`link` 为 0 或 1 | `(2,1)` → `(2,0)` | (1, 1, 0) | 父节点初始化为自身后 (1, 0, 0) |
| [最大子段和](../examples/kadane.c)，$1\le n\le8$，元素 −2 到 2 | `(1,[1])` → `(1,[1])` | (1, 1, 1) | 删除出口清零后 (1, 2, 1) |

### 核对首次违规读

返回值差异有助于解释影响。判断是否违规仍需检查读时的写集和持久值，即使答案相同也可能发生[违规读](semantics.md#proof)。下面的行列号来自上述固定输入的连续重放，分别对应 `violation.write` 和 `violation.read`。自动搜索可能找到另一组合法输入。

| 触发程序 | 残留值 | 首轮末次写 → 次轮首次违规读（行:列） | 原因 |
|---|---|---|---|
| [KMP 原版](../examples/kmp.c) | `pat[2] = 1` | `7:9` → `25:25` | 第二轮模式长度缩为 1，只覆盖 `pat[1]`。完整匹配后漏了回退，处理下一个字符时读到旧的 `pat[2]`。 |
| [Dijkstra 原版](../examples/dijkstra.c) | `dis[2] = 2` | `29:21` → `16:29` | 0 表示不可达，其余值为距离加一。第二轮边权从 1 变为 2，选点时却读到了旧距离。 |
| [并查集原版](../examples/dsu.c) | `fa[0] = 1` | `9:5` → `5:19` | `fa[1..n]` 初始化为 0。第 19 行合并时写 `fa[0]`，第 9 行路径压缩再次写入。第二轮未重置下标 0，在递归的 `find(0)` 中读到旧值。 |
| [最大子段和](../examples/kadane.c)删掉第 16 行清零的变体 | `cur = 1` | `8:9` → `8:9` | 同一条复合赋值先读后写。第一轮留下非零值，第二轮在这条语句执行写入之前就读到了它。 |

例如要核对并查集的定位，应当在读和写两处都看到调用栈 `solve → find → find`。若只看合并操作而忽略路径压缩，就会把第 19 行误当作末次写。

### 核对最大子段和的安全证明

[抽象分析测试](../tests/test_abstract.py)对原版、出口条件清零版和删除清零版分别求解。原版的 13 条方程贡献均通过包含检查。报告中 `abstract.invariants` 的 `solve[]/%loop.cond+0` 是循环头，字段含义见[抽象域与复核规则](abstract.md#certificate)。

| 状态槽 | 循环头约束 | 能从中读出什么 |
|---|---|---|
| `locals["n.addr"]`、`locals["i.addr"]` | $n\in[1,8]$，$i\in[0,8]$ | 条件 $i<n$ 成立时 $i\le7$，回边加一后仍有 $i\le8$。 |
| `globals.cur` | $U=\mathrm{true}$，$J=[0,+\infty)$ | 尚未写时为零。已经写过时取值非负，负数分支会清零。 |
| `globals.best` | $U=\mathrm{false}$，$J=[0,+\infty)$ | 入口已清零，更新时只会写入非负值。 |

正常出口处 `cur=0`，而 `best` 可能非零。将清零改成 `if (cur > 0) cur = 0;` 后，假边上 `cur` 非负且不大于零，仍能得到 `cur=0`。若直接删除出口清零，`cur` 会出现在两个上近似集合的交集中。

取 $n=1,a[0]=1$。第一次执行 `cur += a[i]` 时本轮还没写过 `cur`，正常返回时 `best=1`。这一输入同时见证两个集合非空。结合上近似的包含关系，可以得到本例的精确集合

$$
R=\widehat R=\{\texttt{cur}\},\qquad D=\widehat D=\{\texttt{best}\}.
$$

<a id="delivery"></a>

## 自动验收与覆盖范围

### 用有限枚举交叉检验

[差分测试](../tests/test_differential.py)分别枚举标量程序和修复后的数组程序，比较的依据有所不同。

**标量程序**　`test_complete_finite_inputs` 组合 3 种初始化、4 种主体和 3 种收尾方式，得到 36 个均会终止的小程序。每个程序取 $n\in\{-1,0,1,2\}$，按以下顺序核对。

1. 从全零内存单独执行四个输入，合并首次写前读到的位置和正常返回时仍非零的位置，得到精确的 $R,D$。检查 $R\subseteq\widehat R$、$D\subseteq\widehat D$，并要求抽象解通过复核。
2. 枚举每个程序的 16 个有序输入对，共 576 对，检查“至少一对输入触发违规读”与 $R\cap D\ne\varnothing$ 是否等价。存在违规读时，上近似不得给出 `SAFE`。
3. 分别运行[事件配对和直接串接](symbolic.md)，要求这批程序的搜索无截断。存在错误时，两种策略都应给出能重放的 `BUG`。其余情况由单独的符号引擎返回 `UNKNOWN`。

**修复后的数组程序**　`test_exhaustive_fixed_arrays` 核对下表的组合数，并逐对检查两轮均正常返回且没有违规读。

| 修复程序 | 单轮输入空间 | 有序输入对 |
|---|---|---:|
| KMP | 文本和模式各为长度 1 或 2 的二元串，各有 6 种 | $36^2=1296$ |
| Dijkstra | 1 个或 2 个点，矩阵各元素为 0 或 1，共 $2+16$ 种 | $18^2=324$ |
| 并查集 | $n\in\{2,3\}$，两种 `link` 取值 | $4^2=16$ |

共 1636 对，仅覆盖所列输入范围。含持久数组的程序仍不参与 `SAFE` 证明。三个解释器共享前端，后不动点复核与抽象求解也共享局部转换。差分测试可以暴露彼此不一致的结果，无法排除共同的实现错误。一般情形的论证见[归约证明](semantics.md#reduction)和[抽象解释的可靠性](abstract.md#certificate)。

### 按故障定位测试

| 检查层次 | 可核对的行为 |
|---|---|
| [前端与 IR](../tests/test_frontend.py) | 检查声明绑定、遮蔽、静态初始化、短路、循环跳转和无出口路径。拒绝非零持久初值、未初始化局部、写输入数组、指针和宏等构造。破坏源码位置、指令标志或初值时校验失败。 |
| [抽象域](../tests/test_abstract_domain.py) | 枚举端点在 $[-3,3]$ 内的 28 个非空整数区间及其具体值，检查算术、比较、乘法逆像、加宽与变窄的包含关系。另查无穷端点、写零与未写、负数除模和大整数。 |
| [过程间分析](../tests/test_abstract.py) | `g++` 在两个集合中都出现，`g++; g=0;` 与 `g=0; g++;` 分别消掉出口非零和首次写前读。检查多前驱合流、自环重新入队、递归出口收紧后更新调用续点。变窄中断回退到已验证解，故意破坏加宽解后不能给出安全证明。 |
| [SSA 与分支](../tests/test_abstract.py) | 回边上两个 `phi` 交换旧值，重复定义覆盖旧槽，递归帧相互隔离。`int unused=g;` 仍记录读。合流丢失同一条件两次判断之间的相关性时，允许上近似返回 `UNKNOWN`。 |
| [符号执行](../tests/test_symbolic.py) | 检查不同表达式指向同一下标、写零、负下标、输入数组重复读取与跨轮独立、每个动态循环实例的展开上限。求解器 `unknown`、预算为零或截断路径均不能用来构造未经验证的反例。 |
| [发散](../examples/diverge.c) | 输入 1 后接 0，第二轮虽不返回，仍能在第一次读 `g` 时确认错误。循环内写入 `h` 后没有正常出口，故 $g\in R$ 且 $h\notin D$。见[命令行测试](../tests/test_cli.py)与[发散前缀测试](../tests/test_abstract.py)，另覆盖所有输入均发散、辅助函数不返回和无限递归。 |
| [命令行与见证](../tests/test_cli.py)、[选项与报告](../tests/test_cli_options.py) | 检查参数类型、结果与退出码、报告跨目录重放、源码或范围变更、输入文件保护、简化后首个违规读的位置。人为提供不能重放的求解结果时报告 `INTERNAL_ERROR`。 |

<a id="modules"></a>

## 从诊断定位实现

[程序模型](../src/multitest/spec.py)中的 `Program` 把 LLVM 模块、循环和源码位置交给三个解释器。下表按处理顺序列出入口，方便从一条诊断回溯到相应实现。

| 入口 | 职责 |
|---|---|
| [命令行](../src/multitest/cli.py)、[设置](../src/multitest/settings.py)、[输入](../src/multitest/inputs.py)、[整数](../src/multitest/numbers.py) | 解析范围与预算、核验见证和文件指纹、处理大整数及资源上限。 |
| [前端](../src/multitest/frontend/) | `validate.py` 检查 Clang AST，`lower.py` 生成控制流、指令和位置表，`verify.py` 校验模块及项目语义。 |
| [调度](../src/multitest/checker.py) | `auto` 优先尝试标量证明，未能证明安全或有持久数组时转入搜索。`both` 用于核对两个引擎的结论。 |
| [抽象引擎](../src/multitest/abstract/) | `domain.py` 和 `transfer.py` 定义格与局部转换，`equations.py` 构造过程间依赖，`solver.py` 求解，`certificate.py` 复核并重新收集读与出口事件。 |
| [符号引擎](../src/multitest/symbolic/) | `state.py` 维护帧和内存，`executor.py` 探索路径，`match.py` 配对与查询，`model.py` 生成独立的输入符号并提取有限模型。 |
| [具体执行](../src/multitest/concrete.py)、[简化](../src/multitest/simplify.py)、[诊断](../src/multitest/report.py) | 用稀疏内存重放输入对，定位末次写和首个违规读，简化后再次重放，生成可读报告。 |

<a id="course"></a>

## 课程资料与实现的对应关系

[课程主页](https://xiongyingfei.github.io/SA_new/2026/) · [讲义目录](https://xiongyingfei.github.io/SA_new/2026/lectures.html) · [课程材料](https://xiongyingfei.github.io/SA_new/2026/materials.html)

| 讲义 | 对应实现与检查 |
|---|---|
| [语言基础与 CFG](https://xiongyingfei.github.io/SA_new/2026/slides/slides02_basics.pdf)、[SSA 与稀疏分析](https://xiongyingfei.github.io/SA_new/2026/slides/slides11_sparse_analysis.pdf) | [前端与 IR](ir.md#cfg)保留显式内存，在前驱边上并行处理 [SSA 的 `phi` 输入](ir.md#ssa)。 |
| [数据流示例](https://xiongyingfei.github.io/SA_new/2026/slides/slides03_dataflow_analysis_I.pdf)、[框架与条件压缩](https://xiongyingfei.github.io/SA_new/2026/slides/slides04_dataflow_analysis_II.pdf)、[抽象解释](https://xiongyingfei.github.io/SA_new/2026/slides/slides06_dataflow_analysis_IV.pdf) | [抽象域](abstract.md#abstract)区分未写和写零，[分支过滤](abstract.md#filter)用反向约束压缩区间。 |
| [加宽与变窄](https://xiongyingfei.github.io/SA_new/2026/slides/slides05_dataflow_analysis_III.pdf)、[过程间分析](https://xiongyingfei.github.io/SA_new/2026/slides/slides07_interprocedural_analysis_basics.pdf)、[函数摘要](https://xiongyingfei.github.io/SA_new/2026/slides/slides08_interprocedural_analysis_optimization.pdf) | [过程间方程](abstract.md#calls)连接实参与返回摘要，[加宽与变窄工单](abstract.md#worklist)处理循环和递归。 |
| [SMT](https://xiongyingfei.github.io/SA_new/2026/slides/slides13_SMT.pdf)、[符号执行](https://xiongyingfei.github.io/SA_new/2026/slides/slides14_symbolic_execution.pdf) | [符号执行](symbolic.md#symbolic)检查路径可行性和数组下标相等性，提取模型并[连续重放](symbolic.md#replay)。 |
| [关系型抽象域](https://xiongyingfei.github.io/SA_new/2026/slides/slides16_relational_abstraction.pdf) | [合流测试](../tests/test_abstract.py)中，两次相同条件判断之间的关联会丢失，两个上近似集合可能重叠。 |
