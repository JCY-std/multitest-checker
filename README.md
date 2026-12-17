# multitest-checker

在算法竞赛（OI / ICPC）中，单个测试点往往包含多组测试数据，程序会在同一个进程内反复调用 `solve` 处理每组输入。为了避免反复分配栈空间或堆内存，选手常把工作数组和辅助状态定义成全局变量或 `static` 静态变量。一旦上一轮遗留的非零数据没有清理干净，就可能出现“单测数据全对，多测连跑出错”的**多测清空错误**。

`multitest-checker` 是面向 C 竞赛程序的多测清空错误静态分析与反例生成工具：

- **自动构造并简化反例（`BUG`）**：如果某轮调用在首次改写某个全局或静态内存位置之前读到了上一轮遗留的非零值，工具会自动搜索并简化出**两组可重放的测试输入**，精确定位**上一轮的末次写入**与**下一轮的首次违规读取**，并对比“连续调用”与“单独冷启动”下的返回值差异。
- **证明任意多轮安全（`SAFE`）**：对含有全局或 `static` 标量与一维数组的程序，工具通过抽象解释计算“首次写前可能读取”与“正常返回时可能非零”两类位置的保守上界；经后不动点独立复核并确认二者互不相交后，即可证明在给定参数范围内**连续调用任意多轮都不会发生跨轮非零残留读**（包括在函数返回前才清零的写法）。

