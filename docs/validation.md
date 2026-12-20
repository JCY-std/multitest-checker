# 验证方法、实验数据与工程参考

本文档分为两部分：前半部分说明测试验证体系与基准测试数据，后半部分汇总 CLI 退出码、输入格式、配置项与 JSON 报告结构，作为日常使用和排错的完整参考。

## 1. 测试与验证体系

测试套件位于 [tests/](../tests/)，安装测试依赖后运行 `pytest` 即可执行全部用例：

| 测试文件 | 覆盖内容 |
| --- | --- |
| [test_frontend.py](../tests/test_frontend.py) | C11 子集白名单、词法拒绝规则、IR 结构断言、左值单次求值、短路控制流与不可达封口 |
| [test_abstract_domain.py](../tests/test_abstract_domain.py) | 区间算术、`sdiv`/`srem`、`0 * ±∞`、`Cell` 偏序与反向乘积收缩 |
| [test_abstract.py](../tests/test_abstract.py) | 分支过滤、$k$-CFA、延迟阈值加宽、安全变窄回退与结果验算 |
| [test_abstract_arrays.py](../tests/test_abstract_arrays.py) | 数组分区构建、`Layout.valid` 覆盖检查、强/弱更新、`even_sum.c`/`pairs.c` 及精度边界 |
| [test_symbolic.py](../tests/test_symbolic.py) | Z3 编码、急切裁剪、`paired` vs `direct`、模型投影、具体重放与保首错简化 |
| [test_differential.py](../tests/test_differential.py) | 全空间跨引擎差分测试、修复变体穷举回归与原生 C 返回值核对 |
| [test_cli.py](../tests/test_cli.py)、[test_cli_options.py](../tests/test_cli_options.py) | CLI 参数解析、退出码、重放指纹校验、路径防覆盖、配置校验与 JSON 输出 |

### 跨引擎差分与全空间穷举

为防止定理到代码的实现偏差，[tests/test_differential.py](../tests/test_differential.py) 在小规模完整输入空间上对具体枚举、抽象解释和符号执行做了四类交叉核验：

1. **36 个标量程序全空间差分**：由 3 种初始化 × 4 种主体 × 3 种收尾组合出 36 个必终止标量程序，在 $n \in \{-1, 0, 1, 2\}$ 上穷举全部 $36 \times 4^2 = 576$ 对有序两轮输入。逐一验证：(a) 具体冷启动精确集合满足 $R \subseteq \widehat{R}$、$D \subseteq \widehat{D}$ 且抽象解通过逐边验算；(b) 两轮具体枚举是否存在违规读与 $R \cap D \ne \varnothing$ 完全等价，且有错程序绝不误报 `SAFE`；(c) `paired` 与 `direct` 在无截断探索下的检出结果与具体枚举一致。
2. **72 个数组程序全空间差分**：将 36 种数组初始化、读写与清零组合分别实例化在偏移 `0`（命中前缀单点分区）和偏移 `20`（命中共享尾段分区），构成 72 个数组程序。在 $i \in \{0, 1, 2\}$ 上穷举全部 216 次单轮冷启动与 648 对两轮输入，仅凭报告公开的 `regions` 端点映射具体访问位置，验证 $\pi(R) \subseteq \widehat{R}$ 与 $\pi(D) \subseteq \widehat{D}$ 处处成立：全部 30 个有缺陷程序零漏报，42 个安全程序中 4 个被直接证为 `SAFE`、38 个保守返回 `UNKNOWN`。
3. **修复后算法样例穷举与 `pairs.c` 清零对比**：对修复后的 `kmp`（1,296 对）、`dijkstra`（324 对）和 `dsu`（16 对）共 1,636 对两轮输入做穷举重放，确认全部正常返回且零违规读；同时在 `pairs.c` 上对比逐项清零（0 错，`SAFE`）、漏清 `cnt[1]`（9 错，重叠含 `cnt[1]`）与循环清零（0 错，受弱更新限制保守 `UNKNOWN`）。
4. **防范共享前端盲区**：三个解释器共用同一份 IR，因此专门在 [test_frontend.py](../tests/test_frontend.py) 中对 IR 指令序列做结构断言，并在 `test_original_and_mutant_match_native_reference` 中将 `kmp`、`dijkstra`、`dsu`、`kadane` 及其修复变体的（首轮返回、次轮连续返回、次轮冷启动返回）三元组与原生 C 编译运行结果逐一核对。

## 2. 基准测试数据

全部基准原始样本保存在 [docs/bench/samples.json](bench/samples.json)，中位数汇总见 [docs/bench/medians.csv](bench/medians.csv)。测试环境为 Windows 11、CPython 3.12.7、`libclang 18.1.1`、`llvmlite 0.43.0`、`z3-solver 5.4.1.0`，每组配置重复运行 3 次取中位数（共 26 组配置、78 个样本）。

