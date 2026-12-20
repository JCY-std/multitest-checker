# 技术文档总览

本目录存放 `multitest-checker` 的分册技术文档，记录形式语义、IR 约定、静态分析算法、符号执行策略以及测试与工程参数。如果你只需要快速安装使用，请先看 [README.md](../README.md)；想了解项目的整体思路与实验结论，请看 [项目报告](../report.md)。

## 文档列表

| 文档 | 内容 | 对应源码 |
| --- | --- | --- |
| [semantics.md](semantics.md) | C11 语言子集、数学整数与全函数数组语义、两轮归约与单轮冷启动判据的完整证明 | [frontend/validate.py](../src/multitest/frontend/validate.py)、[concrete.py](../src/multitest/concrete.py) |
| [ir.md](ir.md) | Clang AST 到未优化 LLVM IR 的翻译规则、17 条指令契约与源码位置映射 | [frontend/lower.py](../src/multitest/frontend/lower.py)、[frontend/verify.py](../src/multitest/frontend/verify.py) |
| [abstract.md](abstract.md) | `Cell(U, J)` 区间抽象域、过程间方程、分支过滤、延迟阈值加宽、安全变窄与结果验算 | [abstract/domain.py](../src/multitest/abstract/domain.py)、[transfer.py](../src/multitest/abstract/transfer.py)、[equations.py](../src/multitest/abstract/equations.py)、[solver.py](../src/multitest/abstract/solver.py)、[certificate.py](../src/multitest/abstract/certificate.py) |
| [arrays.md](arrays.md) | 持久数组的固定分区构建、覆盖校验、强更新与弱更新规则、精度边界与报告格式 | [abstract/arrays.py](../src/multitest/abstract/arrays.py)、[abstract/transfer.py](../src/multitest/abstract/transfer.py)、[abstract/certificate.py](../src/multitest/abstract/certificate.py) |
| [symbolic.md](symbolic.md) | Z3 符号执行编码、急切分支裁剪、冷启动事件配对（`paired`）、具体重放与输入简化 | [symbolic/](../src/multitest/symbolic/)、[concrete.py](../src/multitest/concrete.py)、[simplify.py](../src/multitest/simplify.py) |
| [validation.md](validation.md) | 差分与穷举测试设计、基准测试数据，以及 CLI 配置项、退出码与 JSON 报告参考 | [tests/test_differential.py](../tests/test_differential.py)、[docs/bench/medians.csv](bench/medians.csv)、[settings.py](../src/multitest/settings.py)、[cli.py](../src/multitest/cli.py) |

## 阅读建议

- **核对理论与正确性**：按顺序阅读 [semantics.md](semantics.md) → [abstract.md](abstract.md) → [arrays.md](arrays.md)。
- **了解反例生成与重放**：阅读 [ir.md](ir.md) → [symbolic.md](symbolic.md)。
- **查阅配置项、JSON 字段和实验数据**：直接查看 [validation.md](validation.md)。
