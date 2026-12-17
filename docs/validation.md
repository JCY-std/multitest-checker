# 验证方法、工程结构与课程讲义索引

[技术文档目录](README.md) · [快速上手](../README.md) · [项目报告](../report.md) · [固定样例核对](#evidence) · [差分与穷举测试](#delivery) · [源码模块导览](#modules) · [课程讲义对应表](#course)

在仓库根目录下运行 `python -m pytest -q` 即可执行全部自动化测试。若希望单独核对报告中的某一项实验结论，可以直接运行下表对应的测试目标（环境安装见 [README](../README.md#tests)）：

| 希望核对的结论 | 对应的单独测试命令 |
|---|---|
| 四个核心样例及其单行修复/破坏变体与原生 C 参考返回值的一致性 | `python -m pytest -q tests/test_differential.py::test_original_and_mutant_match_native_reference` |
| 三个数组错误样例在手写见证下的残留对象、下标、旧值与返回值对比 | `python -m pytest -q tests/test_cli.py::test_handwritten_replay` |
| 最大子段和（Kadane）的循环不变式、无条件/条件出口清零证明与漏清零反例 | `python -m pytest -q tests/test_abstract.py::test_kadane_nonempty_disjoint_and_conditional_reset` |
| 36 个标量程序与 72 个数组程序的全空间差分验证，以及修复版数组程序的有限穷举 | `python -m pytest -q tests/test_differential.py` |
| 持久数组固定分区、强弱更新、过程间读写、发散路径与分区证明复核 | `python -m pytest -q tests/test_abstract_domain.py tests/test_abstract_arrays.py` |

<a id="evidence"></a>

## 固定样例、单行变体与手工核对指南

### 1. 原程序与单行变体的三元返回值核对

[差分测试](../tests/test_differential.py)中的 `EDITS` 字典为四个代表性样例各定义了**唯一一处单行源码替换**（前三个样例是补上缺失的回退或初始化将其修好，第四个最大子段和样例则是删掉末尾的清零将其改坏；测试先断言替换点在源码中唯一，再于内存中编译变体，不改动磁盘上的原文件）。前三个样例直接读取仓库自带的[手写两轮见证输入](../examples/witnesses/)，最大子段和使用测试内构造的两轮相同输入 `([1], [1])`。

> **注**：手写见证文件（如 `examples/witnesses/dijkstra.json` 中第二轮边权为 `2`）用于固定核对已知输入下的原生 C 返回值，与[项目报告第 4.1 节](../report.md#evaluation)中符号执行自动搜索并向零简化出的反例（如 Dijkstra 第二轮简化为空图、冷启动返回 `-1`）同属合法反例，触发的是同一处违规读位置。

下表中的返回值三元组依次为 **`(第一轮返回值, 紧接第一轮的连续次轮返回值, 全零内存冷启动次轮返回值)`**。测试在具体解释器中令连续次轮设置 `stop_on_bug=False` 跑完全程，同时断言原版与变体是否如期触发违规读：

| 样例程序与参数范围 | 固定的第一轮 → 第二轮输入 | 原程序返回值三元组 | 单行修改后的对照变体 |
|---|---|---|---|
| [KMP](../examples/kmp.c)（$1 \le n, m \le 8$，字符 $1..2$） | `(2, 2, [1,1], [1,1])` → `(2, 1, [1,1], [1])` | `(1, 1, 2)`（漏算一次） | 补上匹配后回退 `p = nxt[p];`：`(1, 2, 2)` |
| [朴素 Dijkstra](../examples/dijkstra.c)（$1 \le n \le 8$，边权 $0..3$） | `(2, [0,1,0,0])` → `(2, [0,2,0,0])` | `(1, 1, 2)`（沿用旧距离） | 补上初始化 `dis[i] = 0;`：`(1, 2, 2)` |
| [并查集](../examples/dsu.c)（$2 \le n \le 8$，`link` 为 $0..1$） | `(2, 1)` → `(2, 0)` | `(1, 1, 0)`（误判连通） | 父节点改为初始化为自身 `fa[i] = i;`：`(1, 0, 0)` |
| [最大子段和](../examples/kadane.c)（$1 \le n \le 8$，元素 $-2..2$） | `(1, [1])` → `(1, [1])` | `(1, 1, 1)`（原本安全） | 删除函数末尾 `cur = 0;` 后：`(1, 2, 1)` |

### 2. 核对首次违规读与首轮末次写的源码坐标

返回值差异展示了错误造成的外部影响，但[违规读的判定](semantics.md#proof)始终以读指令执行时的写集与持久内存值为准。使用上述固定输入做连续两轮重放时，JSON 报告中 `violation.write` 与 `violation.read` 给出的精确 `行:列` 坐标如下：

| 触发错误的程序 | 残留单元与值 | 首轮末次写 → 次轮首次违规读（行:列） | 根因简析 |
|---|---|---|---|
| [KMP 原版](../examples/kmp.c) | `pat[2] = 1` | `7:9` → `25:25` | 第二轮模式长度缩为 `1`，初始化只覆盖了 `pat[1]`；首次完整匹配后未回退 `p`，处理下一字符时越界读到第一轮留下的 `pat[2]`。 |
| [朴素 Dijkstra 原版](../examples/dijkstra.c) | `dis[2] = 2` | `29:21` → `16:29` | 代码以 `0` 表示不可达、非零值表示最短距离加 1。第二轮边权从 `1` 改为 `2`，选点循环却先读到了上一轮残留的 `dis[2] = 2`。 |
| [并查集原版](../examples/dsu.c) | `fa[0] = 1` | `9:5` → `5:19` | `fa[1..n]` 被误初始化为 `0`。第一轮第 19 行合并先写了一次 `fa[0] = 1`，随后第 22 行查询触发的 `find` 在第 9 行路径压缩时再次写入 `fa[0] = 1`；第二轮未重置下标 `0`，在递归调用 `find(0)` 时读到旧值。 |
| [最大子段和删去末尾清零的变体](../examples/kadane.c) | `cur = 1` | `8:9` → `8:9` | 第 8 行复合赋值 `cur += a[i]` 先读后写：第一轮返回后留下 `cur = 1`，第二轮首轮迭代在同一行写入前就读到了它。 |

在核查并查集样例时，可以重点观察报告中读写两处的调用栈：两处均显示 `solve → find → find`。如果只盯着第 19 行的合并语句 `fa[representative] = 1` 而忽略了紧随其后的查询路径压缩，就会把首轮末次写误认成第 19 行。

### 3. 核对最大子段和（Kadane）的安全证明不变式

[抽象解释测试](../tests/test_abstract.py)对最大子段和的原版、条件清零版（`if (cur > 0) cur = 0;`）以及删去清零版分别运行了完整求解与后不动点检验。在原版程序上，全图 13 条方程依赖边全部通过包含检查。打开 `multitest examples/kadane.c --json proof.json` 生成的报告，可以在 `abstract.invariants` 中找到加宽点循环头 `solve[]/%loop.cond+0` 的不变式（字段定义见[抽象域与证明复核](abstract.md#certificate)）：

| 状态槽位 | 循环头推导出的不变式 | 物理含义解读 |
|---|---|---|
| `locals["n.addr"]`、`locals["i.addr"]` | $n \in [1, 8]$，$i \in [0, 8]$ | 进入循环体要求条件 $i < n$ 成立，条件压缩收紧出循环体内 $i \le 7$，因此回边执行 `++i` 回到循环头后依然满足 $i \le 8$。 |
| `globals.cur` | $U = \mathrm{true}$，$J = [0, +\infty)$ | 第 0 次迭代到达循环头时 `cur` 尚未写入（对应冷启动初值 $0$）；一旦进入循环体写过之后，负数分支 `if (cur < 0) cur = 0;` 保证其已写值始终非负。 |
| `globals.best` | $U = \mathrm{false}$，$J = [0, +\infty)$ | 函数入口已执行 `best = 0;`，后续只有当 `cur > best` 时才用正值更新它，因此全程必已写且非负。 |

离开循环后，第 16 行 `cur = 0;` 将 `cur` 强更新为 $(U = \mathrm{false}, J = [0, 0])$，故根返回点只有 `best` 可能非零。若把第 16 行换成 `if (cur > 0) cur = 0;`，假分支结合循环结束时的 $J_{\texttt{cur}} = [0, +\infty)$ 与条件 $\texttt{cur} \le 0$ 同样能收紧出 `cur` 为 $0$，因此依然证得 `SAFE`；反之，若删掉清零语句，`cur` 就会同时落入 $\widehat{R}$ 与 $\widehat{D}$。

更进一步，取具体单轮输入 $n = 1,\ a[0] = 1$：冷启动第一次执行 `cur += a[0]` 时本轮尚未写过 `cur`（见证 $\texttt{cur} \in R$），正常返回时留下 `best = 1`（见证 $\texttt{best} \in D$）。结合上近似包含关系 $R \subseteq \widehat{R}$、$D \subseteq \widehat{D}$，立即确认本例的两个上近似集合均完全精确：

$$
R = \widehat{R} = \{\texttt{cur}\}, \qquad D = \widehat{D} = \{\texttt{best}\}.
$$

### 4. 核对持久数组计数桶的安全证明

运行 `multitest examples/pairs.c --json proof.json` 与 `multitest examples/even_sum.c --json even.json` 可核对两类典型持久数组证明：

- **[相等元素对计数 `pairs.c`](../examples/pairs.c)**（返回前逐项清零）：循环内先读后写使得 $\widehat{R} = \{\texttt{cnt}[0], \texttt{cnt}[1]\}$，返回前通过两次单点强更新将两个桶清回 `0`，故出口 $\widehat{D} = \{\texttt{ans}\}$，二者不相交；
- **[偶数和子数组计数 `even_sum.c`](../examples/even_sum.c)**（入口逐项初始化）：循环前已完成 `cnt[0]` 与 `cnt[1]` 的强更新写入，故 $\widehat{R} = \varnothing$、$\widehat{D} = \{\texttt{cnt}[0], \texttt{cnt}[1]\}$，同样互不相交。

两份报告各自对全图 7 条方程依赖边通过了包含复核；若删去任一程序中的 `cnt[1] = 0;`，默认模式均能立即定位并重放 `cnt[1]` 上的跨轮违规读（循环清零变体的精度对照见[持久数组实例与精度](arrays.md#examples)）。

<a id="delivery"></a>

## 自动验收与测试覆盖体系

### 1. 小输入空间上的跨引擎差分测试与穷举检验

[test_differential.py](../tests/test_differential.py) 覆盖以下三组有限输入空间上的完整核对：

- **36 个组合标量程序的三方对照（`test_complete_finite_inputs`）**：将 3 种入口初始化、4 种计算主体（含分支与循环）和 3 种出口清零方式做笛卡尔积，自动生成 36 个必终止的标量程序，并在输入空间 $n \in \{-1, 0, 1, 2\}$ 上按三步交叉核验：
  1. 用具体解释器对 4 个输入逐一做冷启动运行，汇总出精确集合 $R$ 与 $D$，验证抽象解释器的解通过后不动点复核且严格满足 $R \subseteq \widehat{R}$、$D \subseteq \widehat{D}$；
  2. 对每个程序穷举全部 $4 \times 4 = 16$ 个有序两轮输入对（总计 **576 对**具体两轮运行），直接核验“至少存在一对输入触发违规读”与“$R \cap D \ne \varnothing$”逐程序等价，且只要存在违规读，抽象解释绝不返回 `SAFE`；
  3. 分别以 `strategy="paired"` 和 `strategy="direct"` 单独运行符号执行，断言在这批小规模程序上零截断，且凡有违规读的程序两种策略均能找出可通过重放确认的 `BUG`（无错程序则由纯符号引擎如实返回 `UNKNOWN`）。
- **72 个组合数组程序的分区差分（`test_complete_array_inputs`）**：将 36 种数组读写与清零模式分别实例化在偏移 `0`（命中单点分区）与偏移 `20`（共享同一个多元素无界尾段 `a[16..inf]`）上，并在 $i \in \{0, 1, 2\}$ 上穷举全部 216 次单轮冷启动与 648 对连续两轮调用。测试仅根据公开报告 `regions` 中的闭区间端点将具体读写位置独立投影到对应分区，验证 $\pi(R) \subseteq \widehat{R}$ 与 $\pi(D) \subseteq \widehat{D}$ 全部成立：30 个存在真实违规读的程序均返回 `UNKNOWN`（零漏报），其余 42 个安全程序中有 4 个证得 `SAFE`（生成规则与精度分析见[数组分区实例与实验](arrays.md#examples)）。
- **修复后数组程序的 1,636 对输入穷举（`test_exhaustive_fixed_arrays`）**：对补上单行修复后的三个数组程序，在小规模输入空间上枚举所有有序两轮输入对，确认每对输入下两轮均正常返回且不发生任何违规读：

| 修复后的程序 | 单轮输入空间构造 | 穷举的有序两轮输入对数量 |
|---|---|---:|
| KMP（补 `p = nxt[p];`） | 文本与模式各遍历长度 1 或 2 的 `{1, 2}` 串（各 $2 + 4 = 6$ 种，单轮共 36 种） | $36^2 = 1296$ |
| 朴素 Dijkstra（补 `dis[i] = 0;`） | $n \in \{1, 2\}$，邻接矩阵元素取 `0` 或 `1`（单轮共 $2^1 + 2^4 = 18$ 种） | $18^2 = 324$ |
| 并查集（改 `fa[i] = i;`） | $n \in \{2, 3\}$，`link` 取 `0` 或 `1`（单轮共 4 种） | $4^2 = 16$ |

上述 1,636 对穷举仅覆盖表中列出的小规模输入空间；由于这三个单行修复版依赖按运行期长度的循环初始化或匹配游标回退，固定分区抽象对它们仍保守给出 `UNKNOWN`。同时需要注意，具体执行器与抽象解释器共享同一套编译前端，而后不动点复核器与不动点求解器也共用局部指令转换函数，因此跨引擎差分一致本身并不能替代对共享组件的检验——任意规模下的可靠性仍由[两轮归约定理证明](semantics.md#reduction)、[分区投影可靠性论证](arrays.md#evidence)以及下表的分模块单元测试共同保障。

### 2. 分层单元测试定位表

| 测试模块与层次 | 重点核验的行为与边界条件 |
|---|---|
| [**前端解析与 IR 校验**](../tests/test_frontend.py) | 核对词法拦截、中文 UTF-8 偏移与块内同名 `static` 隔离、左值单次求值、不折叠溢出常量、短路分支 CFG、循环 `break`/`continue` 目标以及无递归基例时的无返回识别；对 50 余种越界语法逐一验证均带精确 `行:列` 报错；人为篡改源位置、添加 `nsw` 标志或改成非零全局初值时断言 `verify` 立即拒绝。 |
| [**抽象域代数性质**](../tests/test_abstract_domain.py) | 穷举端点在 $[-3, 3]$ 内的全部 28 个非空整数区间（784 对组合）及其具体整数元素，逐一验证加、减、乘、除、模、六种比较、乘法反向区间收缩以及阈值加宽/变窄的偏序包含关系；专项测试 $\pm\infty$ 端点（如 `0 * ±∞ == 0`）、500 位十进制大整数与 `(U, J)` 格操作。 |
| [**持久数组固定分区**](../tests/test_abstract_arrays.py) | 核验动态区间分段、单点强更新与多格/多元素弱更新、分支下标收紧与防反向污染、同名块内 `static` 数组与只读形参隔离、跨函数与递归数组写入、发散路径读取与根出口收集；通过故障注入删格、破坏尾段或篡改标签，验证复核器与调度器拒绝不完整证据并正确向符号搜索传递基对象名。 |
| [**过程间抽象解释与回退**](../tests/test_abstract.py) | 验证 `g++`、`g++; g=0;`、`g=0; g++;` 三种经典模式对 $\widehat{R}, \widehat{D}$ 的区分；测试多前驱合流、自环无循环元数据时的变窄、互递归栈帧隔离与出口摘要唤醒续点；通过故障注入验证变窄超时安全回退到 $X^+$、损坏的后不动点或位宽预算耗尽绝不能签发 `SAFE`。 |
| [**SSA 并行 `phi` 与相关性损失**](../tests/test_abstract.py) | 构造回边上两个 `phi` 互换寄存器的原生 IR 测试并行快照读取；验证死变量读取 `int unused = g;` 不丢失、写后分支反推不污染新内存；验证同一条件分两次 `if (n > 0)` 判断时保守返回 `UNKNOWN` 而非误判。 |
| [**有界符号执行双策略**](../tests/test_symbolic.py) | 对 `paired` 与 `direct` 参数化运行同一套用例：测试同路径异命名空间自配对、不同表达式指向同一下标、末次写零覆盖、负下标与越过 32 位上限的大下标、嵌套输入数组一致性、动态内层循环独立计数，以及被截断路径或 Z3 返回 `unknown` 时绝不伪造出口或未证实反例。 |
| [**发散与不终止路径**](../examples/diverge.c) | 结合 [test_cli.py](../tests/test_cli.py) 与 [test_abstract.py](../tests/test_abstract.py)，覆盖“第一轮返回、第二轮死循环内违规读”、“全输入死循环致 $D = \varnothing$”、“辅助函数死循环”与“无基例无限递归”。 |
| [**CLI 契约与报告重放**](../tests/test_cli.py)、[**选项与路径保护**](../tests/test_cli_options.py) | 验证五种结论与退出码 `0..4`、跨工作目录相对路径重放、源码或范围篡改后的 SHA-256 指纹拦截、拒绝覆盖任何输入文件、重复 JSON 键拦截、反例简化不改变首错坐标，以及注入伪造求解器模型时准确触发 `INTERNAL_ERROR`（退出码 `4`）。 |

<a id="modules"></a>

## 源码模块导览

[spec.py](../src/multitest/spec.py) 中的 `Program` 数据结构充当编译前端与三套解释器之间的唯一契约，封装了校验通过的 `llvmlite.ir.Module`、循环三元组列表以及每条指令到源码行列/文本的映射表。下表按一次检查请求的执行顺序列出各源码模块：

| 模块路径 | 核心职责 |
|---|---|
| [cli.py](../src/multitest/cli.py)、[settings.py](../src/multitest/settings.py)、[inputs.py](../src/multitest/inputs.py)、[numbers.py](../src/multitest/numbers.py) | 命令行参数解析、配置与范围 JSON 严格校验、输入输出路径冲突保护、SHA-256 指纹计算以及 65,536 位大整数预算控制。 |
| [frontend/](../src/multitest/frontend/)（`validate.py`、`lower.py`、`verify.py`） | `validate.py` 基于 `libclang` 校验受限 C11 AST；`lower.py` 生成未优化的显式访存 LLVM IR 与源码坐标；`verify.py` 执行 LLVM 模块校验与项目语义白名单核查。 |
| [checker.py](../src/multitest/checker.py) | 顶层编排器：默认优先运行抽象解释并二次核验分区与判交证据的一致性；未证出时将重叠分区的基对象名传给符号执行作为优先级提示，对求得的候选反例执行连续具体重放确认（`both` 模式交叉核对双引擎结论）。 |
| [abstract/arrays.py](../src/multitest/abstract/arrays.py) | 扫描常量下标与参数范围端点生成确定性切点，构建完整覆盖整数轴 $\mathbb{Z}$ 的固定数组分区，独立校验布局合法性并按下标区间检索相交候选分区。 |
| [abstract/](../src/multitest/abstract/)（`domain.py`、`transfer.py`、`equations.py`、`solver.py`、`certificate.py`） | `domain.py` 定义区间与 $(U, J)$ 乘积格；`transfer.py` 实现局部指令转换、并行 `phi` 与正反向条件压缩；`equations.py` 展开 $k$-调用串过程间依赖图并识别加宽点；`solver.py` 运行工作列表上升加宽与下降变窄；`certificate.py` 独立复核后不动点并收集 $\widehat{R}, \widehat{D}$。 |
| [symbolic/](../src/multitest/symbolic/)（`state.py`、`executor.py`、`match.py`、`model.py`） | `state.py` 维护不可变路径状态；`executor.py` 按 BFS 推进精确指令级符号执行；`match.py` 管理增量 Z3 作用域、冷启动事件配对与优先级轮转；`model.py` 管理双轮符号命名空间并从无限 SMT 数组投影提取有限具体输入。 |
| [concrete.py](../src/multitest/concrete.py)、[simplify.py](../src/multitest/simplify.py)、[report.py](../src/multitest/report.py) | `concrete.py` 在稀疏持久内存上连续重放两轮输入，追踪首轮末次写与次轮首次违规读并对比冷启动返回值；`simplify.py` 在保持首错位置不变的前提下化简输入；`report.py` 渲染面向源码定位的终端摘要。 |

<a id="course"></a>

## 《软件分析技术》课程讲义与本项目的对应关系

[2026 秋课程主页](https://xiongyingfei.github.io/SA_new/2026/) · [课程讲义目录](https://xiongyingfei.github.io/SA_new/2026/lectures.html) · [课程项目与参考材料](https://xiongyingfei.github.io/SA_new/2026/materials.html)

| 课程讲义主题 | 在本项目中的落地设计与验证位置 |
|---|---|
| [语言基础与 CFG](https://xiongyingfei.github.io/SA_new/2026/slides/slides02_basics.pdf)、[SSA 与稀疏分析](https://xiongyingfei.github.io/SA_new/2026/slides/slides11_sparse_analysis.pdf) | [前端与 IR](ir.md#cfg) 将可变对象保留为显式 `load`/`store`，对表达式采用 SSA 表示，并在前驱边快照上并行求值 [`phi` 节点输入](ir.md#ssa)。 |
| [数据流分析实例](https://xiongyingfei.github.io/SA_new/2026/slides/slides03_dataflow_analysis_I.pdf)、[数据流框架与条件压缩](https://xiongyingfei.github.io/SA_new/2026/slides/slides04_dataflow_analysis_II.pdf)、[抽象解释理论](https://xiongyingfei.github.io/SA_new/2026/slides/slides06_dataflow_analysis_IV.pdf) | 设计 $(U_g, J_g)$ 乘积[抽象域](abstract.md#abstract)精确区分“本轮未写”与“已显式写零”；在每条分支边上执行多轮正反向[条件区间压缩](abstract.md#filter)。 |
| [加宽与变窄](https://xiongyingfei.github.io/SA_new/2026/slides/slides05_dataflow_analysis_III.pdf)、[过程间分析基础](https://xiongyingfei.github.io/SA_new/2026/slides/slides07_interprocedural_analysis_basics.pdf)、[函数摘要与过程间优化](https://xiongyingfei.github.io/SA_new/2026/slides/slides08_interprocedural_analysis_optimization.pdf) | [过程间方程](abstract.md#calls)结合 $k$-调用串上下文克隆与正常返回摘要；[基于工作列表的阈值加宽与变窄迭代](abstract.md#worklist)保证循环与互递归上的有限步收敛与区间精度恢复。 |
| [过程内指针分析，第 31–32 页](https://xiongyingfei.github.io/SA_new/2026/slides/slides09_pointer_analysis.pdf#page=31) | [持久数组固定分区](arrays.md#layout)结合有限元素展开与无界区间摘要，在[数组写入转换](arrays.md#transfer)中严格区分“下标与分区同为单点”的强更新与多格/多元素弱更新。 |
| [SMT 求解理论](https://xiongyingfei.github.io/SA_new/2026/slides/slides13_SMT.pdf)、[符号执行](https://xiongyingfei.github.io/SA_new/2026/slides/slides14_symbolic_execution.pdf) | [符号执行器](symbolic.md#symbolic)利用 Z3 整数与数组理论判定路径可行性及符号下标别名，结合两轮归约定理实现[冷启动事件配对](symbolic.md#paired)，并通过[连续具体重放](symbolic.md#replay)消除误报。 |
| [关系型抽象域](https://xiongyingfei.github.io/SA_new/2026/slides/slides16_relational_abstraction.pdf) | 在 [test_abstract.py](../tests/test_abstract.py) 的路径相关性测试与报告第 5 节中分析非关系型区间域在两次相同条件判断合流时的精度边界，并指明面向持久数组前缀清零的关系型分段抽象扩展方向。 |