### 符号执行：`paired` vs. `direct`（`engine = "symbolic"`）

| 样例 | 策略 | `loop_bound` | 状态数 | 配对数 | SMT 调用 | 截断数 | 中位耗时 (ms) | 峰值内存 (MiB) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `kmp` | `paired` | 2 | 90 | 4 | 67 | 3 | 63.5 | 74.2 |
| `kmp` | `direct` | 2 | 926 | 4 | 657 | 36 | 669.3 | 74.8 |
| `kmp` | `paired` | 4 | 150 | 4 | 103 | 1 | 88.6 | 74.2 |
| `kmp` | `direct` | 4 | 2,505 | 5 | 1,715 | 24 | 1,291.1 | 76.3 |
| `kmp` | `paired` | 8 | 185 | 4 | 125 | 0 | 75.7 | 74.2 |
| `kmp` | `direct` | 8 | 3,161 | 5 | 2,113 | 0 | 1,496.9 | 77.0 |
| `dijkstra` | `paired` | 2 | 112 | 11 | 67 | 1 | 38.7 | 74.0 |
| `dijkstra` | `direct` | 2 | 316 | 9 | 175 | 4 | 100.7 | 73.9 |
| `dijkstra` | `paired` | 4 | 389 | 49 | 213 | 1 | 171.0 | 74.2 |
| `dijkstra` | `direct` | 4 | 1,191 | 30 | 651 | 5 | 374.8 | 74.5 |
| `dijkstra` | `paired` | 8 | 629 | 103 | 327 | 0 | 186.4 | 74.4 |
| `dijkstra` | `direct` | 8 | 2,318 | 56 | 1,231 | 0 | 765.0 | 75.1 |
| `dsu` | `paired` | 2 | 39 | 3 | 9 | 1 | 12.8 | 73.9 |
| `dsu` | `direct` | 2 | 94 | 3 | 25 | 3 | 21.1 | 73.9 |
| `dsu` | `paired` | 4 | 98 | 19 | 17 | 1 | 20.9 | 73.8 |
| `dsu` | `direct` | 4 | 405 | 19 | 101 | 5 | 75.4 | 73.8 |
| `dsu` | `paired` | 8 | 173 | 50 | 33 | 0 | 33.5 | 73.9 |
| `dsu` | `direct` | 8 | 763 | 29 | 213 | 0 | 150.8 | 74.0 |

### 抽象解释消融与默认调度样例

| 样例 | 配置模式 | 引擎 | 结果 | 上升步数 | 变窄步数 | 中位耗时 (ms) | 峰值内存 (MiB) |
| --- | --- | --- | --- | ---: | ---: | ---: | ---: |
| `narrow` | 默认 | `abstract` | `SAFE` | 24 | 4 | 3.0 | 54.0 |
| `narrow` | `narrowing=false` | `abstract` | `UNKNOWN` | 24 | 0 | 1.6 | 54.0 |
| `context` | 默认 | `abstract` | `SAFE` | 8 | 0 | 0.5 | 53.9 |
| `context` | `context_depth=0` | `abstract` | `UNKNOWN` | 13 | 0 | 0.6 | 53.9 |
| `filter` | 默认 | `abstract` | `SAFE` | 6 | 0 | 0.8 | 54.2 |
| `filter` | `filter_rounds=0` | `abstract` | `UNKNOWN` | 6 | 0 | 0.6 | 54.0 |
| `kadane` | 默认 | `auto` | `SAFE` | 49 | 0 | 5.4 | 54.4 |
| `diverge` | 默认（`loop_bound=8`） | `auto` | `BUG` | 9 | 0 | 15.9 | 73.4 |

## 3. 工程参考

### 进程退出码

| 退出码 | 状态 | 说明 |
| --- | --- | --- |
| `0` | `SAFE` | 经静态分析与结果验算，确认任意多轮安全（无参调用 `multitest` 打印帮助也返回 `0`） |
| `1` | `BUG` | 两轮具体重放确认触发违规读 |
| `2` | `UNKNOWN` | 既未证安全也未找到反例，或重放给定输入未触发违规读 |
| `3` | `INVALID_INPUT` | 命令行参数、源码语法、范围文件、配置文件或见证格式有误 |
| `4` | `INTERNAL_ERROR` | 内部一致性自检失败或未预期异常 |

### 输入范围、见证与重放规则

