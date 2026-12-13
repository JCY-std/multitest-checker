"""Command-line frontend for analysis and independent witness replay."""

import argparse
from dataclasses import asdict
from importlib.metadata import version
import os
from pathlib import Path
import platform
import sys

from . import __version__
from .checker import check
from .concrete import replay
from .inputs import dump_json, fingerprint, load_json, parse_ranges, validate_pair
from .numbers import ArithmeticLimit
from .report import render
from .settings import settings
from .spec import InvalidInput


EXIT = {"SAFE": 0, "BUG": 1, "UNKNOWN": 2, "INVALID_INPUT": 3, "INTERNAL_ERROR": 4}


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse's default exit code 2 is reserved for UNKNOWN.
        self.print_usage(sys.stderr)
        self.exit(EXIT["INVALID_INPUT"], f"INVALID_INPUT  {message}\n")


def parser() -> argparse.ArgumentParser:
    cli = _Parser(
        prog="multitest",
        usage=(
            "multitest 源文件.c [--ranges 范围.json] [选项]\n"
            "       multitest [源文件.c] --replay 报告.json [选项]\n"
            "       multitest 源文件.c --replay 输入对.json [选项]"
        ),
        allow_abbrev=False,
        add_help=False,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="自动尝试证明安全。若找到反例，简化输入并显示读写位置和返回值对比。",
        epilog=(
            "  multitest examples/kmp.c --json bug.json\n"
            "  multitest --replay bug.json\n"
            "  multitest examples/dsu.c --replay examples/witnesses/dsu.json\n\n"
            "输入格式与分析设置见 README.md。"
        ),
    )
    inputs = cli.add_argument_group("输入")
    inputs.add_argument(
        "source", type=Path, nargs="?", metavar="源文件.c", help="包含 solve 的 C 文件"
    )
    inputs.add_argument(
        "--replay",
        type=Path,
        action="append",
        metavar="FILE",
        help="重放已保存的报告，或配合源文件重放手写输入对",
    )
    inputs.add_argument(
        "--ranges",
        type=Path,
        metavar="FILE",
        help="指定范围文件，默认沿用报告中的路径，未记录时读取源码同名 JSON",
    )
    common = cli.add_argument_group("可选")
    common.add_argument("--json", metavar="FILE", help="保存完整报告，- 表示只向标准输出写 JSON")
    common.add_argument("--config", type=Path, metavar="FILE", help="读取实验设置")
    common.add_argument("--dump-ir", type=Path, metavar="FILE", help="导出经校验的 LLVM IR")
    common.add_argument("--version", action="version", version=__version__, help="显示版本")
    common.add_argument("--help", action="help", help="显示帮助")
    return cli


def _read_witness(ns):
    witness = load_json(ns.replay)
    if not isinstance(witness, dict) or not isinstance(witness.get("options", {}), dict):
        raise InvalidInput("见证应是含 inputs 字段的 JSON 对象")
    if "inputs" not in witness:
        raise InvalidInput("报告中没有可重放的两轮输入，请使用 BUG 报告")
    files = witness.get("files", {})
    if not isinstance(files, dict):
        raise InvalidInput("报告的 files 字段应为 JSON 对象")
    base = ns.replay.resolve().parent
    if ns.source is None:
        source = files.get("source", witness.get("source"))
        if not isinstance(source, str) or not source:
            raise InvalidInput(
                "报告缺少源文件路径，手写输入请用 multitest 源文件.c --replay 输入对.json"
            )
        ns.source = base / source
    if ns.ranges is None and "ranges" in files:
        if not isinstance(files["ranges"], str) or not files["ranges"]:
            raise InvalidInput("报告的范围文件路径无效")
        ns.ranges = base / files["ranges"]
    return witness


def _paths(ns):
    witness = None
    if ns.replay:
        if len(ns.replay) != 1:
            raise InvalidInput("请只指定一份重放报告或输入对")
        ns.replay = ns.replay[0]
        witness = _read_witness(ns)
    if ns.source is None:
        raise InvalidInput("请指定 C 源文件，或用 --replay 指定报告")
    ns.implicit_ranges = ns.ranges is None
    if ns.implicit_ranges:
        ns.ranges = ns.source.with_suffix(".json")
    inputs = [ns.source, ns.ranges, ns.config, ns.replay]
    outputs = [ns.dump_ir, Path(ns.json) if ns.json and ns.json != "-" else None]
    paths = [p for p in inputs + outputs if p is not None]
    if len({p.resolve() for p in paths}) != len(paths):
        raise InvalidInput("源文件、范围、设置、见证和输出应使用不同路径")
    for output in outputs:
        if (
            output
            and output.exists()
            and any(p != output and p.exists() and p.samefile(output) for p in paths)
        ):
            raise InvalidInput("输出不可覆盖输入文件或其他输出")
    return witness


