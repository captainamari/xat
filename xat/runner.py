"""Python 编程运行入口：基于 pytest.main() 执行并直接返回 RunResult。"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
import os
from pathlib import Path
import time

import pytest

from xat.result import CaseRunState, ErrorInfo, RunResult


@dataclass
class RunRequest:
    paths: list[str | os.PathLike] | tuple[str | os.PathLike, ...] | str | os.PathLike = ()
    workers: int | str | None = None  # None/1 表示串行；>=2 或 "auto" 启用 pytest-xdist
    keyword: str | None = None
    marker: str | None = None
    timeout: float | None = None
    json_report: str | os.PathLike | None = None
    junit_xml: str | os.PathLike | None = None
    http_log: str = "brief"  # full | brief | off
    log_level: str = "INFO"
    extra_args: list[str] = field(default_factory=list)


class _ResultCapturePlugin:
    def __init__(self) -> None:
        self.result: RunResult | None = None

    def pytest_sessionfinish(self, session: pytest.Session, exitstatus: int | pytest.ExitCode) -> None:
        if not hasattr(session.config, "workerinput"):
            self.result = getattr(session.config, "_xat_result", None)


def _validate_request(options: RunRequest) -> list[str]:
    if not isinstance(options, RunRequest):
        raise TypeError("run 需要 RunRequest")

    if options.http_log not in ("full", "brief", "off"):
        raise ValueError("http_log 必须是 full、brief 或 off")
    if options.log_level not in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):
        raise ValueError("无效的 log_level")
    if options.timeout is not None:
        if type(options.timeout) not in (int, float) or not math.isfinite(options.timeout) or options.timeout <= 0:
            raise ValueError("timeout 必须是有限的正数（秒）")
    if options.workers is not None:
        if isinstance(options.workers, bool):
            raise ValueError("workers 不能是布尔值")
        if isinstance(options.workers, int):
            if options.workers < 0:
                raise ValueError("workers 不能为负数")
        elif options.workers not in ("auto", "logical"):
            raise ValueError("workers 必须是非负整数、'auto' 或 'logical'")

    args: list[str] = ["--xat-http", options.http_log, "--xat-log-level", options.log_level]
    if options.workers is not None and options.workers not in (0, 1):
        args.extend(["-n", str(options.workers)])
    if options.keyword:
        args.extend(["-k", options.keyword])
    if options.marker:
        args.extend(["-m", options.marker])
    if options.timeout is not None:
        args.extend(["--timeout", str(options.timeout)])
    if options.json_report is not None:
        args.extend(["--xat-out", str(options.json_report)])
    if options.junit_xml is not None:
        args.extend(["--xat-junit", str(options.junit_xml)])

    args.extend(options.extra_args)

    raw_paths = [options.paths] if isinstance(options.paths, (str, os.PathLike)) else list(options.paths)
    for raw in raw_paths:
        p = Path(raw)
        if not p.exists():
            raise ValueError(f"测试路径不存在：{p}")
        args.append(str(p))

    return args


def run(options: RunRequest) -> RunResult:
    """以 Python API 方式执行 pytest 测试并返回结构化 RunResult（不调用 sys.exit）。"""
    started = time.perf_counter()
    try:
        pytest_args = _validate_request(options)
    except (ValueError, TypeError) as exc:
        return RunResult(
            issues=[ErrorInfo("invalid_input", str(exc), state=None, phase="run", target="run")],
            complete=True,
            duration=time.perf_counter() - started,
            exit_code=int(pytest.ExitCode.USAGE_ERROR),
        )

    capture = _ResultCapturePlugin()
    exit_code = int(pytest.main(pytest_args, plugins=[capture]))
    if capture.result is not None:
        capture.result.exit_code = exit_code
        return capture.result

    # 发生 UsageError 等在 session 启动前即退出的情况
    return RunResult(
        issues=[
            ErrorInfo(
                code="runner_error",
                message=f"pytest 未启动测试会话，退出码={exit_code}",
                state=CaseRunState.SYSTEM_ERROR if exit_code not in (0, 4, 5) else None,
                phase="run",
                target="run",
            )
        ],
        complete=exit_code in (0, 4, 5),
        duration=time.perf_counter() - started,
        exit_code=exit_code,
    )
