# 前端与共享 LLVM IR 约定

抽象解释、符号执行与具体重放三个引擎不直接解释 C 源码，而是共用一份由 `llvmlite` 生成并经过校验的**未优化 LLVM IR**。本文档说明前端从 C11 AST 翻译到 IR 的精确规则，以及三个引擎共同依赖的 17 条指令契约。

## 1. 为什么采用未优化的自定义 LLVM IR

相比直接调用 `clang -O0/-O2 -S -emit-llvm` 或直接解释 Clang AST，从校验后的 Clang AST 自行降级（[frontend/lower.py](../src/multitest/frontend/lower.py)）有两个直接好处：

1. **完整保留源级读取**：优化 Pass（例如死代码消除、全局值编号、冗余加载消除）可能把诸如 `int old = g;` 或未使用的数组读取直接消掉，从而掩盖真实的多测清空违规读。自行降级不做任何优化，确保源码里的每一次读写都准确对应一条 `load` / `store`。
2. **指令集极小且语义统一**：直接用 `clang` 生成的 IR 会随 LLVM 版本、目标三元组和 ABI 变化而带入 `nsw`、`inbounds`、类型扩展、平台属性等细节。本项目的降级器把整个语言子集规约到固定的 **17 种 LLVM 指令**，并由 [frontend/verify.py](../src/multitest/frontend/verify.py) 做强制校验，使三个后端对每条指令的语义保持完全一致。

可以使用 `--dump-ir` 导出任意程序的校验后 IR：

```sh
multitest examples/kmp.c --dump-ir kmp.ll
```

## 2. AST 到 LLVM IR 的翻译规则

### 内存对象与变量

- **全局与静态持久对象**：文件级全局变量保留原名；函数内 `static` 标量或数组提升为 LLVM `GlobalVariable`，按 `<函数名>.<变量名>.<行>.<列>` 命名以避免同名冲突。类型均为 `i32` 或 `[N x i32]`，初始化器统一为 `zeroinitializer`。
- **自动局部变量与标量形参**：全部在函数入口基本块 `entry` 开头通过无参 `alloca i32` 分配独立栈槽（命名为 `<变量名>.addr`）。标量形参在 `entry` 块依次 `store` 到对应栈槽；局部声明的初始化表达式在声明语句执行到时求值并 `store`。
- **只读输入数组形参**：仅出现在 `solve` 参数表中，类型为 `i32*`，不分配 `alloca`，直接作为指针操作数用于 `getelementptr`。

### 数组寻址与赋值

- **数组寻址**：持久数组 `a[e]` 降级为 `getelementptr [N x i32], [N x i32]* @a, i32 0, i32 %idx`；输入数组 `a[e]` 降级为 `getelementptr i32, i32* %a, i32 %idx`。两条指令均**不带 `inbounds` 标志**，与数学整数全函数数组语义一致。
- **左值单次求值**：对于复合赋值（`+=`、`-=`、`*=`、`/=`、`%=`）和 `++`/`--`，先对左值调用一次 `address()` 计算地址（包括数组下标表达式），再对该地址依次执行 `load`、算术运算和 `store`。这样即使下标是复杂表达式，也不会被求值两次。

### 算术、比较与短路控制流

- **算术与比较**：`+ - * / %` 分别降级为 `add`、`sub`、`mul`、`sdiv`、`srem`（均不带 `nsw`/`nuw`）；一元负号 `-e` 降级为 `sub i32 0, %e`；一元 `+e` 直接返回 `%e`。比较运算符在值上下文中先生成 `icmp <pred> i32`（结果 `i1`），再经 `zext i1 ... to i32` 转为 `0` 或 `1`；逻辑非 `!e` 在值上下文中降级为 `icmp eq i32 %e, 0` 后接 `zext`。
- **条件上下文短路展开**：`if`、`while`、`for` 的条件不先求成 `0/1` 再判断，而是由 `condition()` 直接把 `!`、`&&`、`||` 展开成基本块跳转（必要时引入 `logic.rhs` 块）和直接的 `icmp` + 条件 `br i1`。这样既保证了 C 的短路求值语义，也让抽象解释的分支过滤器可以直接看到底层整数比较指令。
- **值上下文短路展开**：出现在赋值或算术中的 `&&` / `||` 会创建 `logic.true`、`logic.false`、`logic.end` 三个基本块，在 `logic.end` 用一条 `phi i32 [ 1, %logic.true ], [ 0, %logic.false ]` 汇总结果。

### 循环结构与函数封口

- **循环基本块**：所有 `while` 和 `for` 统一生成 `loop.cond`（循环头）、`loop.body`（循环体）、`loop.step`（仅当 `for` 有更新子句时存在）和 `loop.end`（出口）。每构造一个循环，降级器就在 `Program.loops` 中记录 `(header, body, exit)` 三元组：抽象解释把 `header` 设为加宽点，符号执行与具体重放在进入 `body` 时累加迭代计数、进入 `exit` 时清零计数。
- **跨函数语法可达性与封口**：函数体降级完成后，`reachable_ends()` 从各函数入口同时做语法可达性分析——遇到 `call` 时挂起该调用点后续指令，直到被调函数存在可达返回点时才恢复，从而避免无出口的互递归函数被误认为能正常返回。随后对每个末尾尚无终结指令的基本块：
  - 若不在 `reachable_ends` 中（例如 `return` 或 `for (;;)` 之后的死块），补 `unreachable`；
  - 若可达且为 `void` 函数，补 `ret void`；
  - 若可达且为 `int` 函数，直接抛出 `INVALID_INPUT`（`int 函数可能未返回整数`）。

## 3. 校验后的 17 指令契约

[frontend/verify.py](../src/multitest/frontend/verify.py) 先把 IR 文本交给 `llvmlite.binding.parse_assembly(...).verify()` 通过 LLVM 原生类型与 SSA 校验，再逐条检查以下自定义契约（任一项不满足直接报 `INTERNAL_ERROR`）：

| 指令 | 契约要求 |
| --- | --- |
| `alloca` | 必须位于函数入口块，无操作数，类型为 `i32*`。 |
| `getelementptr` | 不带 `inbounds`，末尾下标为 `i32`；基址只能是持久数组全局变量（3 操作数，中间为 `i32 0`）或 `solve` 的输入数组形参（2 操作数）。 |
| `load` / `store` | 地址只能是 `alloca`、持久标量全局变量或合法的 `getelementptr`；`store` 禁止写入输入数组。 |
| `add` / `sub` / `mul` | 无 `nsw`/`nuw` 标志，结果为 `i32`。 |
| `sdiv` / `srem` | 无额外标志，结果为 `i32`，第二操作数必须为正 `i32` 常量。 |
| `icmp` | 操作数为 `i32`，谓词限于 `eq`、`ne`、`slt`、`sle`、`sgt`、`sge`。 |
| `zext` | 操作数为 `i1`，结果为 `i32`。 |
| `phi` | 结果为 `i32`。 |
| `br` | 无条件跳转或条件为 `i1` 的分支跳转。 |
| `call` | 只能直接调用本模块内已定义的辅助函数，禁止调用 `solve`。 |
| `ret` / `ret void` | 与函数返回类型一致（`i32` 或 `void`）。 |
| `unreachable` | 必须不在 `reachable_ends(module)` 中（任何语法可达路径上都不应出现）。 |

此外，每条指令都必须在 `Program.locations` 中登记源码位置 `Location(line, column, text)`（基于 Clang 的 UTF-8 字节偏移截取源码文本，避免中文注释导致列号错位），用于后续精确报告违规读写的源码位置和原始代码片段。
