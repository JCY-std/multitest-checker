# 技术文档

[使用方法](../README.md) · [项目报告](../report.md) · [源代码](../src/multitest/) · [测试](../tests/)

| 主题 | 主要内容 |
|---|---|
| [语义与输入规范](semantics.md) | [什么算错误](semantics.md#proof)、[无限执行如何计入读集](semantics.md#events)、[为什么两轮足够](semantics.md#reduction)、[C 子集](semantics.md#language)和[参数范围](semantics.md#ranges) |
| [Clang 与 LLVM IR](ir.md) | [工具链和数值语义](ir.md#ir)、[控制流构造与校验](ir.md#cfg)、[SSA 死值和回边](ir.md#ssa) |
| [抽象解释](abstract.md) | [区间与写标记](abstract.md#abstract)、[正反向条件过滤](abstract.md#filter)、[调用上下文](abstract.md#calls)、[加宽与变窄工单](abstract.md#worklist)、[安全证明复核](abstract.md#certificate) |
| [符号执行](symbolic.md) | [直接串接](symbolic.md#direct)、[冷启动事件配对](symbolic.md#paired)、[搜索预算](symbolic.md#budgets)和[反例重放](symbolic.md#replay) |
| [验证方法与工程参考](validation.md) | [固定样例](validation.md#evidence)、[差分测试](validation.md#delivery)、[工程结构](validation.md#modules)及[讲义对应关系](validation.md#course) |

## 从一份诊断查到实现

- **BUG**　从[固定样例的写入与读取位置](validation.md#evidence)开始，核对 `violation`，再查看[连续重放](symbolic.md#replay)如何确定首次违规读。
- **SAFE**　从[最大子段和样例](../examples/kadane.c)的 `abstract.invariants` 和 `abstract.checks` 开始，按[证明复核规则](abstract.md#certificate)检查读前和出口状态。
- **UNKNOWN**　若两个上近似集合有交集，查看[分支过滤](abstract.md#filter)和[过程间合流](abstract.md#calls)。若搜索截断，查看[预算与统计字段](symbolic.md#budgets)。

## 测量数据

[报告中的策略对照](../report.md#evaluation)使用开发期间保存的 [原始记录](bench/samples.json) 和 [中位数表](bench/medians.csv)。每行由 `case`、`mode`、`engine` 和 `bound` 标识一组配置。原始记录的 `environment` 给出运行环境与默认参数，`samples` 按配置分组，每组三次。可分别对各数值列取中位数，保留三位小数核对 CSV。

| 字段 | 记录的量 |
|---|---|
| `states`、`pairs` | 出队的路径状态数和已检查的候选数 |
| `smt`、`unknown`、`cuts` | SMT 查询次数、求解器未能确定的次数、各类搜索截断次数之和 |
| `ascend`、`narrow` | 抽象求解上升阶段和变窄阶段各自的出队次数 |
| `ms`、`peak_mib` | 分析器调用耗时（毫秒）与进程工作集峰值（MiB）。峰值包含解释器、前端与动态库 |

`status` 是分析结论。求解器的 `unknown` 计数与工具返回 `UNKNOWN` 的含义不同。例如只运行抽象解释时，两个上近似集合相交就会得到 `UNKNOWN`，全程无需调用 SMT 求解器。