def _report_path(path, output):
    if not output or output == "-":
        return str(path)
    try:
        return os.path.relpath(path.resolve(), Path(output).resolve().parent)
    except ValueError:  # Different drives on Windows.
        return str(path.resolve())


def _replay(program, ranges, witness, identity, opts):
    if witness.get("fingerprint", identity) != identity:
        raise InvalidInput("源文件或参数范围与见证不匹配")
    inputs = witness["inputs"]
    validate_pair(program, ranges, inputs)
    trace = replay(program, inputs, opts)
    if trace["violation"]:
        status, reason = "BUG", "已在连续重放时确认违规读"
    else:
        status = "UNKNOWN"
        end = trace["rounds"][-1]["status"]
        reason = (
            "这组输入没有触发错误，不能据此证明安全" if end == "returned" else f"重放截断于 {end}"
        )
    return dict(
        status=status, reason=reason, engine="replay", inputs=inputs, options=asdict(opts), **trace
    )


def execute(ns: argparse.Namespace, witness) -> dict:
    from .frontend import compile_source

    config = settings(
        ns.config, witness.get("options") if witness else None, include_ssa=bool(ns.json)
    )
    opts = config.options
    path = ns.source
    source = path.read_text(encoding="utf-8-sig")
    program = compile_source(source, str(path))
    files = {"source": _report_path(path, ns.json)}
    if ns.implicit_ranges and not ns.ranges.exists():
        if program.solve.args:
            names = ", ".join(arg.name for arg in program.solve.args)
            raise InvalidInput(
                f"请在 {ns.ranges} 中为 {names} 提供 [下界, 上界]，或用 --ranges 指定范围文件"
            )
        ranges = {}
    else:
        ranges = parse_ranges(program, load_json(ns.ranges))
        files["ranges"] = _report_path(ns.ranges, ns.json)
    identity = fingerprint(source, ranges)
    if ns.dump_ir:
        ns.dump_ir.write_text(str(program.module), encoding="utf-8")
    if witness is None:
        report = check(program, ranges, opts, config.engine)
        if config.simplify and report["status"] == "BUG":
            from .simplify import simplify

            simplify(program, ranges, opts, report)
    else:
        report = _replay(program, ranges, witness, identity, opts)

    versions = {name: version(name) for name in ("libclang", "llvmlite", "z3-solver")}
    versions.update(multitest=__version__, python=platform.python_version())
    report.update(
        source=str(path), files=files, fingerprint=identity, versions=versions, ranges=ranges
    )
    return report


def main(argv=None):
    # On Windows a pipe otherwise inherits the legacy ANSI encoding, even
    # when the receiving process expects UTF-8 JSON.
    if sys.platform == "win32" and argv is None:
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure") and not stream.isatty():
                stream.reconfigure(encoding="utf-8")
    cli = parser()
    args = sys.argv[1:] if argv is None else argv
    if not args:
        cli.print_help()
        return 0
    ns = cli.parse_args(args)
    paths_checked = False
    try:
        witness = _paths(ns)
        paths_checked = True
        report = execute(ns, witness)
    except (InvalidInput, OSError, UnicodeError) as exc:
        report = {"status": "INVALID_INPUT", "reason": str(exc)}
    except ArithmeticLimit as exc:
        report = {"status": "UNKNOWN", "reason": str(exc)}
    except (MemoryError, RecursionError):
        report = {"status": "UNKNOWN", "reason": "分析器资源不足"}
    except Exception as exc:
        report = {"status": "INTERNAL_ERROR", "reason": f"{type(exc).__name__}: {exc}"}

    try:
        if ns.json == "-":
            print(dump_json(report))
        elif not paths_checked:
            # No file writes before resolving every input, including report paths.
            print(render(report), file=sys.stderr)
        else:
            if ns.json:
                Path(ns.json).write_text(dump_json(report) + "\n", encoding="utf-8")
            print(render(report))
    except OSError as exc:
        print(f"INVALID_INPUT  {exc}", file=sys.stderr)
        return EXIT["INVALID_INPUT"]
    return EXIT[report["status"]]
