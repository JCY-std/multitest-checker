# 抽象解释引擎设计

抽象解释引擎（[src/multitest/abstract/](../src/multitest/abstract/)）负责对单轮冷启动执行做可靠上近似，计算写前读集合 $\widehat{R}$ 与正常返回非零集合 $\widehat{D}$。求解结果经逐边验算确认满足覆盖条件 $F(X) \sqsubseteq X$ 且 $\widehat{R} \cap \widehat{D} = \varnothing$ 后，即可证明程序对任意多轮调用安全。本文档说明标量抽象域、过程间方程求解、分支过滤、加宽与安全变窄机制；持久数组的固定分区规则见 [arrays.md](arrays.md)。

## 1. 抽象域

### 整数区间格 `Interval`

[abstract/domain.py](../src/multitest/abstract/domain.py) 用闭区间 $[l, h]$（$l, h \in \mathbb{Z} \cup \{-\infty, +\infty\}$）抽象整数集合。除两个无穷哨兵外，所有有限端点严格使用 Python 精确整数，并受 65,536 位二进制预算限制（`MAX_BITS = 65_536`，防止反复平方造成内存爆炸）。空区间 $\bot$ 用 `Interval(1, 0)` 表示，全集 $\top = [-\infty, +\infty]$。

算术与比较转移规则如下：

- **加减与取负**：按端点相加减；`+∞` 与 `-∞` 仅同号相加（下界配下界、上界配上界）。
- **乘法**：显式规定 $0 \times (\pm\infty) = 0$，取四个端点乘积 $\{l_1 l_2, l_1 h_2, h_1 l_2, h_1 h_2\}$ 的最小与最大值作为结果区间。
- **除法 `sdiv`（正整数常量 $c > 0$）**：由于向零截断除法关于被除数单调不减，结果为 $[q(l, c), q(h, c)]$（无穷端点保持不变）。
- **取余 `srem`（正整数常量 $c > 0$）**：若被除数为单点区间 $[k, k]$，直接返回精确单点 $[r(k, c), r(k, c)]$；否则返回保守界 $[a, b]$，其中 $l \ge 0$ 时 $a = 0$（否则 $1 - c$），$h \le 0$ 时 $b = 0$（否则 $c - 1$）。
- **比较 `icmp`**：利用双向区间约束函数 `constrain(op, x, y)` 及其补谓词判断：若满足 `op` 的解集为空则返回 `[0, 0]`；若满足补谓词的解集为空则返回 `[1, 1]`；否则返回 `[0, 1]`。

### 持久位置抽象域 `Cell(U, J)`

仅用整数区间无法区分“尚未写入（冷启动初值为 `0`）”和“本轮已显式写 `0`”：两者的当前值区间都是 `[0, 0]`，但前者在读取时必须计入 $\widehat{R}$，后者不应计入。

因此，每个持久位置（持久标量或数组分区）抽象为二元组 `Cell(U, J)`：

- `U: bool`（`unwritten`）：为 `True` 表示可能存在一条可达路径尚未在本轮写入该位置；
- `J: Interval`（`written`）：表示本轮若已写入该位置，其值可能落在的整数区间（尚未写入过时为 $\bot$）。

`Cell` 的具体化含义为：在冷启动执行到当前位置时，若该持久位置本轮未写入（值必为 `0`），则必有 $U = \text{True}$；若本轮已写入且当前值为 $v$，则必有 $v \in J$。由此直接确定所有核心操作：

| 操作 | 定义 |
| --- | --- |
| 冷启动初态 | `Cell(True, ⊥)` |
| 偏序 $(U_1, J_1) \sqsubseteq (U_2, J_2)$ | $(U_1 \Rightarrow U_2) \land (J_1 \sqsubseteq J_2)$ |
| 合流 $(U_1, J_1) \sqcup (U_2, J_2)$ | `(U1 or U2, J1 ⊔ J2)` |
| 读取值区间 `cell.value` | 若 $U = \text{True}$ 则为 $J \sqcup [0, 0]$，否则为 $J$ |
| 标量写入区间 $V$（强更新） | `Cell(False, V)` |
| 数组弱更新写入区间 $V$ | `Cell(U, J ⊔ V)` |
| 反向约束 `restrict(limit)` | `Cell(U and (0 in limit), J ⊓ limit)` |

### 抽象状态 `State(memory, frame)`

