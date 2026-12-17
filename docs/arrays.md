# 持久数组的固定分区分析

[技术文档目录](README.md) · [抽象解释](abstract.md) · [分区算法](#layout) · [读写与强弱更新](#transfer) · [证明条件与报告](#evidence) · [实现索引](#implementation) · [实例与精度](#examples)

对于包含文件级全局数组或函数块内 `static` 数组的程序，抽象解释器在不动点求解开始前，会先为每个持久数组划定一组**固定的有限下标区间（fixed index partition）**。划分出的每一段都作为一个独立的抽象内存格，直接复用[持久标量的 `Cell(U, J)` 抽象域](abstract.md#abstract)，并与标量共享同一套冷启动过程间方程。由于分区在求解期间保持固定不变，循环与递归依然由现有的工作列表加宽、变窄算法统一求解，由此得到的多轮安全证明完全不依赖有界符号执行的展开上限。

读者可先运行 `multitest examples/pairs.c --json pairs-proof.json`，结合生成的 `abstract.regions`、`abstract.reads`、`abstract.writes` 与 `abstract.returns` 字段对照阅读本文。

## 1. 设计动机与目标性质

考察下面这段同时读写同一全局数组的小程序：

```c
static int a[4];
int solve(int i) {
    int old = a[0];
    a[i] = 1;
    return old;
}
```

当参数范围为 $i \in [1, 3]$ 时，冷启动下的首次写前读位置集合为 $R = \{a[0]\}$，正常返回时可能残留非零值的位置集合为 $D = \{a[1], a[2], a[3]\}$，二者互不相交，任意多轮调用均安全。如果把整张数组粗略折叠为单个抽象对象（array smashing），分析器就会误以为读写发生在同一位置而产生虚假交集；反之，只要把下标 `0` 与 `[1, 3]` 划分到不同的区间段中，即可直接证出 $\widehat{R} \cap \widehat{D} = \varnothing$。而当输入范围放宽为 $i \in [0, 3]$ 时，分区上的交集恰好保留为 $\{a[0]\}$，连续两次调用 `solve(0)` 也确实会触发跨轮违规读。

固定分区抽象旨在覆盖竞赛代码中三类常见的持久数组安全模式：

- **同一数组内的读写下标分离**：例如保留 `a[0]` 作为哨兵只读不改，或读下标与写下标分别落在两个互不相交的区间内；
- **进入主循环前已完成逐项初始化**：例如预先显式初始化固定数量的计数桶，此后即使在循环中通过动态计算的变量下标反复弱更新，各桶依然能保持“本轮必已写入”（$U = \mathrm{false}$）的事实；
- **函数返回前逐项清零**：允许循环体内先发生首次写前读（计入 $\widehat{R}$），只要在正常返回前将用过的各单点元素逐一显式写回 `0`，使出口处对应分区的非零集合为空，同样能证明任意多轮安全。

这一设计对应《软件分析技术》[第 09 讲：过程内指针分析，第 31–32 页](https://xiongyingfei.github.io/SA_new/2026/slides/slides09_pointer_analysis.pdf#page=31)中的有限数组展开、下标分区与弱更新机制；[Goblint 的数组抽象域](https://goblint.github.io/analyzer/goblint/ArrayDomain/index.html)同样区分了单格摘要、定长展开与静态分区。对于“用循环按变量上界 `n` 清零数组前缀”等更复杂的写法，则往往需要引入类似 [Frama-C Eva 的循环语义展开](https://www.frama-c.com/2018/12/14/New-loop-unroll-annotation-in-Frama-C-18.html)或 [FunArray 的参数化符号分段](https://www.microsoft.com/en-us/research/publication/a-parametric-segmentation-functor-for-fully-automatic-and-scalable-array-content-analysis-2/)，在固定分区精度不足时可作为后续扩展参考。

<a id="layout"></a>

## 2. 分区算法与抽象域

### 2.1 预先生成切点，全图所有上下文共用

在构建方程组前，分析器为每个 LLVM 持久数组对象 $A$ 选定一组严格递增的有限整数切点 $c_1 < c_2 < \dots < c_m$（每个切点表示一个新分区的左端点），将全体数学整数下标 $\mathbb{Z}$ 划分为 $m + 1$ 个首尾相接、互不重叠的整数闭区间：

$$
[-\infty, c_1 - 1],\quad [c_1, c_2 - 1],\quad \ldots,\quad [c_{m-1}, c_m - 1],\quad [c_m, +\infty].
$$

其中 $\pm\infty$ 表示无界尾段。按照[全函数数组语义](semantics.md#language)，分区表始终完整覆盖整个 $\mathbb{Z}$（包括负下标以及大于等于声明长度的下标）：即便数组声明为 `int a[1]`，至少也会切出 $[-\infty, -1]$、$[0, 0]$、$[1, +\infty]$ 三段，绝不会把越界下标与 `a[0]` 混为同一元素。块内 `static` 数组按前端提升后的独立 LLVM 全局对象分别建表；`solve` 的只读输入数组形参不跨轮保留，每次读取仍直接返回配置的元素范围区间。

[数组分区模块](../src/multitest/abstract/arrays.py)通过内部常量 `PREFIX = 16` 与 `MAX_CUTS = 32` 控制单个数组的分区规模，按以下固定顺序收集切点：

```text
cuts ← {0, 1, ..., min(声明长度 N, PREFIX)}     # 预先将前 min(N, 16) 个元素拆为单点段
for k in 本数组 GEP 指令中出现的去重常量下标（按数值升序）:
    try_add(k, k)                                # 尝试成对加入切点 {k, k + 1}
for (l, h) in 全部形参的去重输入区间（按 (l, h) 字典序升序）:
    try_add(l, h)                                # 尝试成对加入切点 {l, h + 1}
将 cuts 按升序转为连续闭区间，并在首尾补齐 [-∞, c₁ - 1] 与 [cₘ, +∞]
```

切点收集遵循三条确定性规则：

- **IR 常量下标扫描**：只需对模块做一次线性扫描，按数组基对象收集持久数组 `getelementptr` 末尾操作数中的整数字面量，以及由一元负号生成的 `sub 0, 字面量` 负常量下标；其余非常量下标表达式留待抽象执行阶段用区间求值。
- **参数范围端点提示**：输入范围既包括标量形参区间，也包括只读输入数组的元素区间。参数端点仅作为切点候选提示，不影响形参自身的取值范围——例如 $i \in [100, 149]$ 与 $j \in [150, 199]$ 会提供 `100`、`150`、`200` 三个切点，恰好将 `[100, 149]` 与 `[150, 199]` 切成两个互不重叠的区间段。
- **预算上限与原子添加**：`try_add(lo, hi)` 先计算尚未在 `cuts` 中的新增切点集合 $\{lo, hi + 1\} \setminus \mathrm{cuts}$；若整组并入后切点总数超过 `MAX_CUTS`（32 个），或某个新增切点 $c$ 及其左邻 $c - 1$ 超出 [65,536 位整数预算](../src/multitest/numbers.py)，则整组跳过。按数值升序而非指令出现顺序筛选，保证了分区结果与代码书写次序无关；超出切点预算的下标不会丢失，仍由包含它的较粗区间段安全代表。求解全过程中绝不动态增删或移动切点。

以上述第 1 节中的 `int a[4]`（参数 $i \in [1, 3]$）为例，切点集为 $\{0, 1, 2, 3, 4\}$，共生成 $[-\infty, -1]$、$[0, 0]$、$[1, 1]$、$[2, 2]$、$[3, 3]$、$[4, +\infty]$ 六个分区。一般地，每个持久数组至多产生 33 个分区，状态空间维度与循环迭代次数及数组声明长度的数量级均无关。

### 2.2 分区抽象状态的语义

在乘积状态 `State.memory` 中，持久标量仍以 `GlobalVariable` 为键，持久数组则以各个区间段 `Region(base, lo, hi)` 为键。每个非空分区 $B = [l_B, h_B]$ 维护一个二元组 $(U_B, J_B)$，要求对该程序点覆盖的每条冷启动执行路径、以及**段内的每一个整数下标 $k \in B$**，其真实写入状态 $w_k \in \{\text{未写}, \text{已写}\}$ 与当前内存值 $v_k \in \mathbb{Z}$ 同时满足：

$$
(w_k, v_k) \in
\{\, (\text{未写}, 0) \mid U_B = \mathrm{true} \,\}
\;\cup\;
\{\, (\text{已写}, v) \mid v \in \gamma(J_B) \,\}.
$$

理解多元素分区的二元组时，需要特别注意两个分量的量化方向：

- **$U_B$ 是全段“存在未写元素”的可能标记**：只要段 $B$ 内**有任何一个元素**在某条可达路径上本轮尚未写过，$U_B$ 就必须为 $\mathrm{true}$；只有当段 $B$ 内的**所有元素**在所有到达路径上都已在本轮写入过时，$U_B$ 才能为 $\mathrm{false}$。
- **$J_B$ 是段内所有已写元素取值的公共包络**：$J_B$ 覆盖段内各个已写元素的当前值，不要求段内不同元素持有相同的整数。冷启动入口处每格均为 $(\mathrm{true}, \bot_I)$；若某个非空段出现 $(\mathrm{false}, \bot_I)$（既无未写元素、又无任何合法的已写值），则表明当前路径状态不可达。

| 格操作 | 逐分区运算规则 |
|---|---|
| **偏序（$\sqsubseteq$）** | $(U_1 \Rightarrow U_2)$ 且 $J_1 \sqsubseteq J_2$ |
| **路径合流（$\sqcup$）** | $(U_1 \lor U_2,\ J_1 \sqcup J_2)$，其中区间并运算取凸包 |
| **阈值加宽（$\nabla$）** | $U$ 取逻辑或，$J$ 沿用标量的延迟静态阈值加宽 |
| **变窄迭代（$\triangle$）** | 在确认新候选状态包含于旧状态后，$U$ 直接采纳候选值，$J$ 沿用标量的阈值端点变窄 |

全图所有函数上下文、程序点与返回摘要均共享完全相同的持久键集。若程序含有 $G$ 个持久标量与 $A$ 个持久数组，则每个可达状态至多包含 $G + 33A$ 个持久格——相较纯标量分析仅增加了有限个独立坐标分量，因此工作列表调度顺序、加宽点选取及有限步终止性证明均无需改动。

<a id="transfer"></a>

## 3. LLVM IR 读写、强弱更新与条件压缩

[前端模块校验器](../src/multitest/frontend/verify.py)保证了数组寻址指令只有两种固定形态：持久数组为 `getelementptr @A, 0, k`，只读数组形参为 `getelementptr %a, k`。转换函数直接根据基指针的 LLVM 对象类型区分二者，即使局部形参与全局数组同名也绝不会混淆。`getelementptr` 指令本身不产生副作用；执行到 `load` 或 `store` 时，[局部转换模块](../src/multitest/abstract/transfer.py)从 `ptr.operands[0]` 取出目标数组 $A$，并用 `state.get(ptr.operands[-1])` 直接读取已求值的下标区间 $I$。

设某次持久数组访问的下标区间为 $I = [l_I, h_I]$，待写入的值区间为 $V$。分析器在数组 $A$ 的分区表 $\Pi_A$ 中找出所有与 $I$ 相交的候选分区：

$$
T(A, I) = \{\, B \in \Pi_A \mid l_B \le h_I \;\land\; l_I \le h_B \,\}.
$$

在可达状态上，非空下标区间 $I$ 必定至少命中 $\Pi_A$ 中的一段（若 $I = \top_I = [-\infty, +\infty]$，则命中 $A$ 的全部分区）。数组读写的局部转换规则如下：

```text
load A[k]（下标区间为 I）:
    value ← ⊥_I
    for B in T(A, I):
        observe_read(B, I, memory[B])            # 在最终证据收集阶段记录读前状态
        value ← value ⊔ memory[B].value          # 若 U_B 为真，Cell.value 自动并入 [0, 0]
    将 value 写入该 load 指令对应的 SSA 槽位

store V -> A[k]（下标区间为 I）:
    for B in T(A, I):
        old ← memory[B]
        if l_I == h_I == l_B == h_B:             # 下标区间与目标分区均为同一单点 [k, k]
            memory[B] ← Cell(False, V)           # 强更新（strong update）
        else:
            memory[B] ← Cell(old.U, old.J ⊔ V)   # 弱更新（weak update）
        observe_write(B, I, memory[B])           # 在最终证据收集阶段记录写后状态
```

其中未命中的分区保持原状；自增 `++A[i]` 与复合赋值 `A[i] += e` 已由前端拆解为“单次求址 → `load` → 算术运算 → `store`”，自然按上述两条规则顺序执行。注意弱更新是将新值区间 $V$ 并入旧的**已写值区间 $J_B$**（`Cell.weak_store`），而非并入包含冷启动零值的 `Cell.value`，从而继续由 $U_B$ 精确区分“未写初值零”与“显式写入的数值”。

### 3.1 为什么两类非单点情形都必须采用弱更新

只有当**访问下标区间 $I$ 与命中分区 $B$ 同时退化为同一个单点整数 $[k, k]$** 时，本次写入才确定无疑地覆盖了分区 $B$ 代表的全部内存位置，允许执行强更新；只要破坏了其中任何一个条件，就必须退化为弱更新：

| 访问情形 | 不能执行强更新的具体反例 |
|---|---|
| **下标不确定**（如 $I = [0, 1]$，同时命中两个单点分区 $[0, 0]$ 与 $[1, 1]$） | 单次具体执行只会写入其中一个元素。考察 `int x = a[0]; a[0] = 1; a[i] = 0;`（$i \in [0, 1]$）：当 $i = 1$ 时，`a[i] = 0` 实际写的是 `a[1]`，`a[0]` 仍残留非零值 `1`。若误对 `a[0]` 做强更新清零，就会漏报连续调用时的违规读。 |
| **分区含多个元素**（如 $I = [20, 20]$，命中粗粒度分区 $[16, 99]$） | 尽管下标已是精确常量 `20`，本次赋值也只改写了该分区 84 个下标中的一个。若此前 `a[21] = 1` 已留下非零值，执行 `a[20] = 0` 绝不能抹去整个分区的非零上界，更不能把尚未写过的 `a[22]` 标为已写。 |

同时也要注意弱更新的正面保持性质：**如果某个分区在进入循环前已经通过逐项强更新满足了 $U_B = \mathrm{false}$，后续对该分区的任何弱更新（$U_B \gets \mathrm{false}$）都会继续保持 $U_B = \mathrm{false}$**。正是依靠这一性质，分析器能够顺利证明“先显式初始化各个计数桶、再在循环中用动态下标更新桶计数”的一类程序安全。

### 3.2 分支条件压缩、循环与过程间传递

- **只收紧下标与读取结果，不反向污染数组分区**：分支边上的[正反向条件压缩](abstract.md#filter)照常收紧下标变量——例如沿 `if (i == 1)` 的真分支可将 `i` 收紧为 $[1, 1]$，使块内的 `a[i] = 7;` 精确触发对 `a[1]` 的强更新。但当分支条件本身包含数组读取（如 `if (a[i] == 0)`，$i \in [0, 1]$）时，反向依赖追踪在 `getelementptr` 访存处停止，只收紧该 `load` 产出的 SSA 寄存器区间，**绝不把 `0` 反写回所有候选分区**——因为当 $i = 0$、`a[0] = 0` 时该条件即可成立，此时另一元素 `a[1]` 完全可能仍保持非零值 `1`。
- **跨基本块下标与 SSA 槽位复用**：循环内重复执行同一条数组 `load` 时直接覆盖其 SSA 结果槽；跨基本块的复杂下标与右值（如短路逻辑表达式 `a[i + 1] = (i > 0 && i < 2);`）沿用原有的 SSA 帧与并行 `phi` 语义。
- **过程间摘要与循环合流**：函数调用入边完整传入当前所有标量与数组分区的 $(U, J)$ 状态，被调函数的正常返回摘要传出更新后的全部持久格与返回值，调用续点恢复调用者局部帧并接收摘要中的持久内存；递归函数同样通过 $k$-调用串上下文展开求解。循环头照常合并入口边与回边状态，不引入额外的归纳变量分段推断——即使某个 `for` 循环在具体语义上恰好遍历了某段的全部下标，固定分区分析也保守地按弱更新处理。

<a id="evidence"></a>

## 4. 证明条件、独立复核与报告格式

### 4.1 统一分区映射下的可靠性论证

记具体持久位置集合为 $P$，抽象持久格集合（全部持久标量与全部持久数组分区）为 $\mathcal{L}$，定义投影映射 $\pi : P \to \mathcal{L}$：将每个持久标量映射到其自身，将每个具体数组元素 $(A, k)$ 映射到分区表 $\Pi_A$ 中包含整数 $k$ 的**唯一分区** $B$。不动点求解并复核通过后，分析器在可达基本块上按如下规则收集两个抽象集合：

- **写前读上近似 $\widehat{R} \subseteq \mathcal{L}$**：遍历所有可达上下文的可达数组/标量读指令（含辅助函数、递归调用与不终止路径的有限前缀），将读取前满足 $U_B = \mathrm{true}$ 的所有候选格 $B$ 加入 $\widehat{R}$；
- **正常返回非零上近似 $\widehat{D} \subseteq \mathcal{L}$**：仅在最外层 `solve[()]` 的可达正常返回指令处，将满足 $J_B \not\sqsubseteq [0, 0]$ 的所有格 $B$ 加入 $\widehat{D}$（无可达正常返回时 $\widehat{D} = \varnothing$）。

**可靠性证明概要：** 对任意合法输入下的具体冷启动执行前缀按步数归纳。冷启动初态中所有元素均未写且值为 $0$，被初始种子每格的 $(\mathrm{true}, \bot_I)$ 覆盖；每步实际访问的数组下标 $k$ 必落在下标区间 $I$ 内，因而 $\pi(A, k) \in T(A, I)$，读取结果区间包含真实读值，强更新精确改写单点分区，弱更新同时包络被改写元素的新值与同段其余元素的原有状态。由此保证具体冷启动集合在 $\pi$ 下的像满足：

$$
\pi(R) \subseteq \widehat{R}, \qquad \pi(D) \subseteq \widehat{D}.
$$

由于 $\pi$ 是定义在全体持久位置 $P$ 上的确定单值映射，若存在某个具体位置 $x \in R \cap D$，其所在格 $\pi(x)$ 必然同时属于 $\pi(R)$ 与 $\pi(D)$，进而属于 $\widehat{R} \cap \widehat{D}$。因此，只要复核通过且 $\widehat{R} \cap \widehat{D} = \varnothing$，就必然有 $R \cap D = \varnothing$，由[两轮归约定理](semantics.md#reduction)即可严格证明任意多轮调用安全（`SAFE`）。反之，当两个不同下标 $k_1 \ne k_2$ 落入同一粗分区时，即便 $R \cap D = \varnothing$ 也可能出现 $\widehat{R} \cap \widehat{D} \ne \varnothing$；此时抽象解释保守返回 `UNKNOWN`，在默认模式下交由符号执行与具体重放在元素粒度上判定是否真有 `BUG`。

**双重独立复核流程：**

1. [证明复核器 `certificate.verify`](../src/multitest/abstract/certificate.py) 先独立校验分区布局 `Layout.valid`：核对分区表恰好覆盖模块中的全部持久数组，且每个数组的分区非空、整数端点首尾紧邻（$l_i = h_{i-1} + 1$）、互不重叠、首尾两端分别为 $-\infty$ 与 $+\infty$；接着检查冷启动入口种子包含全部持久格且初值均为 $(\mathrm{true}, \bot_I)$，每个可达状态的持久键集与布局严格一致；最后逐条重算所有方程边的转换结果，验证后不动点覆盖条件 $F(X) \sqsubseteq X$。变窄阶段若中途超时或破坏覆盖条件，只能回退到已通过复核的上升解 $X^+$。
2. 在向外签发结论前，[顶层调度器 `checker.check`](../src/multitest/checker.py) 还会调用 `certificate.consistent`，仅凭公开报告中的 `regions`、`R`、`D`、`overlap` 字段重建分区（按数值下界排序，不依赖 JSON 键顺序），再次交叉核验整数轴覆盖完整性与判交结论的一致性；一旦发现缺失尾段、非法标签或结论矛盾，立即拦截并报告 `INTERNAL_ERROR`。

### 4.2 报告格式与跨引擎协作约定

在报告输出中，持久标量保持变量名，单点分区格式化为 `a[2]`，多元素有界分区与无界尾段分别格式化为 `a[16..99]`、`a[-inf..-1]`、`a[100..inf]`，统一按基对象名与区间数值下界升序排列。第 1 节安全样例生成的 `abstract` 字段核心结构如下：

```json
{
  "status": "SAFE",
  "verified": true,
  "R": ["a[0]"],
  "D": ["a[1]", "a[2]", "a[3]"],
  "overlap": [],
  "regions": {
    "a[-inf..-1]": {"object": "a", "lo": null, "hi": -1},
    "a[0]": {"object": "a", "lo": 0, "hi": 0},
    "a[1]": {"object": "a", "lo": 1, "hi": 1},
    "a[2]": {"object": "a", "lo": 2, "hi": 2},
    "a[3]": {"object": "a", "lo": 3, "hi": 3},
    "a[4..inf]": {"object": "a", "lo": 4, "hi": null}
  }
}
```

- **细粒度访存轨迹**：在 `abstract.reads` 与 `abstract.writes` 中，一次数组访问按命中的候选分区逐条记录——`object` 保存数组基名，`region` 保存分区标签，`index_interval` 记录本次访问时的下标区间，并保留源码行列、`U`、`J` 及读写值区间 `interval`。纯标量程序不生成 `regions` 字段，保持原有精简结构。
- **可疑位置提示与符号搜索引导**：当结论为 `UNKNOWN` 且 `overlap` 非空时，命令行渲染器按 `region` 标签为每个重叠分区定位一处代表性的可能写前读源码坐标；同时调度器将重叠分区映射回底层的数组基名（`object`），作为高优先级提示传给符号执行器（仅调整事件对检查次序，绝不剪除任何其他对象或下标的搜索空间）。

<a id="implementation"></a>

## 5. 实现模块索引

在抽象求解与后不动点复核中，数组访存共用同一套分区查询与强弱更新代码；而在符号执行与具体重放中，数组始终保持逐元素的精确语义。

| 环节 | 对应源码模块 | 核心职责 |
|---|---|---|
| **分区构造与校验** | [arrays.py](../src/multitest/abstract/arrays.py) | `build_layout` 扫描常量下标与参数范围端点生成切点；`Layout.valid` 独立核验整数轴完整覆盖；`Layout.targets` 按下标区间检索相交分区。 |
| **乘积抽象域** | [domain.py](../src/multitest/abstract/domain.py) | `State.memory` 统一管理持久标量与 `Region` 分区格，`Cell.weak_store` 实现保留未写标记与旧值区间的弱更新。 |
| **方程与局部转换** | [equations.py](../src/multitest/abstract/equations.py)、[transfer.py](../src/multitest/abstract/transfer.py) | `Equations` 初始化全局分区布局与冷启动种子；`_array_access` 执行候选段合并读取、单点强更新与多格/多元素弱更新。 |
| **不动点复核与收集** | [solver.py](../src/multitest/abstract/solver.py)、[certificate.py](../src/multitest/abstract/certificate.py) | 工作列表加宽与变窄求解后依次调用 `verify`、`collect` 与 `consistent`，校验分区覆盖并生成有序的分区证明证据。 |
| **顶层调度与终端展示** | [checker.py](../src/multitest/checker.py)、[report.py](../src/multitest/report.py) | 交叉核对抽象结论与分区一致性，按分区标签输出可疑写前读位置，并将重叠分区的基对象名传递给符号搜索优先级队列。 |

<a id="examples"></a>

## 6. 典型实例、精度边界与回归验证

以下实验结果均由 [test_abstract_arrays.py](../tests/test_abstract_arrays.py) 与 [test_differential.py](../tests/test_differential.py) 自动化覆盖。命令行默认（`engine="auto"`）先运行抽象解释；下文中列出的 `UNKNOWN` 特指纯抽象解释阶段（`engine="abstract"`）的结论，默认模式下工具会在此后自动转入有界符号执行继续寻找具体反例。

### 6.1 入口初始化计数桶：统计和为偶数的连续子数组

运行 `multitest examples/even_sum.c`（源码见 [even_sum.c](../examples/even_sum.c)，参数范围见 [even_sum.json](../examples/even_sum.json)）：

```c
static int cnt[2];
int solve(int n, const int a[]) {
    cnt[0] = 1;
    cnt[1] = 0;
    int p = 0;
    int ans = 0;
    for (int i = 0; i < n; ++i) {
        p = (p + a[i]) % 2;
        ans += cnt[p];
        ++cnt[p];
    }
    return ans;
}
```

参数范围设为 $n \in [1, 100000]$、$a[i] \in [0, 100]$。前缀和奇偶性相同的两个位置之间构成一个和为偶数的非空子数组，因此程序用 `cnt[0]` 和 `cnt[1]` 统计偶前缀与奇前缀的出现次数。进入循环前，两次单点强更新已将 `cnt[0]` 与 `cnt[1]` 的未写标记 $U$ 均置为 $\mathrm{false}$；循环体内由取模运算得出 $p \in [0, 1]$，每次 `++cnt[p]` 虽然对两个单点桶做弱更新，但仍保持两格的 $U = \mathrm{false}$，循环头合流也不会重新引入未写路径。分析器由此得出 $\widehat{R} = \varnothing$、$\widehat{D} = \{\texttt{cnt}[0], \texttt{cnt}[1]\}$，在毫秒级时间内直接证出对最高 $10^5$ 次循环迭代与任意多轮调用均 `SAFE`。若删去 `cnt[1] = 0;`，抽象交集立即变为 $\{\texttt{cnt}[1]\}$，符号执行随即给出两轮均为 `n = 1, a[0] = 1` 的具体反例。

### 6.2 返回前逐项清零与循环清零的精度对照：统计相等元素对

运行 `multitest examples/pairs.c`（源码见 [pairs.c](../examples/pairs.c)，参数范围见 [pairs.json](../examples/pairs.json)）：

```c
static int cnt[2];
static int ans;
int solve(int n, const int a[]) {
    ans = 0;
    for (int i = 0; i < n; ++i) {
        int x = a[i];
        ans += cnt[x];
        ++cnt[x];
    }
    cnt[0] = 0;
    cnt[1] = 0;
    return ans;
}
```

参数范围为 $n \in [1, 8]$、$a[i] \in [0, 1]$。程序在循环中直接读取尚未清零的 `cnt[x]`，直到返回前才把两个计数桶清回 `0`。下表对比了三种不同收尾写法在纯抽象解释下的结论，同时列出将两轮输入长度固定为 $n = 2$ 时穷举全部 $4^2 = 16$ 对输入的具体违规统计（三种写法的写前读集合均为 $\widehat{R} = \{\texttt{cnt}[0], \texttt{cnt}[1]\}$）：

| 返回前的清零写法 | 出口非零上近似 $\widehat{D}$ | 纯抽象解释结论 | $n = 2$ 穷举违规对数 |
|---|---|---|---:|
| 如上逐项写零 `cnt[0] = 0; cnt[1] = 0;` | `ans` | `SAFE` | `0 / 16` |
| 漏清第二个桶（仅保留 `cnt[0] = 0;`） | `ans`、`cnt[1]` | `UNKNOWN`（默认模式检出 `BUG`） | `9 / 16` |
| 改用循环清零 `for (int j = 0; j < 2; ++j) cnt[j] = 0;` | `ans`、`cnt[0]`、`cnt[1]` | `UNKNOWN` | `0 / 16` |

表格最后一行清晰展示了固定分区抽象的**精度边界**：尽管循环在具体运行时的确逐一把 `cnt[0]` 和 `cnt[1]` 清成了 `0`，但在循环头合流后循环变量区间为 $j \in [0, 1]$，循环体内的 `cnt[j] = 0` 同时命中两个单点桶，只能执行弱更新（将 `[0, 0]` 并入原有的非零区间 $J$），无法证出旧的非零值已被彻底覆盖。类似地，对于 `a[i] = 1; return a[i];`（$i \in [0, 1]$），非关系型分区状态不记录“后一次读取的下标与前一次写入的下标相等”这一跨语句相关性，也会保守返回 `UNKNOWN`。

### 6.3 专项回归测试覆盖

- **分区预算与极端下标测试**（[test_abstract_domain.py](../tests/test_abstract_domain.py)）：覆盖负下标、超出声明长度的越界下标、$2^{80}$ 与近 65,536 位极大整数边界、32 切点上限裁剪、单点强更新与多格弱更新代数性质；[test_abstract_arrays.py](../tests/test_abstract_arrays.py) 验证 `a[i] = 1; return a[j];` 在 $i \in [100, 149]$、$j \in [150, 199]$ 下切出两个互不相交的动态区间段并直接证出 `SAFE`。
- **复杂控制流与过程间数组测试**（[test_abstract_arrays.py](../tests/test_abstract_arrays.py)）：覆盖短路逻辑表达式、分支下标收紧与数组条件防误收紧、不同函数内同名 `static` 数组与同名只读数组形参隔离、跨函数数组读写与递归初始化，以及“一条路径写 `a[-1] = 1` 正常返回、另一条路径在死循环内读 `a[-1]`”的发散路径交集。
- **证据篡改拦截与命令行定位测试**（[test_abstract_arrays.py](../tests/test_abstract_arrays.py)、[test_cli_options.py](../tests/test_cli_options.py)）：通过故障注入故意删减分区格、移除无界尾段、伪造分区标签或篡改 `overlap`，断言复核器与顶层调度器拒绝签发缺失证据的 `SAFE`（报 `UNKNOWN` 或 `INTERNAL_ERROR`）；同时核验 CLI 输出的可疑分区读坐标与符号搜索的对象级优先级传递。
- **竞赛数组错误样例与单行修复版**：[KMP](../examples/kmp.c)、[朴素 Dijkstra](../examples/dijkstra.c) 与 [并查集](../examples/dsu.c) 原版在默认模式下均自动检出并重放 `BUG`；它们的单行修复版因依赖按运行期长度 `n` 或 `m` 的循环初始化/回退，在固定分区下仍返回 `UNKNOWN`，其小规模空间正确性由 [1,636 对有限穷举回归](validation.md#delivery)覆盖。

### 6.4 72 个组合数组程序的可复现差分实验

[test_differential.py](../tests/test_differential.py) 中的 `test_complete_array_inputs` 在模板 `int a[32]; void solve(int i) { ... }`（$i \in [0, 2]$）上构造了一组系统的完备小域实验。从下表的开头、中间、结尾三行各任选一项顺序拼接为函数体，并将 `Z`、`X`、`Y` 分别替换为 `0 + b`、`i + b`、`(2 - i) + b`，其中偏移字面量 $b \in \{0, 20\}$（保留 `0 + b` 等加法表达式使前端不将其视为 GEP 字面量切点，从而让 $b = 0$ 全部落入单点分区 `a[0]`..`a[2]`，而 $b = 20$ 全部落入同一个多元素尾段 `a[16..inf]`）：

| 代码段位置 | 候选语句片段 |
|---|---|
| **入口段（3 种）** | 空语句、`a[Z] = 0;`、`if (i > 0) a[X] = 1;` |
| **主体段（4 种）** | `a[X] += 1;`、`a[Z] = a[X] + 1;`、`a[X] = 1; int old = a[Y];`、`a[X] = 1; int old = a[X];` |
| **收尾段（3 种）** | 空语句、`a[Z] = 0;`、`a[X] = 0;` |

全部 $2 \times 3 \times 4 \times 3 = 72$ 个程序、每个程序穷举 $3$ 次单轮冷启动与 $3^2 = 9$ 对连续两轮输入的结果如下：

- **零漏报与集合包络全部成立**：全部 $216$ 次单轮冷启动的具体读写集合按报告 `regions` 端点投影后均满足 $\pi(R) \subseteq \widehat{R}$ 与 $\pi(D) \subseteq \widehat{D}$；全部 $648$ 对连续两轮具体执行中，凡存在真实违规读的 **30 个有错程序**，抽象解释无一例外保留了非空交集并返回 `UNKNOWN`（绝无误判 `SAFE`）。
- **安全子集的证明分布**：在其余 **42 个真实安全程序**中，固定分区分析成功证明了 **4 个** `SAFE`（对应 $b = 0$ 单点分区上读写位置分离或常量下标清零的组合），其余 **38 个**因多元素粗段合并或变量下标弱更新而保守返回 `UNKNOWN`（需说明：这批合成程序专门围绕弱更新与下标相关性边界构造，不代表一般竞赛代码上的证明比例）。
