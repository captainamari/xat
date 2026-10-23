"""xatrun <目录或 Python 文件>，发现与执行交给 unittest。"""
import argparse
import fnmatch
import hashlib
import importlib
import importlib.util
import os
from pathlib import Path
import sys
import unittest

from xat.case import is_case_class
from xat.log import configure_logging


def test_files(target, pattern):
    """按规范化绝对路径去重；目录链接也可遍历，但不会循环。"""
    if target.is_file():
        yield target
        return
    seen_dirs, seen_files = set(), set()

    def fail(error):
        raise error

    for folder, dirs, files in os.walk(target, followlinks=True, onerror=fail):
        directory = Path(folder).resolve()
        if directory in seen_dirs:
            dirs[:] = []
            continue
        seen_dirs.add(directory)
        dirs.sort()
        for name in sorted(files):
            if name == "__init__.py" or not name.endswith(".py") or not fnmatch.fnmatchcase(name, pattern):
                continue
            path = (directory / name).resolve()
            if path not in seen_files:
                seen_files.add(path)
                yield path


def load_module(path):
    # 正常 Python 包沿用包名，保留相对导入和模块 fixture。
    top = path.parent
    while (top / "__init__.py").is_file():
        top = top.parent
    if top != path.parent:
        if str(top) not in sys.path:
            sys.path.insert(0, str(top))
        name = ".".join(path.relative_to(top).with_suffix("").parts)
        module = importlib.import_module(name)
        if Path(module.__file__).resolve() != path:
            raise ImportError("模块名冲突，请为业务包使用唯一名称：%s" % path)
        return module
    # 普通目录无需 __init__.py；不同目录的同名文件使用不同模块名。
    name = "_xat_" + hashlib.sha256(str(path).encode()).hexdigest()
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


def discover(paths, pattern="test*.py"):
    """先验证全部入口，再跨入口按实际文件路径去重；不导入测试模块。"""
    if isinstance(paths, (str, os.PathLike)):
        paths = [paths]
    targets = [Path(path).resolve() for path in paths]
    for target in targets:
        if not target.exists():
            raise ValueError("路径不存在：%s" % target)
        if target.is_file():
            if target.suffix != ".py" or target.name == "__init__.py":
                raise ValueError("请指定测试目录或 Python 测试文件：%s" % target)
        elif not target.is_dir():
            raise ValueError("请指定普通文件或目录：%s" % target)
    files, seen = [], set()
    for target in targets:
        for file in test_files(target, pattern):
            file = file.resolve()
            if file not in seen:
                seen.add(file)
                files.append(file)
    return files


def collect(path, pattern="test*.py"):
    return collect_files(discover(path, pattern))


def collect_files(files):
    suite = unittest.TestSuite()
    loader = unittest.TestLoader()
    loader.testMethodPrefix = "test_"
    for file in files:
        try:
            module = load_module(file)
            seen_classes = set()
            for value in vars(module).values():
                if (is_case_class(value)
                        and value.__module__ == module.__name__
                        and value not in seen_classes):
                    seen_classes.add(value)
                    # 只选 test_*；不触发 unittest 对 runTest 的回退。
                    suite.addTests(value(name) for name in loader.getTestCaseNames(value))
        except (Exception, SystemExit) as exc:
            # 让导入错误进入原生结果，显示路径，并继续收集其他文件。
            def failed_import(error=exc):
                raise error
            suite.addTest(unittest.FunctionTestCase(failed_import,
                                                    description="加载失败：%s" % file))
    return suite


def positive_int(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("并发数必须是正整数")
    return number


def main(argv=None):
    parser = argparse.ArgumentParser(prog="xatrun", description="HTTP 业务测试运行器")
    parser.add_argument("paths", nargs="+", help="一个或多个测试目录或 .py 文件")
    parser.add_argument("-c", "--concurrent", type=positive_int, default=1,
                        help="同时执行的文件数，默认 1；文件内的用例仍串行执行")
    parser.add_argument("-p", "--pattern", default="test*.py", help="目录发现模式，默认 test*.py")
    parser.add_argument("-v", "--verbose", action="store_true", help="逐项显示用例名称")
    parser.add_argument("--log-level", default="INFO",
                     choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
                     help="xat 日志级别，默认 INFO；-v 仅控制用例结果详细度")
    parser.add_argument("--log-style", default="standard", choices=["standard", "simple"],
                     help="日志格式，默认 standard")
    parser.add_argument("--color", default="auto", choices=["auto", "always", "never"],
                     help="日志颜色，默认 auto；重定向时自动使用纯文本")
    args = parser.parse_args(argv)
    configure_logging(args.log_level, style=args.log_style, color=args.color)
    try:
        files = discover(args.paths, args.pattern)
    except (ValueError, OSError, ImportError) as exc:
        parser.error(str(exc))
    try:
        if args.concurrent > 1 and files:
            from xat._parallel import run_parallel
            return run_parallel(files, args.concurrent, args.verbose,
                                args.log_level, args.log_style, args.color)
        suite = collect_files(files)
        if suite.countTestCases() == 0:
            print("未发现测试用例：%s" % ", ".join(args.paths), file=sys.stderr)
            return 3
        result = unittest.TextTestRunner(verbosity=2 if args.verbose else 1).run(suite)
        # 保留原生 fixture、subTest、清理失败和 unexpectedSuccess 语义。
        return 0 if result.wasSuccessful() else 1
    except KeyboardInterrupt:
        print("运行已中断", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
