# 符号执行、具体重放与输入简化

当抽象解释无法证明安全（或用户指定 `--config` 仅运行符号执行）时，工具调用符号执行引擎（[src/multitest/symbolic/](../src/multitest/symbolic/)）搜索两轮具体反例，并交给完全独立的具体解释器（[concrete.py](../src/multitest/concrete.py)）重放确认，最后由 [simplify.py](../src/multitest/simplify.py) 简化反例输入。

## 1. Z3 符号编码

[symbolic/model.py](../src/multitest/symbolic/model.py) 为每次搜索创建独立的 `z3.Context()`，在无溢出数学整数与全函数数组理论中编码全部状态：

- **两套输入命名空间**：为 `solve` 的每个形参分别创建第一轮符号 `u1_<name>` 与第二轮符号 `u2_<name>`。标量形参用 `z3.Int`，在入口即加入范围约束 `lo <= var <= hi`；输入数组用 `z3.Array(sym, Int, Int)`。
- **持久内存与已写掩码**：冷启动初始时，持久标量初值为 `0`，持久数组初值为常量数组 `K(Int, 0)`；每个持久数组的已写掩码用 `Array(Int, Bool)` 表示，初值为 `K(Int, False)`，写入 `a[idx]` 时更新为 `Store(written, idx, True)`；持久标量只在被写入后记录在 `state.written` 字典中。
- **运算与除法编码**：`add`、`sub`、`mul`、`icmp` 直接映射到 Z3 算术与比较；`zext` 编码为 `If(b, 1, 0)`；`sdiv` 和 `srem`（除数为正整数常量 `c`）显式编码为向零截断：
  ```python
  q = z3.If(x < 0, -((-x) / c), x / c)
  expr = q if op == "sdiv" else x - c * q
  ```
  从而避开 SMT-LIB 默认欧几里得除法在负数被除数上的差异。

## 2. 路径探索、急切分支裁剪与按需数组边界

[symbolic/executor.py](../src/multitest/symbolic/executor.py) 采用广度优先（`deque`）探索，按基本块直链推进，遇到 `br`、`call`、`ret` 或触发候选配对时让出控制权。

### 急切分支裁剪

遇到非常量条件分支 `br i1 %cond, label %yes, label %no` 时，执行器**立即**用 Z3 分别检查两条分支的路径条件是否可满足（[symbolic/match.py](../src/multitest/symbolic/match.py) 的 `Matcher.check()`）：

- 每次求解在独立的 `solver.push()` / `solver.pop()` 作用域内完成，单次查询超时设为 `min(solver_timeout_ms, remaining_ms())`，不向兄弟分支泄漏约束；
- 若返回 `unsat`，直接剪掉该分支；
- 若返回 `sat`，分叉状态并继续探索；
- 若返回 `unknown`（例如单次求解超时），记录 `solver_unknown` 截断计数并**保守保留原路径条件继续探索**，不丢弃分支约束。

### 输入数组的惰性边界约束与模型投影

输入数组参数不添加带全称量词的约束 `ForAll(i, lo <= a[i] <= hi)`（量化公式会显著拖慢 Z3 并增加 `unknown` 概率）。相反，执行器在每次 `load` 读取输入数组 `a[idx]` 时，才把该处元素范围 `a[idx] >= lo`、`a[idx] <= hi` 追加到当前路径条件，并把 `(name, idx)` 记入 `state.accesses`。

当 Z3 返回满足某条反例查询的模型 `model` 时，`Symbols.extract()` 把无穷数组投影为可重放的有限输入：

1. 将每个输入数组初始化为 `{"default": lo, "values": {}}`（所有未访问下标统一补为范围下界 `lo`）；
2. 仅对 `accesses` 中实际访问到的每个下标表达式 `idx` 求具体整数值 `i` 和元素值 `model.eval(a[idx])`，校验其落在 `[lo, hi]` 内且同一索引的多次读取值一致；
3. 删除值恰好等于 `default` 的条目，只保留稀疏异常项。

## 3. 两种搜索策略：`paired` 与 `direct`

### 默认策略：冷启动事件配对（`paired`）

依据 [semantics.md](semantics.md) 的单轮冷启动判据，任意多测清空错误都等价于：某条冷启动正常返回路径使某对象 $x$ 留下非零值，而某条冷启动路径对同一对象 $x$ 在首次写入前触发读取。因此 `paired` 策略只从全零内存执行**一次**冷启动符号探索：