- `None` 表示当前程序点不可达（$\bot$）。
- 可达状态包含两部分：`memory` 记录全部持久位置到 `Cell` 的完整映射；`frame` 稀疏记录当前栈帧中的局部 `alloca` 槽位与 SSA 寄存器到非 $\top$ 区间的映射（未出现的键默认为 $\top$）。
- 在上升合并（`join` / `widen`）时，`frame` 只保留两侧键的交集（任一侧为 $\top$ 则合并结果为 $\top$）；在下降变窄（`descending=True`）时，`frame` 取键的并集，且持久位置的 `U` 取新计算出的右端值 `y.unwritten`。

## 2. 过程间方程系统

[abstract/equations.py](../src/multitest/abstract/equations.py) 把整个模块展开成有限个过程间数据流方程，节点 `Point(function, context, block, offset)` 由以下四部分确定：

- **调用串上下文（$k$-CFA）**：`context` 保存最近 `context_depth`（允许 `0`、`1`、`2`，默认 `1`）条 `call` 指令。从入口 `(solve, ())` 出发做广度优先展开，只生成可达的 `(function, context)` 对。
- **按调用点分段**：基本块在每条 `call` 指令处被切分为多段直链指令 `segments[p] = (body, last)`。段体 `body` 仅包含顺序指令（不含 `phi` 和终结指令），由 [abstract/transfer.py](../src/multitest/abstract/transfer.py) 中的 `execute()` 逐条抽象解释。
- **返回摘要点**：`block = None` 表示 `(function, context)` 的正常返回摘要点，汇总该函数在该上下文下所有 `ret` / `ret void` 路径的 `memory` 和返回值区间。

方程系统包含六类有向边：

| 边类型 | 含义 |
| --- | --- |
| `seed` | 仅进入 `solve[()]/%entry+0`，提供冷启动初态（持久位置全为 `Cell(True, ⊥)`，标量形参取参数范围区间）。 |
| `jump` | 无条件跳转至目标块，并按来源块同步求值目标块开头的所有 `phi` 指令。 |
| `true` / `false` | 条件分支的真/假边，先做分支条件过滤，若仍可达再执行目标块 `phi` 更新。 |
| `call` | 将调用点处的 `memory` 和实参区间传给 `(callee, child)` 的入口点。 |
| `return` | 将 `ret` 处的 `memory` 与返回值区间汇入当前上下文的返回摘要点。 |
| `resume` | **双前驱边**：同时读取调用点前的局部 `frame`（来自调用前段尾）和被调函数摘要点的 `memory` 与返回值，合并恢复调用点后继段（若任一前驱不可达则贡献为 `None`）。 |

`phi` 指令在 `enter_block()` 中遵循 SSA 语义：先从前驱快照读取所有 `phi` 的输入值，再一次性写入所有 `phi` 目标寄存器。

## 3. 前向/后向分支过滤

当沿 `true` 或 `false` 边转移时，`transfer.branch()` 在私有状态副本上收紧变量区间，从而排除不可达分支：

1. 先把条件寄存器收缩为 `[1, 1]`（真边）或 `[0, 0]`（假边）。
2. 若 `filter_rounds > 0`（默认 `4`），仅在**当前直链段 `body` 内**从条件寄存器出发逆向收集数据依赖链 `_dependencies`（不跨越 `call`、`phi` 或基本块边界）。如果某个标量地址在 `load` 之后、条件判断之前被 `store` 改写过，或者读取的是 `getelementptr` 数组地址，则不再把该 `load` 反向回写到内存，保证可靠性。
3. 迭代执行至多 `filter_rounds` 轮（状态不变即提前结束）：
   - **后向阶段**：沿依赖链逆序收缩操作数区间——支持 `icmp`（单点真假值下用 `constrain`）、`add`、`sub`、`mul`（常量缩放或按负/零/正三段分解的 `inverse_product`）、`zext` 以及未覆写标量 `load`（全局标量通过 `Cell.restrict` 同步更新 `U` 与 `J`）。除法、取余与不确定比较保持保守不变。
   - **前向阶段**：沿依赖链正序重算每条指令的输出区间并与当前区间求交。
4. 一旦任一区间变空或某个全局 `Cell.value` 变空，立即判定该分支不可达并返回 `None`。

例如在 [examples/filter.c](../examples/filter.c) 中，外层 `n + 1 > 1` 经逆向加法过滤把 `n` 收紧到 `[1, 2]`，内层 `n < 1` 的真分支随之变空，从而证明内层对 `g` 的读取不可达。

## 4. 加宽点、延迟阈值加宽与安全变窄

为保证在任意循环和递归上有限步终止，同时尽量保留循环退出后的精确区间，[abstract/solver.py](../src/multitest/abstract/solver.py) 采用两阶段求解。

### 加宽点与阈值集合

