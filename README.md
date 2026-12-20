# multitest-checker

`multitest-checker` 是一个针对 C 语言算法竞赛程序的静态分析与反例生成工具，用于检查**多测清空错误**——在同一个进程内连续多次调用 `solve` 时，某一轮在首次改写某个全局或 `static` 内存位置之前，读到了上一轮遗留的非零值。

工具组合了**抽象解释**与**符号执行**：前者尝试证明任意多轮调用都安全，后者尝试构造并重放一组触发错误的两轮输入。运行结果分为三类：

| 结果 | 退出码 | 含义 |
| --- | --- | --- |
| `SAFE` | `0` | 抽象解释证明在给定参数范围内连续调用任意多轮都不会发生跨轮非零残留读。 |
| `BUG` | `1` | 构造出两组具体输入，并经独立具体解释器连续重放确认第二轮读到了上一轮残留的非零值。 |
| `UNKNOWN` | `2` | 静态分析未能排除重叠，且有界符号执行也未找到反例，不能据此判定安全或有错。 |

输入格式或源码不符合要求时返回 `INVALID_INPUT`（退出码 `3`）；内部自检失败时返回 `INTERNAL_ERROR`（退出码 `4`）。

## 文档导航

| 文档 | 内容 |
| --- | --- |
| [项目报告](report.md) | 问题背景、单轮归约定理、分析方法、实验结果与局限性 |
| [技术文档总览](docs/README.md) | 形式语义与归约证明、LLVM IR 约定、抽象解释、数组分区、符号执行、验证与工程参考 |

## 安装与快速开始

需要 **Python 3.11 或 3.12**。依赖的 `libclang`、`llvmlite` 与 `z3-solver` 会随安装包一起安装，不需要在系统中额外配置 GCC 或 Clang。

在仓库根目录创建虚拟环境并安装（Windows PowerShell）：

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e .
```

Linux 或 macOS 将第二行替换为 `source .venv/bin/activate`。安装完成后可以直接运行仓库内置样例：

```sh
multitest examples/kmp.c
multitest examples/kadane.c
multitest examples/even_sum.c
```

运行 `multitest examples/kmp.c` 时，工具会自动读取同目录下的参数范围文件 [examples/kmp.json](examples/kmp.json)，找到并简化反例，随后对比第二轮在“连续调用”和“全零冷启动”下的返回值：

```text
BUG  第二轮在本轮首次写入前读到非零持久值，已连续重放确认
  第 1 轮  solve(n=1, m=2, text={默认 1}, pattern={默认 1})
  第 2 轮  solve(n=2, m=1, text={默认 1}, pattern={默认 1})
  残留值  pat[2] = 1
  首轮末次写  examples/kmp.c:7:9  pat[i] = pattern[i - 1]  (solve)
  次轮违规读  examples/kmp.c:25:25  pat[p + 1]  (solve)
  次轮返回值  连续调用 1，冷启动 2
```

其中 `{默认 1}` 表示数组未单独列出的下标均取值 `1`。第一轮模式串长度为 `2` 时写下了 `pat[2] = 1`；第二轮模式串缩为 `[1]`，匹配成功时因为漏写 `p = nxt[p]`，下一字符继续读取 `pat[2]`，读到了上一轮残留值。

运行 `multitest examples/kadane.c` 会由抽象解释直接证明安全：

```text
SAFE  所有边的覆盖条件均成立，R 与 D 的上近似不相交
  R 的上近似（可能在写前读取） = {cur}
  D 的上近似（正常返回时可能非零） = {best}
  已检查 13 条方程依赖