1. **收集 `Read` 事件**：执行持久对象读取时，若 `unwritten = simplify(Not(written))` 不恒为假，把当前路径条件与未写条件、以及数组符号下标（若有）一起通过 `sy.second()` 替换到 `u2_*` 命名空间，记入 `reads[name]`，并安排与 `exits[name]` 中已有事件的配对。
2. **收集 `Exit` 事件**：`solve` 正常返回时，遍历本轮写过的持久对象（标量若可简化为恒等于 `0` 则跳过），保存 `(pc, memory[name], accesses)` 到 `exits[name]`，并安排与 `reads[name]` 中已有事件的配对。
3. **惰性游标队列与 3:1 优先级调度**：配对不一次性展开所有二元组，而是只压入游标 `(name, event, others, pos, end)`，每次 `match_one()` 仅消费一条并按需推进 `pos + 1`。两类更可能命中真实缺陷的任务进入高优先级队列 `priority`：
   - `Read` 事件带有落在 `[-8, 8]` 的整数常量下标；
   - 对象名位于抽象解释传递过来的重叠集合 `preferred` 中。
   其余任务进入 `jobs` 队列。调度器按 `3:1` 比例轮询（每 4 次配对至少有 1 次取自普通队列），避免低优先级分支饿死。
4. **联合 SMT 查询**：取出一条 `(read, exit)` 后，构造并求解：
   $$
   \text{exit.pc}(u_1) \;\land\; \text{read.guard}(u_2) \;\land\; (\text{val} \neq 0),
   $$
   其中标量取 `val = exit.memory`，数组取 `val = exit.memory[read.index]`。若返回 `sat`，立即分别按 `exit.accesses` 和 `read.accesses` 提取出 $(u_1, u_2)$ 并终止搜索。

主循环每推进 1 个探索状态就执行 1 次 `match_one()`；即使探索状态达到 `max_states` 上限，仍会继续排空已经入队的待配对任务。

### 对照基线：直接两轮串联（`direct`）

`direct` 策略先符号执行第一轮 `solve`；每条正常返回路径在返回点直接把出口的符号 `memory` 保留下来，追加第二轮参数范围约束后启动第二轮符号执行（状态数随两轮路径数相乘）。第二轮中每次持久对象读取若 `unwritten` 不恒为假，便直接检查 `state.pc ∧ unwritten ∧ (value != 0)`。

### 资源预算与截断

符号执行受以下上限控制，触及任何上限都会记录到 `symbolic.stats.cutoffs`（以及首次触发的源码位置 `cutoff_locations`），绝不因未搜到反例而签发 `SAFE`：

- 单路径截断：`loop_bound`（单次调用每个循环体进入次数）、`call_depth`（调用栈深度）、`steps_per_call`（单轮指令步数）；
- 全局预算：`max_states`、`max_pairs`、`solver_timeout_ms`、`timeout_s`、`integer_bits`（`MAX_BITS` 超限）与 `memory`（内存不足）。

## 4. 独立具体重放与保首错简化

### 独立具体重放（[concrete.py](../src/multitest/concrete.py)）

符号执行产出的任何输入对 $(u_1, u_2)$ 都必须先通过 `inputs.validate_pair()` 核对参数范围，再交给完全不依赖 Z3 的具体 LLVM IR 解释器连续跑两轮：

- 第一轮从全零 `Memory()` 运行，必须正常返回；写操作会记录该位置的最新写入值及 `last_write`（源码行号、列号、文本、函数名、调用栈和步数），写 `0` 时清除残留记录。
- 第二轮沿用第一轮留下的 `Memory`，但重新初始化空的 `written` 集合。一旦某次读取满足 `cell not in written and value != 0`，立即构造 `violation` 记录并停止（即使该路径后续会陷入死循环也能立刻捕获）。
- 当 `compare` 开启时（CLI 默认开启），再额外重跑两组诊断轨迹：将第二轮从首轮内存出发执行到底（`stop_on_bug=False`），以及将第二轮从全新 `Memory()` 冷启动执行，从而在输出中直观对比两种情况下的返回值差异。

如果模型输入在具体重放中未能复现违规读，或者与已验证的 `SAFE` 结论矛盾，[checker.py](../src/multitest/checker.py) 会直接中止并报 `INTERNAL_ERROR`。

### 保首错输入简化（[simplify.py](../src/multitest/simplify.py)）

在 `simplify = true`（默认）且确认 `BUG` 后，工具在不调用 Z3 的前提下用具体重放尝试简化反例，同时严格保持**首次违规读五元组 `(object, index, function, line, column)` 不变**：

1. **一次性抹平所有数组异常项**：把两轮输入中所有数组的 `values` 清空，只保留 `default`（例如 KMP 中把不同字符同时改为统一字符 `1` 才能保持匹配）；
2. **逐项删减剩余数组异常项**：依次尝试删除某轮某数组的一个 `values` 条目；
3. **标量向零收缩**：把每个标量参数替换为合法范围内最接近 `0` 的值 `min(hi, max(lo, 0))`。

整个简化过程最多尝试 64 次，总重放步数预算上限为 100,000 步。如果简化后输入发生变化，会再完整重放一次以生成最终报告的 `rounds`、`violation` 和 `comparison`，并把原始未简化输入保留在 JSON 报告的 `original_inputs` 中。