- **加宽点（`system.widen`）**：包含所有循环头 `loop.header`、递归调用图强连通分量（Kosaraju SCC）中各函数的入口块与返回摘要点。为防遗漏仅由返回边构成的环，最后再对移除上述点后的剩余方程依赖图求一次 SCC，把残留环上的所有点一并加入加宽点集合。
- **阈值集合（`system.thresholds`）**：收集 `0`、输入参数的所有上下界以及 IR 中的全部整数字面量，对每个数 $x$ 取 $\{x - 1, x, x + 1\}$，再并入 $\{-\infty, +\infty\}$ 并排序去重。

### 上升阶段（延迟阈值加宽）

工作列表按依赖图的逆后序编号弹出节点。对每个节点 $p$，计算新值 `value = join(old, rhs(p))`：

- 若 `value == old`，跳过；
- 若 $p$ 是加宽点且该点此前状态更新次数 `growth[p] >= 2`（前两次更新延迟加宽以保留小步迭代精度），对区间执行**阈值加宽**：下界严格变小时跳到不超过新下界的最大阈值，上界严格变大时跳到不小于新上界的最小阈值；
- 写回新值并将 `users[p]` 入队。

由于每个加宽点只能沿有限阈值序列单调扩张，上升阶段必在有限步内收敛，得到满足覆盖条件的候选解 $X^+$。

### 下降阶段（带安全回退的工作列表变窄）

上升收敛后，先对 $X^+$ 调用 `verify()` 逐边检查覆盖条件，并收集所有严格松弛的节点 `slack`（即 `rhs(p) != X^+[p]`）。若开启 `narrowing=True` 且 `slack` 非空，则在 $X^+$ 的副本上从 `slack` 启动工作列表变窄：

- 每次重新计算 `value = rhs(p)`（汇总全部入边，不再与 `old` 做并）；
- 若检测到 `value` 未被 `old` 包含（`not value.below(old)`），说明单调性前提下出现异常，抛出 `Unverified`；
- 在加宽点执行阈值变窄 `narrow`：仅当原端点落于阈值集合中时，才允许收紧到 `value` 的对应端点，避免在无限降链上振荡。

下降结束后再次调用 `verify()` 逐边验算。若变窄阶段触发超时、内存不足或破坏覆盖条件，求解器记录 `narrow_fallback = True` 并直接安全回退到已验算的上升解 $X^+$。例如 [examples/narrow.c](../examples/narrow.c) 中 `while (i < n + n)` 在 `n = 5` 时上界 `10` 不在阈值集合内，上升加宽到 `+∞`，随后变窄将其收紧回 `[0, 10]`，从而在循环退出处推出 `i == 10`、`g = 0` 并证明 `SAFE`。

## 5. 结果验算与组件消融

求解完成后，[abstract/certificate.py](../src/multitest/abstract/certificate.py) 会重新验算一遍最终解，确认迭代和变窄过程没有出错，才输出 `SAFE`：

1. **`verify()`**：核对 `Layout.valid(program)`、冷启动 `seed` 完整性、每个可达状态的持久键完备性，以及每一条方程边是否满足 $F_e(X) \sqsubseteq X[\text{target}]$；随后 `collect()` 按验证后的解重新解释每段指令，确认无可达 `unreachable` 指令，按 `load` 时 `cell.unwritten` 收集 $\widehat{R}$，按 `solve` 的 `ret` 处 `not cell.written.below(ZERO)` 收集 $\widehat{D}$。
2. **`consistent()`**：调度器 [checker.py](../src/multitest/checker.py) 在输出前再次仅依据公开报告中的 `regions`、`R`、`D`、`overlap` 与 `status` 独立重建分区并核对覆盖完备性与无交条件；若发现冲突立即报 `INTERNAL_ERROR`。

三项精度增强机制在内置样例上的消融效果如下（来自 [docs/bench/medians.csv](bench/medians.csv)）：

| 样例 | 默认配置 | 关闭对应机制 | 对比结论 |
| --- | --- | --- | --- |
| [filter.c](../examples/filter.c) | `filter_rounds = 4` → `SAFE` | `filter_rounds = 0` → `UNKNOWN` | 缺少分支过滤无法排除不可达分支上的读 |
| [context.c](../examples/context.c) | `context_depth = 1` → `SAFE` | `context_depth = 0` → `UNKNOWN` | 上下文合并会把 `echo(1)` 与 `echo(0)` 混成 `[0, 1]` |
| [narrow.c](../examples/narrow.c) | `narrowing = true` → `SAFE` | `narrowing = false` → `UNKNOWN` | 缺少变窄无法从 `[0, +∞]` 恢复退出条件 `i == 10` |