```

这里只有 `cur` 可能在写前被读取，而正常返回时可能非零的只有 `best`，二者不相交，因此任意多轮调用都安全。含全局/`static` 数组的程序（如 `examples/even_sum.c`、`examples/pairs.c`）使用完全相同的命令即可分析。

## 内置样例

| 样例 | 范围文件 | 结果 | 说明 |
| --- | --- | --- | --- |
| [kmp.c](examples/kmp.c) | [kmp.json](examples/kmp.json) | `BUG` | KMP 匹配成功后漏回退 `p`，次轮读到上一轮残留的 `pat[2]` |
| [dijkstra.c](examples/dijkstra.c) | [dijkstra.json](examples/dijkstra.json) | `BUG` | 只清空了 `used[]` 漏清 `dis[]`，次轮误用旧最短路 |
| [dsu.c](examples/dsu.c) | [dsu.json](examples/dsu.json) | `BUG` | 误将 `fa[i]` 初始化为 `0` 而非 `i`，递归 `find` 读到旧 `fa[0]` |
| [diverge.c](examples/diverge.c) | [diverge.json](examples/diverge.json) | `BUG` | 第二轮陷入死循环，但循环体中依然读到了首轮留下的 `g = 1` |
| [kadane.c](examples/kadane.c) | [kadane.json](examples/kadane.json) | `SAFE` | 函数返回前清零 `cur`，实现 $R \cap D = \varnothing$ |
| [even_sum.c](examples/even_sum.c) | [even_sum.json](examples/even_sum.json) | `SAFE` | 循环前显式初始化 `cnt[0]`、`cnt[1]`，循环内动态下标读写不引入写前读 |
| [pairs.c](examples/pairs.c) | [pairs.json](examples/pairs.json) | `SAFE` | 循环内读写 `cnt[x]`，返回前逐项清零 `cnt[0]` 与 `cnt[1]` |
| [filter.c](examples/filter.c) | [filter.json](examples/filter.json) | `SAFE` | 依赖前向/后向分支过滤排除不可达分支上的读 |
| [narrow.c](examples/narrow.c) | [narrow.json](examples/narrow.json) | `SAFE` | 依赖工作列表变窄从加宽结果恢复精确循环退出值 |
| [context.c](examples/context.c) | [context.json](examples/context.json) | `SAFE` | 依赖调用上下文区分辅助函数 `echo(1)` 与 `echo(0)` |

## 检查自己的程序

把待检查的 `solve` 函数、辅助函数以及用到的全局变量或 `static` 变量放进同一个 `.c` 文件中，去掉 `#include`、`main` 和输入输出语句。例如 `count.c`：

```c
int solve(int n, const int a[]) {
    static int sum;
    for (int i = 0; i < n; ++i) {
        sum += a[i];
    }
    return sum;
}
```

在同目录下创建同名范围文件 `count.json`，为每个参数给出闭区间 `[下界, 上界]`（数组参数的区间约束其每个元素的取值；无参 `solve(void)` 可省略范围文件）：

```json
{"n": [1, 8], "a": [-2, 2]}
```

运行 `multitest count.c` 即可检查。支持的 C11 子集核心限制如下（完整语法规范见 [docs/semantics.md](docs/semantics.md)）：

- 类型仅限 `int` 标量、全局/`static` 一维定长 `int` 数组，以及 `solve` 的只读数组形参 `int a[]` / `const int a[]`。
- 持久变量默认初值为 `0`（也可显式写 `= 0` 或 `= {0}`）；自动局部变量必须在声明处初始化。
- 不支持预处理指令、指针运算、结构体、浮点数、位运算与三元运算符；`/` 和 `%` 的除数须为正整数字面量。

## 常用选项与测试

| 选项 | 说明 |
| --- | --- |
| `--ranges FILE` | 指定参数范围文件（默认读取与源码同名的 `.json`） |
| `--json FILE` | 将完整分析报告写为 JSON；传入 `-` 时直接输出到标准输出 |
| `--config FILE` | 读取 JSON 格式的分析配置（例如切换引擎或调整展开上界） |
| `--replay FILE` | 重放已保存的 `BUG` 报告，或配合源文件重放手写的两轮输入 |
| `--dump-ir FILE` | 导出经校验的未优化 LLVM IR |

常用示例：

```sh
# 保存完整报告并独立重放确认
multitest examples/kmp.c --json bug.json
multitest --replay bug.json

# 用手写输入对重放测试
multitest examples/dsu.c --replay examples/witnesses/dsu.json

# 用配置文件关闭变窄做消融对比
multitest examples/narrow.c --config examples/settings/no-narrowing.json

# 安装测试依赖并运行全部测试
python -m pip install -e ".[test]"
pytest
```

所有配置项默认值、JSON 报告字段及重放指纹校验说明见 [验证方法与工程参考](docs/validation.md)。

## 代码结构

| 路径 | 职责 |
| --- | --- |
| [src/multitest/frontend/](src/multitest/frontend/) | Clang C11 解析与子集校验、未优化 LLVM IR 生成及 17 条指令契约检查 |
| [src/multitest/abstract/](src/multitest/abstract/) | `Cell(U, J)` 区间抽象域、固定数组分区、分支过滤、加宽/变窄与结果验算 |
| [src/multitest/symbolic/](src/multitest/symbolic/) | Z3 符号执行、冷启动事件配对（`paired`）与直接两轮基线（`direct`） |
| [src/multitest/concrete.py](src/multitest/concrete.py) | 不依赖 Z3 的 LLVM IR 具体解释器与两轮连续重放 |
| [src/multitest/simplify.py](src/multitest/simplify.py) | 保持首次违规位置不变的反例输入简化 |
| [src/multitest/checker.py](src/multitest/checker.py) / [cli.py](src/multitest/cli.py) | 引擎调度、一致性检查、CLI 入口与文本/JSON 报告输出 |
