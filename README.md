# multitest-checker

检查 C 竞赛程序连续调用 `solve` 时的多测清空错误。如果某轮在第一次写入某个全局或静态位置之前读到了非零值，工具会给出两组可重放的输入，并定位上一轮的最后写入与本轮的首次违规读取。

[项目报告](report.md) · [技术文档](docs/README.md) · [检查自己的程序](#input) · [重放反例](#replay) · [分析设置](#settings)

<a id="install"></a>

## 安装与快速开始

在仓库根目录使用 **CPython 3.11 或 3.12**。在 Windows PowerShell 中运行

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e .
```

在 Linux 或 macOS 上将激活命令换为 `source .venv/bin/activate`。安装包已包含所需的 Clang 绑定、LLVM 和 Z3 依赖。若不便激活虚拟环境，Windows 下可直接用 `.\.venv\Scripts\python.exe` 和 `.\.venv\Scripts\multitest.exe`。

```sh
multitest examples/kmp.c
multitest examples/kadane.c
```

第一条检查 [KMP](examples/kmp.c)。它会自动读取 [kmp.json](examples/kmp.json)，寻找反例，简化两轮输入，并比较第二轮在连续调用和全零冷启动下的返回值。下面是一组可能的输出，数组的“默认 1”表示所有未单列的元素都取 1。

```text
BUG  第二轮在本轮首次写入前读到非零持久值，已连续重放确认
  第 1 轮  solve(n=1, m=2, text={默认 1}, pattern={默认 1})
  第 2 轮  solve(n=2, m=1, text={默认 1}, pattern={默认 1})
  残留值  pat[2] = 1
  首轮末次写  examples/kmp.c:7:9  pat[i] = pattern[i - 1]  (solve)
  次轮违规读  examples/kmp.c:25:25  pat[p + 1]  (solve)
  次轮返回值  连续调用 1，冷启动 2
```

**发现错误时退出码为 1**。第二条检查[最大子段和](examples/kadane.c)，预期得到 `SAFE`。只有 `cur` 可能在本轮首次写入前被读，只有 `best` 可能在正常返回时非零，两个集合不相交。

<a id="input"></a>

## 检查自己的程序

把 `solve` 及其依赖放进一个 C 文件，去掉头文件、输入输出和 `main`。例如在 `count.c` 中写入

```c
int solve(int n, const int a[]) {
    static int sum;
    for (int i = 0; i < n; ++i) {
        sum += a[i];
    }
    return sum;
}
```

在同一目录的 `count.json` 给出各形参的闭区间。`a` 的范围约束每个数组元素。无参的 `solve(void)` 可省略范围文件。

```json
{"n": [1, 8], "a": [-2, 2]}
```

运行 `multitest count.c` 就能看到 `sum` 的残留读。在循环前加上 `sum = 0;`，再运行同一条命令即可验证修复。若范围文件另有名称，可用 `multitest count.c --ranges other.json` 指定。

分析将整数视为数学整数、数组视为从整数到整数的映射。每轮输入独立选择，范围文件只约束形参和各元素的值。程序含全局或静态数组时只能找反例，只有只读数组形参时仍可尝试证明安全。完整限制见 [C 子集](docs/semantics.md#language)和[参数范围](docs/semantics.md#ranges)。

<a id="results"></a>

## 看懂结果

| 结果 | 退出码 | 含义 |
|---|---:|---|
| `SAFE` | 0 | 通过了安全证明的覆盖检查。给定范围内任意多轮调用都不会发生上述违规读。 |
| `BUG` | 1 | 已用两组输入连续执行并确认违规读。即使读后不返回或没有影响答案，违规读也成立。 |
| `UNKNOWN` | 2 | 没有得到证明或反例。可检查可能重叠的对象、源码位置及触及的搜索预算。 |
| `INVALID_INPUT` | 3 | 按提示检查源文件、参数范围、设置、输入对或命令行参数。 |
| `INTERNAL_ERROR` | 4 | 例如求解器模型未通过重放。请保留输入与报告，便于复现。 |

<a id="replay"></a>

## 保存与重放

```sh
multitest examples/kmp.c --json bug.json
multitest --replay bug.json
```

`--json` 保存完整证据。反例报告中的 `inputs` 是最终输入对，若发生简化，`original_inputs` 会保留原输入。`--replay` 按 `inputs` 原样重放。没有命中或中途截断时，重放结果为 `UNKNOWN`。

重放时，源码和范围文件的路径分别确定。命令行指定的路径优先，报告中的相对路径以报告所在目录为基准。只有既未指定 `--ranges`、报告也未记录范围文件时，才默认查找与源码同名的 JSON。

例如，若生成 `result.json` 时使用了 `--ranges bounds.json`，运行 `multitest solve.c --replay result.json` 仍会读取报告记录的 `bounds.json`。如果两个文件都换了位置，可用 `multitest solve.c --ranges bounds.json --replay result.json` 指定新路径。工具会校验源码和范围的 SHA-256 指纹。已有输出文件会被覆盖，输出路径必须与输入文件不同。

| 需要完成的操作 | 命令 |
|---|---|
| 重放手写输入对 | `multitest examples/dsu.c --replay examples/witnesses/dsu.json` |
| 保存安全证明，查看 `abstract.invariants` 和 `abstract.checks` | `multitest examples/kadane.c --json proof.json` |
| 只向标准输出写 JSON | `multitest examples/kadane.c --json -` |
| 导出分析使用的 [LLVM IR](docs/ir.md) | `multitest examples/diverge.c --dump-ir solve.ll` |
| 查看帮助或版本 | `multitest --help` 或 `multitest --version` |

<details>
<summary>用自己写的两组输入重放</summary>

参考 [Dijkstra 输入对](examples/witnesses/dijkstra.json)，把下面的内容保存为 `pair.json`，运行 `multitest examples/dijkstra.c --replay pair.json`。

```json
{
  "inputs": [
    {"n": 2, "w": {"default": 0, "values": {"1": 1}}},
    {"n": 2, "w": {"default": 0, "values": {"1": 2}}}
  ]
}
```

标量直接写整数。数组用 `default` 填充未列出的下标，`values` 中的键为十进制整数的字符串，可以为负数。两轮都要提供全部形参，未用到的元素也要满足范围。此例第二轮读到第一轮留下的 `dis[2] = 2`。

</details>

<a id="settings"></a>

## 分析设置

日常检查只需提供程序和形参范围。要改变分析策略或预算，用 `--config` 指定独立的设置文件。例如对照默认设置和[关闭变窄的设置](examples/settings/no-narrowing.json)。

```sh
multitest examples/narrow.c
multitest examples/narrow.c --config examples/settings/no-narrowing.json
```

第一条得到 `SAFE`。第二条只运行抽象解释，关闭变窄后无法排除两个集合的交集，得到 `UNKNOWN`。原因见[项目报告](report.md#evaluation)。

<details>
<summary>实验设置与预算</summary>

只填写想改的字段。例如将下面的内容保存为 `settings.json`，执行 `multitest examples/kmp.c --config settings.json`，让符号执行直接串接两轮，循环上限为 4。

```json
{
  "engine": "symbolic",
  "strategy": "direct",
  "loop_bound": 4,
  "timeout_s": 15
}
```

| 字段 | 默认值 | 用途 |
|---|---:|---|
| `engine` | `"auto"` | 先证明后搜索。`"abstract"` 仅证明，`"symbolic"` 仅搜索，`"both"` 同时运行并核对。 |
| `strategy` | `"paired"` | 配对两个冷启动事件，或用 `"direct"` 直接串接两轮。 |
| `simplify` | `true` | 尝试简化搜索得到的反例，保留首次违规读的位置。 |
| `compare` | `true` | 确认违规读后，比较连续调用与冷启动的次轮返回值。 |
| `narrowing` | `true` | 加宽后运行变窄工单。 |
| `context_depth` | 1 | 调用点后缀长度，取 0、1 或 2。 |
| `filter_rounds` | 4 | 每条分支边的正反向过滤轮数，0 关闭反推。 |
| `abstract_timeout_s` | 30 | 上近似的时间上限，单位为秒。 |

循环、递归、搜索与求解器的完整预算表见[符号执行](docs/symbolic.md#budgets)。数值设置需非负，两个以秒计的超时允许小数，其他数值必须为整数。未知字段、重复键和不合类型的值会被拒绝。重放时默认沿用报告的 `loop_bound`、`call_depth`、`steps_per_call`，`--config` 中的同名字段可覆盖它们。

</details>

<a id="tests"></a>

## 运行测试

```sh
python -m pip install -e ".[test]"
python -m pytest -q
```

测试和分析均无需安装系统 GCC。样例的固定输入、预期结果与测试覆盖范围见[验证方法](docs/validation.md)。
