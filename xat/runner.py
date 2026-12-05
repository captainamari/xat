"""Python 与 CLI 共用的本地执行入口。"""
from dataclasses import dataclass, replace
import logging
import math
import os
from pathlib import Path
import sys
import time
import traceback
import unittest

from xat._console import issue_detail, print_summary
from xat._discovery import collect_files, discover
import xat._http_log as _http_log_mod
from xat._http_log import (
    _compose_redactor,
    _export_redactor_spec,
    configure_http_logging,
    configure_http_redactor,
    default_redactor,
)
from xat._result import StructuredResult
from xat.junit import write_junit_xml
import xat.log as _log_mod
from xat.log import configure_logging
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
    junit_xml: str | os.PathLike | None = None
    redact_http: bool = False
    keyword: str | None = None
    tags: list[str] | tuple[str, ...] = ()


def _execute_files(files, options, report=None, stream=None, *, case_id=None, suite=None, progress=None):
    report = report if report is not None else RunResult(files=[str(f) for f in files])
    stream = sys.stderr if stream is None else stream
    started = time.perf_counter()
    collector = None
    try:
        suite = (collect_files(files, case_id=case_id, keyword=options.keyword, tags=options.tags)
                 if suite is None else suite)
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

        # 保持 unittest 原生生命周期，由 StructuredResult 统一收集和输出执行事件。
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
    junit_allowed = options.junit_xml is not None
    report_path = None
    junit_path = None

    xat_logger = logging.getLogger("xat")
    saved_logging = (
        xat_logger.handlers[:],
        xat_logger.level,
        xat_logger.propagate,
        _log_mod._console_handler,
        _http_log_mod._mode,
        _http_log_mod._redactor,
    )
    reconfigured = False
    added_handler = None
    effective_options = options
    try:
        try:
            try:
                if report_allowed:
                    try:
                        report_path = Path(options.json_report).resolve()
                    except (TypeError, ValueError, OSError):
                        report_allowed = False
                        raise ValueError("无效的 JSON 报告路径") from None
                    if report_path.is_dir():
                        report_allowed = False
                        raise ValueError("JSON 报告路径不能是目录")
                    if report_path.suffix == ".py":
                        report_allowed = False
                        raise ValueError("JSON 报告不能覆盖 Python 源码")
                if junit_allowed:
                    try:
                        junit_path = Path(options.junit_xml).resolve()
                    except (TypeError, ValueError, OSError):
                        junit_allowed = False
                        raise ValueError("无效的 JUnit XML 报告路径") from None
                    if junit_path.is_dir():
                        junit_allowed = False
                        raise ValueError("JUnit XML 报告路径不能是目录")
                    if junit_path.suffix == ".py":
                        junit_allowed = False
                        raise ValueError("JUnit XML 报告不能覆盖 Python 源码")
                if report_allowed and junit_allowed and report_path == junit_path:
                    report_allowed = False
                    junit_allowed = False
                    raise ValueError("JSON 报告与 JUnit XML 报告路径不能相同")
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
                if type(options.redact_http) is not bool:
                    raise ValueError("redact_http 必须是布尔值")
                if options.keyword is not None and not isinstance(options.keyword, str):
                    raise ValueError("keyword 必须是字符串或 None")
                if not isinstance(options.tags, (list, tuple)) or any(
                        not isinstance(t, str) or not t.strip() for t in options.tags):
                    raise ValueError("tags 必须是非空字符串列表或元组")
                normalized_tags = tuple(dict.fromkeys(t.strip() for t in options.tags))
                if options.log_level not in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):
                    raise ValueError("无效的日志级别")
                if options.log_style not in ("standard", "simple") or options.color not in ("auto", "always", "never"):
                    raise ValueError("无效的日志样式或颜色")
                files = discover(options.paths, options.pattern)
                report.files = [str(f) for f in files]
                if report_path is not None and report_path in files:
                    # 不允许报告覆盖将被执行的测试源码。
                    report_allowed = False
                    raise ValueError("JSON 报告路径不能是输入测试文件")
                if junit_path is not None and junit_path in files:
                    junit_allowed = False
                    raise ValueError("JUnit XML 报告路径不能是输入测试文件")
                effective_options = replace(options, tags=normalized_tags)
            except (ValueError, TypeError, OSError, ImportError) as exc:
                report.exit_code = 2
                report.issues.append(ErrorInfo("invalid_input", str(exc), None, scope="run"))
                print(str(exc), file=stream)
            else:
                prev_redactor = _http_log_mod._redactor
                redactor_spec = ""
                configure_http_logging(effective_options.http_log)
                if prev_redactor is not None and prev_redactor is not default_redactor:
                    exported = _export_redactor_spec(prev_redactor)
                    if exported:
                        redactor_spec = exported
                    else:
                        print("警告：自定义 HTTP 脱敏器无法跨 worker 进程导入，请在模块顶层定义或在测试代码内配置",
                              file=stream)
                    if effective_options.redact_http:
                        configure_http_redactor(_compose_redactor(prev_redactor))
                else:
                    configure_http_redactor(default_redactor if effective_options.redact_http else None)
                configure_logging(effective_options.log_level, stream=stream,
                                  style=effective_options.log_style, color=effective_options.color)
                reconfigured = True
                added_handler = _log_mod._console_handler
                if files:
                    from xat._parallel import run_parallel
                    report = run_parallel(files, effective_options, report=report, stream=stream,
                                          redactor_spec=redactor_spec)
                else:
                    report = _execute_files(files, effective_options, report=report, stream=stream)
        except KeyboardInterrupt:
            report.exit_code = 130
            report.complete = False
            report.issues.append(ErrorInfo("interrupted", "运行已中断", CaseRunState.SYSTEM_ERROR, scope="run"))
            print("运行已中断", file=stream)
        except Exception as exc:
            report.complete = False
            report.issues.append(ErrorInfo("runner_error", str(exc),
                                           exception_type=type(exc).__name__, traceback=traceback.format_exc(),
                                           scope="run"))
            issue_detail(stream, report.issues[-1])
        report.duration = time.perf_counter() - started
        report.refresh_result()
        junit_written = False
        if junit_allowed:
            try:
                write_junit_xml(report, options.junit_xml)
                junit_written = True
            except (OSError, ValueError, TypeError) as exc:
                report.issues.append(ErrorInfo("junit_write_error", str(exc), scope="run",
                                               exception_type=type(exc).__name__, traceback=traceback.format_exc()))
                report.refresh_result()
                issue_detail(stream, report.issues[-1])
        if report_allowed:
            try:
                report.write_json(options.json_report)
            except (OSError, ValueError, TypeError) as exc:
                report.issues.append(ErrorInfo("report_write_error", str(exc), scope="run",
                                               exception_type=type(exc).__name__, traceback=traceback.format_exc()))
                report.refresh_result()
                issue_detail(stream, report.issues[-1])
                if junit_written:
                    try:
                        write_junit_xml(report, options.junit_xml)
                    except (OSError, ValueError, TypeError):
                        pass
        print_summary(report, stream, options=effective_options)
        return report
    finally:
        if reconfigured:
            handlers, level, propagate, prev_console, prev_http_mode, prev_http_redactor = saved_logging
            if added_handler is not None and added_handler is not prev_console:
                xat_logger.removeHandler(added_handler)
                added_handler.close()
            xat_logger.handlers[:] = handlers
            xat_logger.setLevel(level)
            xat_logger.propagate = propagate
            _log_mod._console_handler = prev_console
            _http_log_mod._mode = prev_http_mode
            _http_log_mod._redactor = prev_http_redactor
