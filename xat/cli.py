"""极简 xatrun 命令行入口：6 个高频短参数 + 透传任意原生 pytest 参数。"""
from __future__ import annotations

import argparse
import math
import pytest


def _parse_workers(value: str) -> str:
    if value in ("auto", "logical"):
        return value
    try:
        num = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("并发数必须是正整数、0、auto 或 logical") from exc
    if num < 0:
        raise argparse.ArgumentTypeError("并发数不能为负数")
    return str(num)


def _parse_timeout(value: str) -> str:
    try:
        sec = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("超时秒数必须是正数") from exc
    if not math.isfinite(sec) or sec <= 0:
        raise argparse.ArgumentTypeError("超时秒数必须是有限的正数")
    return value


def build_pytest_args(argv: list[str] | None = None) -> list[str]:
    """将极简 xatrun 参数翻译为标准 pytest 参数列表，未识别参数原样透传。"""
    parser = argparse.ArgumentParser(
        prog="xatrun",
        description="xat 契约与 HTTP 业务测试极简运行器（底层由 pytest 驱动，支持透传任意 pytest 参数）",
    )
    parser.add_argument("-n", "--workers", type=_parse_workers, default=None, help="并发进程数（如 4 / auto，默认串行）")
    parser.add_argument("-k", dest="keyword", default=None, help="按用例名或 playbook_id 布尔表达式过滤")
    parser.add_argument("-m", dest="marker", default=None, help="按 @case_meta 标签布尔表达式过滤（如 'smoke and not slow'）")
    parser.add_argument("-t", "--timeout", type=_parse_timeout, default=None, help="单用例超时秒数（映射到 pytest-timeout）")
    parser.add_argument("-o", "--out", default=None, help="结构化 JSON 报告输出路径")
    parser.add_argument(
        "--http",
        choices=("full", "brief", "off"),
        default=None,
        help="控制台 HTTP 日志档位（默认 brief）",
    )

    args, passthrough = parser.parse_known_args(argv)
    pytest_args: list[str] = []

    if args.workers is not None and args.workers not in ("0", "1"):
        pytest_args.extend(["-n", args.workers])
    if args.keyword is not None:
        pytest_args.extend(["-k", args.keyword])
    if args.marker is not None:
        pytest_args.extend(["-m", args.marker])
    if args.timeout is not None:
        pytest_args.extend(["--timeout", args.timeout])
    if args.out is not None:
        pytest_args.extend(["--xat-out", args.out])
    if args.http is not None:
        pytest_args.extend(["--xat-http", args.http])

    pytest_args.extend(passthrough)
    return pytest_args


def main(argv: list[str] | None = None) -> int:
    pytest_args = build_pytest_args(argv)
    return int(pytest.main(pytest_args))


if __name__ == "__main__":
    raise SystemExit(main())
