"""Clang C11 parsing and validation of the source subset in docs/semantics.md.

The normalized nodes survive the lifetime of the Clang translation unit.
Names in expressions are already resolved to declarations at this point.
"""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
import re

from clang import cindex as ci

from ..spec import InvalidInput, Location


@dataclass(frozen=True)
class Variable:
    name: str
    offset: int
    at: Location
    persistent: bool = False
    # None for scalars, 0 for input arrays, positive for persistent arrays.
    size: int | None = None


@dataclass(frozen=True)
class Node:
    kind: str
    at: Location
    args: tuple[Node | None, ...] = ()
    value: int | str | Variable | None = None


@dataclass
class Function:
    name: str
    at: Location
    returns_int: bool
    params: list[Variable]
    body: Node


@dataclass
class Unit:
    globals: list[Variable]
    functions: list[Function]


_LITERAL = re.compile(r"0|[1-9][0-9]*")
_COMPOUND = {"+=", "-=", "*=", "/=", "%="}
_BINARY = {"+", "-", "*", "/", "%", "==", "!=", "<", "<=", ">", ">=", "&&", "||"}


def _lexical_check(source, filename):
    """Reject preprocessing before Clang can follow any include directives."""

    def reject(i, message):
        line = source.count("\n", 0, i) + 1
        col = i - source.rfind("\n", 0, i)
        raise InvalidInput(f"{filename}:{line}:{col}: {message}")

    # Trigraph replacement and line splicing precede comment removal.
    m = re.search(r"\?\?[=/'()!<>-]|\\[ \t\v\f]*[\r\n]|\x00", source)
    if m:
        reject(m.start(), "不允许三字符序列、续行或 NUL")
    for m in re.finditer(r"//[^\r\n]*|/\*[\s\S]*?\*/|#|%:|[\\'\"$]", source):
        if not m[0].startswith("/"):
            reject(m.start(), "不允许预处理指令、字符或字符串字面量及扩展语法")


