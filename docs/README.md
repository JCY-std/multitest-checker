# 技术文档导览

[使用说明（README）](../README.md) · [项目报告（report.md）](../report.md) · [源代码目录](../src/multitest/) · [测试目录](../tests/)

本目录收录六篇分册技术文档，系统介绍多测清空错误的形式语义、共享 LLVM IR 前端、抽象解释与数组固定分区、有界符号执行以及实验验证体系：

| 分册文档 | 核心内容 |
|---|---|
| [1. 语义与输入规范](semantics.md) | [违规读的形式定义](semantics.md#proof)、[无限执行如何计入读集合](semantics.md#events)、[两轮归约定理证明](semantics.md#reduction)、[支持的 C11 子集](semantics.md#language) 与 [参数范围规范](semantics.md#ranges) |
| [2. Clang 与共享 LLVM IR](ir.md) | [工具链选型与数学语义边界](ir.md#ir)、[声明绑定与指令生成](ir.md#lowering)、[控制流构造与模块校验](ir.md#cfg)、[SSA 槽位生命周期与并行 `phi`](ir.md#ssa) |
| [3. 抽象解释与安全证明](abstract.md) | [区分“未写”与“写零”的抽象域](abstract.md#abstract)、[正反向条件压缩](abstract.md#filter)、[上下文敏感过程间方程](abstract.md#calls)、[工作列表加宽与变窄](abstract.md#worklist)、[后不动点证明复核](abstract.md#certificate) |
| [4. 持久数组的固定分区](arrays.md) | [切点生成与分区抽象状态](arrays.md#layout)、[数组读写与强弱更新](arrays.md#transfer)、[证明复核与报告字段](arrays.md#evidence)、[源码模块索引](arrays.md#implementation) 与 [计数桶实例及精度边界](arrays.md#examples) |
| [5. 符号执行与反例重放](symbolic.md) | [Z3 路径编码](symbolic.md#symbolic)、[直接串接两轮基准](symbolic.md#direct)、[冷启动事件配对算法](symbolic.md#paired)、[搜索资源预算](symbolic.md#budgets) 与 [具体重放及反例简化](symbolic.md#replay) |
| [6. 验证方法与工程参考](validation.md) | [固定样例与单行修复对照](validation.md#evidence)、[跨引擎差分与穷举测试](validation.md#delivery)、[源码模块导览](validation.md#modules) 及 [《软件分析技术》课程讲义索引](validation.md#course) |

## 如何从一条检查结论追查到代码实现

- **当工具输出 `BUG` 时**：可以先对照[固定样例的末次写与首次违规读坐标](validation.md#evidence)查看 JSON 报告中的 `violation` 字段，再阅读[具体重放与简化流程](symbolic.md#replay)，了解工具如何在连续两轮执行中锁定第一处违规读并回溯上一轮的最后一次非零写入。
- **当工具输出 `SAFE` 时**：可以运行 `--json` 保存报告，对照[最大子段和样例的不变式解读](validation.md#evidence)查看 `abstract.invariants` 与 `abstract.checks`，并按[证明复核规则](abstract.md#certificate)核验各条控制流与调用边的后不动点包含关系；含持久数组时，还可在 `abstract.regions` 中查看[各下标分区的精确边界](arrays.md#evidence)。
- **当工具输出 `UNKNOWN` 时**：如果是抽象解释的上近似集合出现重叠（`abstract.overlap` 非空），可参考[数组分区与弱更新精度边界](arrays.md#examples)、[分支条件压缩](abstract.md#filter)与[过程间上下文合流](abstract.md#calls)了解精度损失来源；如果是符号执行未跑完，可对照[搜索预算与截断统计](symbolic.md#budgets)查看 `symbolic.stats.cutoffs`。

## 基准测量数据说明

[项目报告第 4.3 节](../report.md#evaluation)中的性能与消融数据来自开发阶段保存的 [78 次原始采样记录](bench/samples.json) 和 [中位数汇总表](bench/medians.csv)。每组实验配置由 `case`（样例名）、`mode`（策略或消融项）、`engine`（运行引擎）与 `bound`（循环上限）共同标识：`samples.json` 中的 `environment` 记录了软硬件环境与默认参数，`samples` 按 26 组配置分组，每组在独立进程中重复运行 3 次；对每组 3 次采样的数值列分别取中位数（保留三位小数）即得到 `medians.csv`。

| 字段名 | 含义 |
|---|---|
| `states`、`pairs` | 符号执行从队列中出队的路径状态数、实际检查的候选反例数 |
| `smt`、`unknown`、`cuts` | Z3 求解查询总次数、求解器返回 `unknown` 的次数、各类搜索预算截断次数之和 |
| `ascend`、`narrow` | 抽象解释在上升（加宽）阶段与下降（变窄）阶段各自从工作列表出队的节点次数 |
| `ms`、`peak_mib` | 分析器单次调用耗时（毫秒）与进程工作集内存峰值（MiB，含 Python 解释器、Clang/LLVM 与 Z3 动态库） |

表中 `status` 列表示工具最终给出的分析结论。请注意区分求解器统计列中的 `unknown` 与工具结论 `UNKNOWN`：例如仅运行抽象解释（`engine="abstract"`）时，只要两个上近似集合 $\widehat{R}$ 与 $\widehat{D}$ 存在交集，工具就会报告 `UNKNOWN`，整个过程并不会调用 SMT 求解器（此时 `unknown` 计数为 `0`）。
