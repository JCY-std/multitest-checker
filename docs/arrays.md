# 持久数组的固定分区抽象

当程序包含全局数组或函数内 `static` 一维数组时，抽象解释引擎通过 [abstract/arrays.py](../src/multitest/abstract/arrays.py) 为每个持久数组建立一套覆盖全体整数下标 $\mathbb{Z}$ 的固定区间分区，并在分区上应用强/弱更新规则。本文档说明分区构造、可靠性证明、精度边界以及报告格式。

## 1. 为什么采用固定区间分区

在我们的操作语义里，持久数组 $a$ 的定义域是全体整数 $\mathbb{Z}$。静态分析若把整个数组合并成一个摘要变量，则对不同下标的写入彼此覆盖不清，连最简单的双桶计数程序（如 `cnt[0]` 和 `cnt[1]`）也无法证明安全；反过来，若在分析过程中动态分裂区间，会显著增加加宽与结果验算的复杂度。

**固定分区**折中了精度与简洁性：在构建数据流方程之前，一次性把每个持久数组的整数下标 $\mathbb{Z}$ 划分为有限个互不相交、首尾相接的闭区间（称为 `Region`）。所有上下文与基本块共享同一套分区，每个分区独立持有一个 [abstract.md](abstract.md) 定义的 `Cell(U, J)`。

## 2. 分区构建与覆盖校验

### 切分启发式（`build_layout`）

每个分区 `Region(base, lo, hi)` 代表下标集合 $[lo, hi] \cap \mathbb{Z}$，命名格式为：

- 单点分区（`lo == hi`）：`a[k]`，例如 `cnt[0]`、`cnt[1]`；
- 多元素分区（`lo < hi`）：`a[lo..hi]`，例如 `cnt[-inf..-1]`、`cnt[2..8]`、`cnt[9..inf]`。

`_partition(base, constants, bounds)` 按以下顺序选择切分点集合 `cuts`（每个切点 $c$ 把区间拆为 $(\dots, c-1]$ 与 $[c, \dots)$）：

1. **小前缀逐点切分**：将 `0 .. min(PREFIX, N)` 加入 `cuts`（`PREFIX = 16`，`N` 为数组声明长度），从而把前缀下标 `0 .. min(16, N) - 1` 逐个切为单点分区，同时天然在最左侧保留负下标尾段 `(-∞, -1]`、在最右侧保留超前缀尾段。
2. **源码常数下标提示**：扫描模块内所有指向该数组的 `getelementptr`，收集常数下标 $k$（包括由 `sub 0, c` 表示的负常量），按升序尝试加入 `{k, k + 1}`，把被显式访问的常数位置切为单点分区。
3. **参数范围边界提示**：将参数范围 JSON 中的所有区间边界 `(lo, hi)` 去重排序，依次尝试加入 `{lo, hi + 1}`。
4. **上限与位宽守卫**：单个数组的切点数上限为 `MAX_CUTS = 32`（最多产生 33 个分区），且每个新增切点 $c$ 及其前驱 $c - 1$ 的二进制位宽不得超过 `MAX_BITS`（65,536）。若加入某组提示会超出上限，直接跳过该提示，不影响已覆盖范围。

最后按排序后的切点序列依次生成：
$$
(-\infty, c_0 - 1],\; [c_0, c_1 - 1],\; \dots,\; [c_{m-1}, +\infty).
$$

### 分区覆盖检查（`Layout.valid`）

无论启发式选出哪些切点，分区结果都必须通过 `Layout.valid(program)` 检查（构造方程与结果验算时各查一次）：

- 映射键集合恰好等于程序中的全部持久数组；
- 每个数组的分区序列非空，首段 `lo == -inf`，末段 `hi == +inf`；
- 每段满足 `lo <= hi`，相邻两段满足 `r[i].lo == r[i - 1].hi + 1`，且所有有限端点均为精确 `int`。

这保证了**任何整数下标（包括负下标或超过声明长度的越界下标）都恰好落入唯一一个分区**，不会因为越界而漏记读写。

## 3. 分区抽象语义与可靠性

设分区把数组 $a$ 的任意具体位置 $(a, k)$ 唯一映射到其所属分区 $\pi(a, k) \in \text{partitions}[a]$（对标量 $g$，记 $\pi(g, \text{None}) = g$）。抽象状态对每个分区 $r$ 维护的 `Cell(U_r, J_r)` 满足如下不变量：

> 对具体冷启动执行在当前程序点上的持久内存与已写集合 $(M, W)$，以及所有下标 $k \in r$：
> - 若 $(a, k) \notin W$，则 $U_r = \text{True}$；
> - 若 $(a, k) \in W$，则 $M(a, k) \in J_r$。

对应 [abstract/transfer.py](../src/multitest/abstract/transfer.py) 中的 `_array_access()`，读写转移规则如下：

### 数组读（`load`）

1. 读取下标表达式的抽象区间 $I$，找出所有与 $I$ 相交的分区集合 $T = \{r \mid r.\text{lo} \le I.\text{hi} \land I.\text{lo} \le r.\text{hi}\}$；
2. 若 $I$ 为空或 $T$ 为空，抛出 `Unverified`；
3. 对每个 $r \in T$：若 $U_r = \text{True}$，将 $r$ 记入 $\widehat{R}$；读出的结果区间取 $\bigsqcup_{r \in T} \text{cell}_r.\text{value}$。