class Validator:
    def __init__(self, source: str, filename: str):
        self.filename = filename
        _lexical_check(source, filename)
        # Use a fixed unsaved .c path, independent of the user's path/extension.
        self.source = (source + "\n").encode("utf-8")
        self.tu = ci.Index.create().parse(
            "input.c",
            args=["-x", "c", "-std=c11", "-ffreestanding", "-nostdinc", "-pedantic-errors"],
            unsaved_files=[("input.c", self.source)],
            options=ci.TranslationUnit.PARSE_DETAILED_PROCESSING_RECORD,
        )
        for d in self.tu.diagnostics:
            if d.severity >= ci.Diagnostic.Error:
                self.error(d, d.spelling)
        # Clang source offsets and columns count UTF-8 bytes. Use byte slices
        # for expression text and token boundaries, including after CJK comments.
        self.offsets, self.spellings = [], []
        for tok in self.tu.cursor.get_tokens():
            if tok.kind != ci.TokenKind.COMMENT:
                self.offsets.append(tok.location.offset)
                self.spellings.append(tok.spelling)
        self.variables = {}
        self.definitions = {}
        self.prototypes = {}
        self.in_initializer = None
        self.returns_int = False

    def error(self, c, message):
        p = c.location
        raise InvalidInput(f"{self.filename}:{p.line or 1}:{p.column or 1}: {message}")

    def at(self, c):
        start, end = c.extent.start, c.extent.end
        return Location(start.line, start.column, self.source[start.offset : end.offset].decode())

    def tokens(self, c, *, start=None, end=None):
        i = bisect_left(self.offsets, c.extent.start.offset if start is None else start)
        j = bisect_left(self.offsets, c.extent.end.offset if end is None else end)
        return self.spellings[i:j]

    def unit(self):
        globals_ = []
        for c in self.tu.cursor.get_children():
            if c.location.file is None:  # Clang's predefined macros
                continue
            if c.kind == ci.CursorKind.FUNCTION_DECL:
                self.signature(c)
            elif c.kind == ci.CursorKind.VAR_DECL:
                globals_.append(self.variable(c, file_scope=True)[0])
            elif c.kind == ci.CursorKind.MACRO_INSTANTIATION:
                self.error(c, "不支持宏展开")
            else:
                self.error(c, "文件级只接受 int 对象、函数原型和函数定义")
        if "solve" not in self.definitions:
            self.error(self.tu.cursor, "需要恰好一个 solve 函数定义")
        for name, c in self.prototypes.items():
            if name not in self.definitions:
                self.error(c, f"函数 {name} 必须在本文件定义")
        functions = []
        for name, (c, params, body) in self.definitions.items():
            self.returns_int = c.result_type.kind == ci.TypeKind.INT
            functions.append(Function(name, self.at(c), self.returns_int, params, self.stmt(body)))
        return Unit(globals_, functions)

    def signature(self, c):
        name = c.spelling
        is_def = c.is_definition()
        children = list(c.get_children())
        body = children.pop() if is_def and children else None
        if (
            is_def
            and (body is None or body.kind != ci.CursorKind.COMPOUND_STMT)
            or c.type.kind != ci.TypeKind.FUNCTIONPROTO
            or c.type.is_function_variadic()
            or c.result_type.spelling not in ("int", "void")
        ):
            self.error(c, "函数必须有完整原型，返回 int 或 void，无参数写 (void)")
        header = self.tokens(c, end=body.extent.start.offset if body else None)
        expected = ["static"] if c.storage_class == ci.StorageClass.STATIC else []
        expected += [c.result_type.spelling, name, "("]
        if not children:
            expected.append("void")
        params = []
        for p in children:
            if p.kind != ci.CursorKind.PARM_DECL:
                self.error(p, "不允许函数属性或扩展声明")
            spelling = self.tokens(p)
            ident = [p.spelling] if p.spelling else []
            if is_def and not ident:
                self.error(p, "形参必须命名")
            scalar = ["int", *ident]
            size = None
            if spelling != scalar:
                array = [*scalar, "[", "]"]
                if name != "solve" or spelling not in (array, ["const", *array]):
                    self.error(p, "只允许 int 形参和 solve 的只读 int a[] 或 const int a[]")
                size = 0
            if params:
                expected.append(",")
            expected.extend(spelling)
            var = Variable(p.spelling, p.location.offset, self.at(p), size=size)
            if is_def:
                self.variables[var.offset] = var
            params.append(var)
        if header != expected + [")"]:
            self.error(c, "不支持该函数声明，请使用完整的 int 或 void 函数原型")
        self.prototypes[name] = c
        if is_def:
            self.definitions[name] = c, params, body

    def variable(self, c, *, file_scope=False):
        if c.kind != ci.CursorKind.VAR_DECL:
            self.error(c, "仅允许 int 变量声明")
        offset = c.location.offset
        static = c.storage_class == ci.StorageClass.STATIC
        persistent = static or file_scope
        if file_scope and c.canonical.location.offset != offset:
            self.error(c, "不允许重复声明同一变量")
        head = self.tokens(c, end=offset)
        # Clang includes preceding declarators in a grouped declaration.
        prefix = ["static", "int"] if static else ["int"]
        if head != prefix and not (
            persistent and head[: len(prefix)] == prefix and head[-1:] == [","]
        ):
            self.error(c, "变量只允许 int 或 static int")
        tail = self.tokens(c, start=offset)[1:]
        size = None
        if c.type.kind == ci.TypeKind.CONSTANTARRAY:
            if (
                not persistent
                or len(tail) < 3
                or tail[0] != "["
                or tail[2] != "]"
                or not _LITERAL.fullmatch(tail[1])
                or not 1 <= int(tail[1]) <= 2147483647
                or c.type.element_type.spelling != "int"
            ):
                self.error(c, "一维数组必须为持久 int 数组，长度须为正十进制 int 字面量")
            size = int(tail[1])
            tail = tail[3:]
        elif c.type.spelling != "int":
            self.error(c, "只支持 int 标量或持久的一维 int 数组")
        var = Variable(c.spelling, offset, self.at(c), persistent, size)
        self.variables[offset] = var
        if persistent:
            init = ["=", "0"] if size is None else ["=", "{", "0", "}"]
            if tail and tail != init:
                self.error(c, "持久对象初值只能是 0 或数组 {0}")
            return var, None
        children = list(c.get_children())
        if tail[:1] != ["="] or len(children) != 1:
            self.error(c, "每个自动局部 int 必须在声明处初始化")
        self.in_initializer = offset
        value = self.expression(children[0], allow_call=True)
        self.in_initializer = None
        return var, value

    def unwrap(self, c):
        while c.kind in (ci.CursorKind.UNEXPOSED_EXPR, ci.CursorKind.PAREN_EXPR):
            children = list(c.get_children())
            if len(children) != 1:
                self.error(c, "无法识别隐式转换")
            inner = children[0]
            if c.kind == ci.CursorKind.UNEXPOSED_EXPR:
                if (
                    inner.extent.start.offset != c.extent.start.offset
                    or inner.extent.end.offset != c.extent.end.offset
                ):
                    self.error(c, "不支持该扩展表达式")
            c = inner
        return c

    def operator(self, c, children):
        if len(children) == 2:
            ops = self.tokens(
                c, start=children[0].extent.end.offset, end=children[1].extent.start.offset
            )
        else:
            ops = self.tokens(c, end=children[0].extent.start.offset) + self.tokens(
                c, start=children[0].extent.end.offset
            )
        if len(ops) != 1:
            self.error(c, "无法识别运算符")
        return ops[0]

    def lvalue(self, c, *, writing=False):
        c = self.unwrap(c)
        base, args = c, ()
        if c.kind == ci.CursorKind.ARRAY_SUBSCRIPT_EXPR:
            base, index = c.get_children()
            base = self.unwrap(base)
            args = (self.expression(index),)
        if base.kind != ci.CursorKind.DECL_REF_EXPR:
            self.error(c, "只允许变量或直接数组下标")
        offset = base.referenced.location.offset
        if offset == self.in_initializer:
            self.error(c, "局部变量初始化式不得引用自身")
        var = self.variables.get(offset)
        if var is None or bool(args) != (var.size is not None):
            self.error(c, "数组只能作为下标访问的基址")
        if writing and var.size == 0:
            self.error(c, "输入数组只能读取")
        return Node("ref", self.at(c), args, var)

    def call(self, c, *, as_value):
        target, *args = c.get_children()
        target = self.unwrap(target)
        name = target.spelling
        if (
            target.kind != ci.CursorKind.DECL_REF_EXPR
            or name not in self.definitions
            or target.referenced.kind != ci.CursorKind.FUNCTION_DECL
            or name == "solve"
        ):
            self.error(c, "只能直接调用本文件中定义的辅助函数")
        if as_value and c.type.kind != ci.TypeKind.INT:
            self.error(c, "值上下文只能调用返回 int 的函数")
        return Node("call", self.at(c), tuple(self.expression(a) for a in args), name)

    def literal(self, c):
        spelling = self.tokens(c)
        if (
            len(spelling) != 1
            or not _LITERAL.fullmatch(spelling[0])
            or c.type.kind != ci.TypeKind.INT
            or len(spelling[0]) > 10
            or int(spelling[0]) > 2147483647
        ):
            self.error(c, "整数须为 0 到 2147483647 之间的十进制字面量")
        return Node("literal", self.at(c), value=int(spelling[0]))

    def expression(self, c, *, allow_call=False):
        c = self.unwrap(c)
        kind = c.kind
        if kind == ci.CursorKind.INTEGER_LITERAL:
            return self.literal(c)
        if kind in (ci.CursorKind.DECL_REF_EXPR, ci.CursorKind.ARRAY_SUBSCRIPT_EXPR):
            return self.lvalue(c)
        if kind == ci.CursorKind.CALL_EXPR and allow_call:
            return self.call(c, as_value=True)
        if kind in (ci.CursorKind.BINARY_OPERATOR, ci.CursorKind.UNARY_OPERATOR):
            children = list(c.get_children())
            op = self.operator(c, children)
            if op in (_BINARY if len(children) == 2 else {"+", "-", "!"}):
                args = tuple(self.expression(ch) for ch in children)
                self.check_divisor(c, op, args[-1])
                return Node("binary" if len(args) == 2 else "unary", self.at(c), args, op)
        self.error(c, "此处需要纯整数表达式。调用、赋值和自增请拆为独立语句")

    def check_divisor(self, c, op, rhs):
        if op in ("/", "%", "/=", "%=") and (rhs.kind != "literal" or rhs.value <= 0):
            self.error(c, "除数或模数必须为正整数字面量")

    def update(self, c, *, init=False):
        c = self.unwrap(c)
        children = list(c.get_children())
        if c.kind == ci.CursorKind.UNARY_OPERATOR and not init:
            op = self.operator(c, children)
            if op in ("++", "--"):
                lhs = self.lvalue(children[0], writing=True)
                one = Node("literal", self.at(c), value=1)
                return Node("assign", self.at(c), (lhs, one), op[0] + "=")
        if c.kind in (ci.CursorKind.BINARY_OPERATOR, ci.CursorKind.COMPOUND_ASSIGNMENT_OPERATOR):
            op = self.operator(c, children)
            if op == "=" or op in _COMPOUND:
                lhs = self.lvalue(children[0], writing=True)
                rhs = self.expression(children[1], allow_call=op == "=" and not lhs.args)
                self.check_divisor(c, op, rhs)
                return Node("assign", self.at(c), (lhs, rhs), op)
        self.error(c, "此处只允许独立赋值或自增、自减语句")

    def for_loop(self, c, children):
        # libclang omits missing clauses. Split using the first two
        # semicolons, even when a declaration includes its own semicolon.
        offsets = self.offsets
        lo = bisect_left(offsets, c.extent.start.offset)
        hi = bisect_left(offsets, children[-1].extent.start.offset)
        semis = [offsets[i] for i in range(lo, hi) if self.spellings[i] == ";"]
        if len(semis) != 2:
            self.error(c, "无法识别 for 语句的三个子句")
        clauses = [None, None, None]
        for child in children[:-1]:
            i = bisect_left(semis, child.extent.start.offset)
            if i == 0 and child.kind == ci.CursorKind.DECL_STMT:
                clauses[0] = self.stmt(child)
            elif i == 1:
                clauses[1] = self.expression(child)
            else:
                clauses[i] = self.update(child, init=i == 0)
        return Node("loop", self.at(c), (*clauses, self.stmt(children[-1])))

    def stmt(self, c):
        c = self.unwrap(c)
        kind = c.kind.name
        children = list(c.get_children())
        at = self.at(c)
        if kind == "COMPOUND_STMT":
            return Node("block", at, tuple(self.stmt(s) for s in children))
        if kind == "DECL_STMT":
            if len(children) != 1:
                self.error(c, "局部声明必须每条一个变量")
            var, init = self.variable(children[0])
            return Node("decl", at, (init,), var)
        if kind in ("NULL_STMT", "BREAK_STMT", "CONTINUE_STMT"):
            return Node(kind.split("_")[0].lower(), at)
        if kind == "IF_STMT":
            return Node(
                "if", at, (self.expression(children[0]), *(self.stmt(s) for s in children[1:]))
            )
        if kind == "WHILE_STMT":
            return Node(
                "loop", at, (None, self.expression(children[0]), None, self.stmt(children[1]))
            )
        if kind == "FOR_STMT":
            return self.for_loop(c, children)
        if kind == "RETURN_STMT":
            if bool(children) != self.returns_int:
                self.error(c, "int 函数必须返回整数，void 函数只能写 return;")
            return Node("return", at, tuple(self.expression(s, allow_call=True) for s in children))
        if kind == "CALL_EXPR":
            return self.call(c, as_value=False)
        return self.update(c)
