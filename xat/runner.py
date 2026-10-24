"""Python 与 CLI 共用的本地执行入口。"""
from dataclasses import dataclass
import os
import math
from pathlib import Path
import sys
import time
import traceback
import unittest

from xat._discovery import collect_files, discover
from xat._result import StructuredResult
from xat.log import configure_logging
from xat._console import print_summary, issue_detail
from xat._http_log import configure_http_logging
from xat.result import CaseRunState, ErrorInfo, RunResult


@dataclass
class RunRequest:
    paths: list[str] | tuple[str, ...] | str | os.PathLike
    concurrent: int = 1
    pattern: str = "test*.py"
    verbose: bool = False
    log_level: str = "INFO"
    log_style: str = "standard"
    color: str = "auto"
    json_report: str | os.PathLike | None = None
    http_log: str = "full"
    parallel_scope: str = "case"
    case_timeout: float = 300.0


def _execute_files(files, options, report=None, stream=None, *, case_id=None, suite=None, progress=None):
    report = report if report is not None else RunResult(files=[str(f) for f in files])
    stream = sys.stderr if stream is None else stream
    started = time.perf_counter()
    collector = None
    try:
        suite = collect_files(files, case_id=case_id) if suite is None else suite
        if case_id is not None:
            matches = [test for test in suite if test.id() == case_id]
            if len(matches) != 1:
                raise ValueError(f"测试方法已变化或不存在：{case_id}")
            suite = unittest.TestSuite(matches)
        report.counts["collected"] = suite.countTestCases()
        if not report.counts["collected"]:
            print("未发现测试用例", file=stream)
            return report

        if progress is not None:
            progress.start_task(report, next(iter(suite)) if case_id is not None else None)

        fixture_sources = {}
        for test in suite:
            source = getattr(test, "_xat_source_file", "")
            fixture_sources[type(test).__module__] = source
            fixture_sources[type(test).__module__ + "." + type(test).__qualname__] = source

        def result_factory(*args, **kwargs):
            nonlocal collector
            collector = StructuredResult(*args, report=report, **kwargs)
            collector.fixture_sources = fixture_sources
            collector.progress = progress
            collector.case_timeout = options.case_timeout
            collector.defer_end = progress is not None and progress.mode == "case"
            return collector

        # unittest 生命周期保持原样；suite 不再打印局部计数或重复错误。
        collector = result_factory(unittest.runner._WritelnDecorator(stream), True,
                                   2 if options.verbose else 1)
        collector.startTestRun()
        try:
            suite(collector)
        finally:
            collector.stopTestRun()
    except KeyboardInterrupt:
        report.exit_code = 130
        report.complete = False
        report.issues.append(ErrorInfo("interrupted", "运行已中断", CaseRunState.SYSTEM_ERROR, scope="run"))
        print("运行已中断", file=stream)
    finally:
        if collector is not None:
            collector.update_counts()
        report.duration = time.perf_counter() - started
        report.refresh_result()
        if progress is not None:
            progress.finish_task(report)
    return report


def run(options, *, stream=None):
    """执行并返回 RunResult。请求错误也有结果；不调用 sys.exit。"""
    if not isinstance(options, RunRequest):
        raise TypeError("run 需要 RunRequest")
    stream = sys.stderr if stream is None else stream
    report = RunResult()
    started = time.perf_counter()
    report_allowed = options.json_report is not None
    try:
        try:
            if report_allowed:
                try:
                    report_path = Path(options.json_report).resolve()
                except (TypeError, ValueError, OSError):
                    report_allowed = False
                    raise ValueError("无效的 JSON 报告路径") from None
                if report_path.suffix == ".py":
                    report_allowed = False
                    raise ValueError("JSON 报告不能覆盖 Python 源码")
            if type(options.concurrent) is not int or options.concurrent < 1:
                raise ValueError("并发数必须是正整数")
            if not isinstance(options.pattern, str) or not options.paths:
                raise ValueError("需要非空输入路径和字符串发现模式")
            if (type(options.case_timeout) not in (int, float) or not math.isfinite(options.case_timeout)
                    or options.case_timeout <= 0):
                raise ValueError("case_timeout 必须是有限的正数（秒）")
            if options.parallel_scope not in ("case", "file"):
                raise ValueError("parallel_scope 必须是 case 或 file")
            if options.http_log not in ("full", "summary", "off"):
                raise ValueError("http_log 必须是 full、summary 或 off")
            if options.log_level not in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):
                raise ValueError("无效的日志级别")
            if options.log_style not in ("standard", "simple") or options.color not in ("auto", "always", "never"):
                raise ValueError("无效的日志样式或颜色")
            files = discover(options.paths, options.pattern)
            report.files = [str(f) for f in files]
            if options.json_report is not None and Path(options.json_report).resolve() in files:
                # 不允许报告覆盖将被执行的测试源码。
                report_allowed = False
                raise ValueError("JSON 报告路径不能是输入测试文件")
        except (ValueError, TypeError, OSError, ImportError) as exc:
            report.exit_code = 2
            report.issues.append(ErrorInfo("invalid_input", str(exc), None, scope="run"))
            print(str(exc), file=stream)
        else:
            configure_http_logging(options.http_log)
            configure_logging(options.log_level, style=options.log_style, color=options.color)
            if files:
                from xat._parallel import run_parallel
                report = run_parallel(files, options, report=report, stream=stream)
            else:
                report = _execute_files(files, options, report=report, stream=stream)
    except KeyboardInterrupt:
        report.exit_code = 130
        report.complete = False
        report.issues.append(ErrorInfo("interrupted", "运行已中断", CaseRunState.SYSTEM_ERROR, scope="run"))
        print("运行已中断", file=stream)
    except Exception as exc:
        report.complete = False
        report.issues.append(ErrorInfo("runner_error", str(exc),
                                      exception_type=type(exc).__name__, traceback=traceback.format_exc(), scope="run"))
        issue_detail(stream, report.issues[-1])
    report.duration = time.perf_counter() - started
    report.refresh_result()
    if report_allowed:
        try:
            report.write_json(options.json_report)
        except (OSError, ValueError, TypeError) as exc:
            report.issues.append(ErrorInfo("report_write_error", str(exc), scope="run",
                                          exception_type=type(exc).__name__, traceback=traceback.format_exc()))
            report.refresh_result()
            issue_detail(stream, report.issues[-1])
    print_summary(report, stream, options=options)
    return report