### 数组写（`store`）：强更新 vs. 弱更新

设待写入值的抽象区间为 $V$，对每个命中分区 $r \in T$：

- **强更新**：当且仅当下标区间与该分区是**同一个单点**
  $$
  I.\text{lo} = I.\text{hi} = r.\text{lo} = r.\text{hi}
  $$
  时，该次写入必然精准覆盖 $r$ 所代表的唯一元素，执行强更新 `Cell(False, V)`（清除未写标志并替换旧值区间）。
- **弱更新**：除此之外的所有情形（下标区间跨越多个整数，或命中分区本身包含多个元素），该次写入至多覆盖分区中的部分元素，因此对每个 $r \in T$ 执行弱更新 `cell.weak_store(V) = Cell(U_r, J_r ⊔ V)`——保持 $U_r$ 不变，仅把写入值并入 $J_r$。

### 可靠性结论

在上述规则下，如果方程解通过 `verify()` 检验，则任意具体冷启动执行在任意步的写前读位置与正常返回时的非零位置经 $\pi$ 投影后，必有
$$
\pi(R) \subseteq \widehat{R}, \qquad \pi(D) \subseteq \widehat{D}.
$$
特别地，若 $\widehat{R} \cap \widehat{D} = \varnothing$，由于任意位置 $\ell \in R \cap D$ 都会满足 $\pi(\ell) \in \widehat{R} \cap \widehat{D}$，反证即得 $R \cap D = \varnothing$，从而程序对任意多轮调用安全。

## 4. 有效场景与精度边界

### 可以自动证明安全的典型模式

1. **循环前逐项初始化，循环内动态读写**（[examples/even_sum.c](../examples/even_sum.c)）：
   循环前执行 `cnt[0] = 1; cnt[1] = 0;`（两次单点强更新，使 `cnt[0]` 与 `cnt[1]` 的 `U` 均为 `False`）。循环中 `p = (p + a[i]) % 2` 经取余分析落在 `[0, 1]`，仅命中这两个分区；循环内的 `++cnt[p]` 做弱更新，不会把 `False` 变回 `True`。因此全过程 $\widehat{R} = \varnothing$，无论数组长度 $n$ 多大（例如 $n \le 100000$）都能直接证为 `SAFE`。
2. **循环内未初始化直接读，返回前逐项清零**（[examples/pairs.c](../examples/pairs.c)）：
   循环中 `cnt[x]`（$x \in [0, 1]$）导致 $\widehat{R} = \{\texttt{cnt[0]}, \texttt{cnt[1]}\}$；但返回前执行 `cnt[0] = 0; cnt[1] = 0;` 两次单点强更新把两个分区的 `J` 均重置为 `[0, 0]`，于是 $\widehat{D} = \{\texttt{ans}\}$，与 $\widehat{R}$ 不相交，同样证为 `SAFE`。

### 已知精度边界

固定分区是非关系型抽象，遇到以下四类写法时会保守产生重叠（返回 `UNKNOWN`，绝不误判 `SAFE`）：

1. **动态下标循环清零**：把 `pairs.c` 末尾的 `cnt[0] = 0; cnt[1] = 0;` 改为 `for (int j = 0; j < 2; ++j) cnt[j] = 0;` 时，循环体内 `j` 的区间是 `[0, 1]`，写操作退化为弱更新，清不掉循环前留下的正区间，故 $\widehat{D}$ 仍包含 `cnt[0]`、`cnt[1]`。
2. **同一下标先写后读**：对于 `a[i] = 1; return a[i];`（$i \in [0, 1]$），即便 `a[0]` 与 `a[1]` 都是单点分区，写入时因为 `i` 非单点只能弱更新，无法记住“随后读取的正是刚刚写过的同一元素”。
3. **共享粗段内访问不同下标**：当两个不同下标落入同一个多元素分区（例如超出前缀 16 的尾段 `a[16..inf]`），对其中一个元素留下的非零值会污染对另一个元素的读取判断。
4. **不对数组元素做分支反向过滤**：[abstract/transfer.py](../src/multitest/abstract/transfer.py) 跳过来自 `getelementptr` 的 `load` 的反向收缩，因此诸如 `if (a[0] == 0) { ... }` 这类依赖数组元素取值的条件无法反向收紧 `a[0]` 的区间。

## 5. JSON 报告字段与独立核验

包含持久数组时，JSON 报告的 `abstract` 对象会额外输出 `regions` 字典，显式列出全部数组分区及其端点（无界端序列化为 `null`）：

```json
"regions": {
  "cnt[-inf..-1]": {"object": "cnt", "lo": null, "hi": -1},
  "cnt[0]": {"object": "cnt", "lo": 0, "hi": 0},
  "cnt[1]": {"object": "cnt", "lo": 1, "hi": 1},
  "cnt[2..8]": {"object": "cnt", "lo": 2, "hi": 8},
  "cnt[9..inf]": {"object": "cnt", "lo": 9, "hi": null}
}
```

同时，`abstract.reads` 和 `abstract.writes` 中的数组访问记录会额外附带 `region`（命中的分区标签）和 `index_interval`（本次访问的下标抽象区间）。在签发最终结论前，`certificate.consistent()` 会直接解析 `regions` 字典重建 `Layout` 并复验 `Layout.valid(program)`、标签唯一性以及 `R`、`D`、`overlap`、`status` 之间的一致性。
