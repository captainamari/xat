"""xat run <目录或 Python 文件>，发现与执行交给 unittest。"""
import argparse
from pathlib import Path
import sys
import unittest


def collect(path, pattern="test*.py"):
    target = Path(path).resolve()
    if not target.exists():
        raise ValueError("路径不存在：%s" % path)
    if target.is_file():
        if target.suffix != ".py" or target.name == "__init__.py":
            raise ValueError("请指定测试目录或 Python 测试文件")
        start, pattern = target.parent, target.name
    elif target.is_dir():
        start = target
    else:
        raise ValueError("请指定普通文件或目录")
    # 包内相对导入保持有效；不自己实现 Python 模块加载器。
    top = start
    while (top / "__init__.py").is_file():
        top = top.parent
    return unittest.TestLoader().discover(str(start), pattern=pattern,
                                         top_level_dir=str(top))


def main(argv=None):
    parser = argparse.ArgumentParser(prog="xat", description="最小 HTTP 业务测试运行器")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="运行一个目录或文件中的 unittest 用例")
    run.add_argument("path", help="测试目录或 .py 文件")
    run.add_argument("-p", "--pattern", default="test*.py", help="目录发现模式，默认 test*.py")
    run.add_argument("-v", "--verbose", action="store_true", help="逐项显示用例名称")
    args = parser.parse_args(argv)
    try:
        suite = collect(args.path, args.pattern)
    except (ValueError, OSError, ImportError) as exc:
        parser.error(str(exc))
    if suite.countTestCases() == 0:
        print("未发现测试用例：%s" % args.path, file=sys.stderr)
        return 3
    result = unittest.TextTestRunner(verbosity=2 if args.verbose else 1).run(suite)
    # 直接使用 unittest 结果，包含 fixture、subTest、清理失败和 unexpectedSuccess。
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