[**项目报告（report.md）**](report.md) · [技术文档](docs/README.md) · [快速开始](#install) · [检查自己的程序](#input) · [保存与重放](#replay) · [分析设置](#settings)

<a id="install"></a>

## 安装与快速开始

请在仓库根目录下使用 **CPython 3.11 或 3.12** 创建虚拟环境并安装。安装包已内置所需的 Clang 绑定（`libclang`）、LLVM（`llvmlite`）和 Z3 求解器（`z3-solver`），**无需在系统中额外安装 GCC 或 Clang 编译器**。

在 Windows PowerShell 中运行：

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e .
```

在 Linux 或 macOS 上，只需将第二行激活命令替换为 `source .venv/bin/activate`。如果不便激活虚拟环境，Windows 下也可以直接调用 `.\.venv\Scripts\multitest.exe` 和 `.\.venv\Scripts\python.exe`。

安装完成后，可以先运行仓库自带的两个典型样例：

```sh
multitest examples/kmp.c
multitest examples/kadane.c
```

第一条命令检查 [KMP 子串计数程序](examples/kmp.c)。工具会自动读取同目录下的参数范围文件 [kmp.json](examples/kmp.json)，搜索并简化两轮反例输入，再对比第二组输入在“紧接第一轮连续调用”和“全零内存单独运行（冷启动）”两种情况下的返回值：

```text
BUG  第二轮在本轮首次写入前读到非零持久值，已连续重放确认
  第 1 轮  solve(n=1, m=2, text={默认 1}, pattern={默认 1})
  第 2 轮  solve(n=2, m=1, text={默认 1}, pattern={默认 1})
  残留值  pat[2] = 1
  首轮末次写  examples/kmp.c:7:9  pat[i] = pattern[i - 1]  (solve)
  次轮违规读  examples/kmp.c:25:25  pat[p + 1]  (solve)
  次轮返回值  连续调用 1，冷启动 2
```

输出中，数组参数的 `{默认 1}` 表示未单独列出的下标均取值 `1`；发现错误时进程的**退出码为 1**。

第二条命令检查在函数末尾清零的[最大子段和程序](examples/kadane.c)，输出 `SAFE`（退出码为 0）：

```text
SAFE  所有边的覆盖条件均成立，R 与 D 的上近似不相交
  R 的上近似（可能在写前读取） = {cur}
  D 的上近似（正常返回时可能非零） = {best}
  已检查 13 条方程依赖
```

这里只有 `cur` 可能在本轮首次写入前被读取，而只有 `best` 可能在 `solve` 正常返回时保留非零值；由于两个集合互不相交，无论连续调用多少轮都不会读到跨轮残留的非零值。

### 检查持久数组程序

含全局数组或 `static` 数组的程序使用完全相同的命令。下面两个样例都在循环内通过动态计算的下标读写持久数组 `cnt[2]`，工具均能直接证明任意多轮 `SAFE`：

```sh
multitest examples/even_sum.c
multitest examples/pairs.c --json pairs-proof.json
```

| 样例程序 | 写前读上近似 `R` | 正常返回非零上近似 `D` | 安全原因简析 |
|---|---|---|---|
| [统计和为偶数的子数组](examples/even_sum.c) | `{}`（空集） | `cnt[0]`、`cnt[1]` | 进入主循环前已逐项初始化两个计数桶，循环内弱更新始终保持“必已写入”。 |
| [统计元素相等的下标对](examples/pairs.c) | `cnt[0]`、`cnt[1]` | `ans` | 返回前逐项将两个计数桶清回 `0`，而 `ans` 在每轮入口都会被覆盖写零。 |

打开保存的 `pairs-proof.json`，可以在 `abstract.regions` 中查看工具自动划分的数组下标区间：例如 `cnt[1]` 代表单个元素，`cnt[2..8]` 代表闭区间 $[2, 8]$，首尾两端还带有无界尾段以完整覆盖全体整数下标（该程序实际只访问了 `cnt[0]` 与 `cnt[1]`）。报告中的 `abstract.reads` 与 `abstract.writes` 按命中的候选分区逐条记录数组访存，其中 `region` 为分区标签，`index_interval` 为该次访问时的下标区间。

<a id="input"></a>

## 检查自己的程序

将待检查的 `solve` 函数及其用到的全局变量、静态变量和辅助函数放入单个 C 源文件，去掉 `#include` 头文件、输入输出语句和 `main` 函数。例如在 `count.c` 中写入：

```c
int solve(int n, const int a[]) {
    static int sum;
    for (int i = 0; i < n; ++i) {
        sum += a[i];
    }
    return sum;
}
```

在同一目录下新建同名范围文件 `count.json`，用闭区间 `[下界, 上界]` 给出 `solve` 每个形参的取值范围。对于数组形参（如 `a`），区间约束的是每个元素的取值；若入口为无参函数 `solve(void)`，可以省略范围文件。

```json
{"n": [1, 8], "a": [-2, 2]}
```

运行 `multitest count.c` 即可检出静态变量 `sum` 的跨轮残留读。在循环前补上 `sum = 0;` 后再次运行同一命令，输出就会变为 `SAFE`。如果范围文件放在其他路径，可以通过 `multitest count.c --ranges other.json` 显式指定。

**建模约定与适用边界：**

- **数值与数组模型**：分析器将 `int` 视为无溢出的数学整数，将一维数组视为从任意整数下标到整数的映射；每轮输入在参数范围内独立选取，范围文件只约束单个标量或数组元素的上下界，不绑定数组长度与下标变量之间的关系。
- **持久数组与只读数组形参**：全局数组和块内 `static` 数组按[固定下标区间分区](docs/arrays.md)进行抽象解释；由于变量下标赋值可能只改写候选分区中的单个元素（需采用弱更新），对于用循环按变量下标清零数组的程序，纯抽象解释可能保守给出 `UNKNOWN` 并转入有界符号搜索。`solve` 的只读数组形参（如 `const int a[]`）每轮由外部独立传入，不计入跨轮持久状态。
- 支持的语法结构与详细语义见 [允许的 C 子集](docs/semantics.md#language) 和 [参数范围规范](docs/semantics.md#ranges)。

<a id="results"></a>

## 看懂检查结果

| 结论 | 退出码 | 含义 |
|---|---:|---|
| `SAFE` | 0 | 抽象解释得到的解已通过后不动点覆盖检查，给定参数范围内连续调用任意多轮都不会发生跨轮非零残留读。 |
| `BUG` | 1 | 已通过两组具体输入连续重放确认违规读。判定在读指令执行时生效，即使该读值随后未改变返回值或程序此后未返回，违规读依然成立。 |
| `UNKNOWN` | 2 | 未能完成安全证明，在当前搜索预算内也未找到可确认的反例。输出会列出上近似中可能重叠的变量或数组分区、可疑读取位置以及触及的搜索上限。 |
| `INVALID_INPUT` | 3 | 源文件超出支持的 C 子集，或范围文件、配置文件、输入对、命令行参数不符合要求；请按报错提示修正。 |
| `INTERNAL_ERROR` | 4 | 工具内部一致性检查未通过（例如求解器给出的模型无法在具体重放中复现，或两个引擎结论冲突）。请保留源文件与 JSON 报告以便排查。 |

<a id="replay"></a>

## 保存证据与独立重放

使用 `--json` 可以保存安全证明或反例证据。对包含两轮输入的 `BUG` 报告，可用 `--replay` 独立重放，无需重新运行符号执行或调用求解器。

```sh
multitest examples/kmp.c --json bug.json
multitest --replay bug.json
```

在 `BUG` 报告中，`inputs` 保存最终输出的两轮输入；如果反例经过了自动简化，`original_inputs` 会保留简化前的原始求解器模型输入。`--replay` 严格按报告中的 `inputs` 连续执行两轮：若未触发违规读或执行中途触及步数/循环上限而截断，重放会如实报告 `UNKNOWN`。

**重放时的文件路径解析与完整性校验：**

- 源文件路径与范围文件路径分别解析：命令行显式传入的路径优先级最高；未在命令行指定时，报告中记录的相对路径以**报告文件所在目录**为基准解析；只有既未传 `--ranges`、报告中也未记录范围文件时，才会默认查找与 C 源文件同名的 `.json` 文件。
- 例如，若生成 `result.json` 时指定了 `--ranges bounds.json`，后续执行 `multitest solve.c --replay result.json` 仍会自动读取报告所记录的 `bounds.json`；若源文件与范围文件都移动了位置，可用 `multitest solve.c --ranges bounds.json --replay result.json` 一并覆盖。
- 重放由报告生成的见证时，工具会校验源文件文本与参数范围的 SHA-256 指纹，防止代码或范围改动后误用旧报告。输出文件若已存在会被覆盖，但工具禁止任何输出路径与输入文件相同。

| 常见操作 | 命令示例 |
|---|---|
| 重放手写的两轮输入对 | `multitest examples/dsu.c --replay examples/witnesses/dsu.json` |
| 保存安全证明并查看 `abstract.invariants` 与 `abstract.checks` | `multitest examples/kadane.c --json proof.json` |
| 仅向标准输出打印纯 JSON（便于脚本管道处理） | `multitest examples/kadane.c --json -` |
| 导出前端生成并经校验的 [LLVM IR](docs/ir.md) | `multitest examples/diverge.c --dump-ir solve.ll` |
| 查看命令行帮助或版本号 | `multitest --help` 或 `multitest --version` |

<details>
<summary>如何编写手写输入对进行重放</summary>

参考仓库中的 [Dijkstra 输入对样例](examples/witnesses/dijkstra.json)，将以下内容保存为 `pair.json`，再运行 `multitest examples/dijkstra.c --replay pair.json`：

```json
{
  "inputs": [
    {"n": 2, "w": {"default": 0, "values": {"1": 1}}},
    {"n": 2, "w": {"default": 0, "values": {"1": 2}}}
  ]
}
```

- **标量形参**：直接填写整数。
- **只读数组形参**：使用 `{"default": 默认值, "values": {"下标": 元素值}}` 表示；未在 `values` 中列出的所有下标均取 `default`，下标键写成十进制整数字符串（允许负下标）。
- 两轮输入都必须给出 `solve` 的全部形参，且包括 `default` 与未实际访问元素在内的所有显式数值都必须落在参数范围内。运行上例时，第二轮会在选点阶段读到第一轮遗留的 `dis[2] = 2`。

</details>

<a id="settings"></a>

## 分析设置

日常使用无需额外配置。若希望单独运行某个分析引擎、切换搜索策略或调整预算进行消融实验，可以用 `--config` 传入 JSON 配置文件。例如对比默认配置与[关闭变窄迭代的配置](examples/settings/no-narrowing.json)：

```sh
multitest examples/narrow.c
multitest examples/narrow.c --config examples/settings/no-narrowing.json
```

第一条命令默认开启变窄迭代，能够收紧循环变量区间并证明 `SAFE`；第二条命令仅运行抽象解释且关闭了变窄，加宽后的无界区间无法证明函数末尾赋给 `g` 的值必为零，因此退化为 `UNKNOWN`。详细分析见[项目报告第 4.3 节](report.md#evaluation)。

<details>
<summary>配置字段与搜索预算说明</summary>

配置文件只需填写需要修改的字段，其余字段自动沿用默认值。例如将以下内容保存为 `settings.json` 并运行 `multitest examples/kmp.c --config settings.json`，即可改为仅运行符号执行、采用直接串接两轮的策略，并将循环展开上限设为 4：

```json
{
  "engine": "symbolic",
  "strategy": "direct",
  "loop_bound": 4,
  "timeout_s": 15
}
```

| 字段 | 默认值 | 说明 |
|---|---:|---|
| `engine` | `"auto"` | 分析模式：`"auto"` 先尝试抽象解释证明安全，未证出时转入符号搜索；`"abstract"` 仅运行抽象解释；`"symbolic"` 仅运行符号执行；`"both"` 同时运行两者并交叉核对结论。 |
| `strategy` | `"paired"` | 符号搜索策略：`"paired"` 在单棵冷启动路径树上配对读写事件；`"direct"` 在第一轮正常返回路径后直接串接第二轮执行。 |
| `simplify` | `true` | 找到反例后，在保持首次违规读位置不变的前提下简化两轮输入。 |
| `compare` | `true` | 确认违规读后，额外比较第二轮在“连续调用”与“全零冷启动”下的返回值。 |
| `narrowing` | `true` | 抽象解释加宽收敛后，运行基于工作列表的变窄迭代以恢复区间精度。 |
| `context_depth` | `1` | 过程间分析的调用点上下文后缀长度（$k$-CFA），可选 `0`、`1` 或 `2`。 |
| `filter_rounds` | `4` | 每条条件分支边上的正向/反向区间过滤轮数；设为 `0` 时关闭向操作数的反向收缩。 |
| `abstract_timeout_s` | `30` | 抽象解释（安全证明阶段）的时间上限，单位为秒。 |

关于循环次数（`loop_bound`）、调用栈深度（`call_depth`）、单轮步数（`steps_per_call`）、路径状态上限与 Z3 求解超时的完整参数表，请参见[符号执行预算说明](docs/symbolic.md#budgets)。

所有数值配置均须非负：两个以秒为单位的超时字段允许小数，其余数值字段必须为整数；未知字段、重复 JSON 键或类型不匹配的值均会被拒绝。使用 `--replay` 重放报告时，默认沿用报告记录的 `loop_bound`、`call_depth` 与 `steps_per_call`，也可以通过 `--config` 中的同名字段覆盖。

</details>

<a id="tests"></a>

## 运行测试套件

```sh
python -m pip install -e ".[test]"
python -m pytest -q
```

测试套件涵盖前端语法与 IR 校验、抽象域代数性质、过程间加宽与变窄、符号执行与具体重放一致性，以及小输入空间上的跨引擎差分测试。各测试用例的检验目标与覆盖范围见[验证方法与工程参考](docs/validation.md)。