- **参数范围 JSON**：键集合必须与 `solve` 的形参名完全一致（不允许重复键、缺键或多余键），每个值为闭区间 `[下界, 上界]`（`下界 <= 上界` 的精确整数）。无参 `solve(void)` 可省略范围文件；若显式传入则应为 `{}`。
- **手写两轮输入 JSON**：顶层包含 `"inputs": [第1轮对象, 第2轮对象]`。标量参数直接写整数；数组参数写 `{"default": 整数, "values": {"十进制下标": 整数, ...}}`，所有显式给出的值都必须落在对应参数范围内（即使未被执行到）。
- **报告重放与指纹保护**：通过 `--json bug.json` 保存的报告会记录 `files`（相对报告目录的源码与范围路径）和 `fingerprint`（`source_sha256` 与规范化 `ranges_sha256`）。执行 `multitest --replay bug.json` 时，工具会重新计算当前源码和范围文件的指纹，不一致时拒绝重放并报 `INVALID_INPUT`。此外，命令行禁止任何输入文件与 `--json` / `--dump-ir` 输出指向同一路径，防止意外覆写输入。

### 分析配置项（`--config`）

配置文件为 JSON 对象（不允许未知键或重复键），所有字段均可选，未指定项沿用默认值（定义见 [settings.py](../src/multitest/settings.py) 与 [spec.py](../src/multitest/spec.py)）：

| 配置键 | 默认值 | 允许取值 | 说明 |
| --- | --- | --- | --- |
| `engine` | `"auto"` | `"auto"` / `"abstract"` / `"symbolic"` / `"both"` | `auto` 先跑静态分析，未证 `SAFE` 再跑符号执行；`both` 两侧都跑并交叉检验 |
| `strategy` | `"paired"` | `"paired"` / `"direct"` | 符号执行策略：冷启动事件配对或直接两轮串联 |
| `simplify` | `true` | `true` / `false` | 发现 `BUG` 后是否执行保首错输入简化 |
| `compare` | `true` | `true` / `false` | 发现 `BUG` 后是否补充“连续到底 vs 冷启动”的返回值对比 |
| `context_depth` | `1` | `0` / `1` / `2` | 抽象解释 $k$-CFA 调用串深度 |
| `filter_rounds` | `4` | 非负整数 | 抽象解释分支前向/后向过滤最大轮数（`0` 表示关闭） |
| `narrowing` | `true` | `true` / `false` | 是否启用工作列表变窄 |
| `abstract_timeout_s` | `30.0` | 非负有限数值 | 抽象解释阶段总限时（秒） |
| `loop_bound` | `8` | 非负整数 | 单次调用中每个循环体的最大进入次数 |
| `call_depth` | `16` | 正整数（$\ge 1$） | 符号执行与具体重放的最大调用栈深度（含根帧） |
| `steps_per_call` | `20000` | 非负整数 | 单轮调用最大执行指令步数 |
| `max_states` | `50000` | 非负整数 | 符号执行最多弹出的探索状态数 |
| `max_pairs` | `50000` | 非负整数 | 符号执行最多检查的事件配对数 |
| `solver_timeout_ms` | `500` | 非负整数 | 单次 Z3 查询超时（毫秒） |
| `timeout_s` | `60.0` | 非负有限数值 | 符号执行总限时（秒） |
| `seed` | `0` | `0 .. 2^32 - 1` | 传入 Z3 的随机种子 |

在 `--replay` 模式下，见证中保存的 `options` 只会继承 `loop_bound`、`call_depth`、`steps_per_call` 三个重放预算字段（且可被显式 `--config` 覆盖），不会覆盖引擎选择等其他选项。

### JSON 报告主要字段

使用 `--json FILE`（或 `--json -`）输出的顶层字段如下：

| 字段 | 说明 |
| --- | --- |
| `status`、`reason`、`engine`、`elapsed_s` | 最终判定、中文原因、调度模式与总耗时 |
| `source`、`files`、`fingerprint`、`ranges`、`options`、`versions` | 源码路径、关联文件、SHA-256 指纹、参数范围、生效配置及依赖库版本 |
| `abstract` | 静态分析证据：含 `verified`、`R`、`D`、`overlap`、`regions`（有持久数组时）、`invariants`（保存 JSON 时自动包含 SSA `values`）、`checks`、`reads`、`writes`、`returns`、`stats` |
| `symbolic` | 符号执行统计：含 `reason` 与 `stats`（探索状态、配对数、SMT 次数、截断计数与位置等） |
| `inputs`、`original_inputs` | 触发错误的两轮具体输入；若经过简化，`original_inputs` 保留简化前输入 |
| `rounds`、`violation`、`comparison`、`simplification` | 两轮具体重放摘要、首次违规读详情（含首轮末次写与次轮违规读位置及调用栈）、返回值对比及简化统计 |
