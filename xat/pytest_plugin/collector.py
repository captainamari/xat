"""新五态异常归因器与单进程 / pytest-xdist 跨进程结果聚合器。"""
from __future__ import annotations

from collections import deque
from dataclasses import asdict
import time
import traceback as tb_mod
from typing import Any
from uuid import uuid4

import pytest
import requests

from xat.contract import RequestContractError, ResponseContractError
from xat.http_capture import (
    MAX_EXCHANGES_PER_CASE,
    case_context,
    case_exchanges,
    get_current_exchanges,
    has_pending_exchange,
)
from xat.junit import write_junit_xml
from xat.meta import extract_case_meta
from xat.result import CaseResult, CaseRunState, ErrorInfo, RunResult
from xat.wait import WaitTimeoutError

_HTTPX_TIMEOUT_NAMES = frozenset({
    "TimeoutException",
    "ConnectTimeout",
    "ReadTimeout",
    "WriteTimeout",
    "PoolTimeout",
})
_HTTPX_CONNECT_NAMES = frozenset({
    "ConnectError",
    "NetworkError",
    "ProxyError",
    "RemoteProtocolError",
    "CloseError",
    "ReadError",
    "WriteError",
    "TransportError",
})


def _is_pytest_timeout(exc_type: type[BaseException], exc_val: BaseException) -> bool:
    if issubclass(exc_type, pytest.fail.Exception):
        msg = str(exc_val)
        return "from pytest-timeout." in msg and msg.startswith("Timeout (>")
    return False


def _classify_httpx_exception(exc_type: type[BaseException]) -> tuple[CaseRunState, str] | None:
    """按 MRO 名称识别可选依赖 httpx 的网络与超时异常，不强依赖导入 httpx。"""
    for cls in exc_type.__mro__:
        mod = getattr(cls, "__module__", "") or ""
        if not mod.startswith("httpx"):
            continue
        if cls.__name__ in _HTTPX_TIMEOUT_NAMES:
            return CaseRunState.CONNECT_ERROR, "http_timeout"
        if cls.__name__ in _HTTPX_CONNECT_NAMES:
            return CaseRunState.CONNECT_ERROR, "connection_error"
    return None


def classify_exception(
    exc_type: type[BaseException],
    exc_val: BaseException,
    *,
    phase: str = "call",
    has_pending_http: bool = False,
) -> tuple[CaseRunState, str]:
    """按责任归属将异常分类为新五态枚举与细分子码。"""
    # 1. 多异常组（例如 cleanup 多个回调均失败）：按最高严重度归因
    if isinstance(exc_val, BaseExceptionGroup):
        ranked = [
            classify_exception(type(sub), sub, phase=phase, has_pending_http=has_pending_http)
            for sub in exc_val.exceptions
        ]
        if ranked:
            return max(ranked, key=lambda pair: pair[0])

    # 2. pytest-timeout 用例总超时：若卡在在途 HTTP 请求上归 CONNECT_ERROR，否则归 SCRIPT_ERROR
    if _is_pytest_timeout(exc_type, exc_val):
        if has_pending_http:
            return CaseRunState.CONNECT_ERROR, "http_hang_timeout"
        return CaseRunState.SCRIPT_ERROR, "script_timeout"

    # 3. 断言失败、响应契约校验失败、wait_until 业务未收敛 → ASSERT_ERROR
    if issubclass(exc_type, WaitTimeoutError):
        return CaseRunState.ASSERT_ERROR, "wait_timeout"
    if issubclass(exc_type, ResponseContractError):
        return CaseRunState.ASSERT_ERROR, "response_contract_error"
    if issubclass(exc_type, (AssertionError, pytest.fail.Exception)):
        return CaseRunState.ASSERT_ERROR, "assertion_failed"

    # 4. 网络连接、SSL/代理与 HTTP 请求超时 → CONNECT_ERROR
    if issubclass(exc_type, requests.exceptions.SSLError):
        return CaseRunState.CONNECT_ERROR, "ssl_error"
    if issubclass(exc_type, requests.exceptions.Timeout):
        return CaseRunState.CONNECT_ERROR, "http_timeout"
    if issubclass(exc_type, (requests.exceptions.ProxyError, requests.exceptions.ConnectionError)):
        return CaseRunState.CONNECT_ERROR, "connection_error"
    if issubclass(exc_type, TimeoutError):
        return CaseRunState.CONNECT_ERROR, "http_timeout"
    if issubclass(exc_type, ConnectionError):
        return CaseRunState.CONNECT_ERROR, "connection_error"

    httpx_match = _classify_httpx_exception(exc_type)
    if httpx_match is not None:
        return httpx_match

    # 5. 请求契约拼装非法 → SCRIPT_ERROR
    if issubclass(exc_type, RequestContractError):
        return CaseRunState.SCRIPT_ERROR, "request_contract_error"

    # 6. 其余脚本代码/Fixture 异常 → SCRIPT_ERROR
    return CaseRunState.SCRIPT_ERROR, "fixture_error" if phase in ("setup", "teardown") else "script_error"


def _extract_skip_reason(report: pytest.TestReport) -> str:
    if hasattr(report, "wasxfail"):
        return str(report.wasxfail) or "xfail"
    longrepr = report.longrepr
    if isinstance(longrepr, tuple) and len(longrepr) >= 3:
        return str(longrepr[2])
    return str(longrepr) if longrepr else "skipped"


def _serialize_issue(issue: ErrorInfo) -> dict[str, Any]:
    data = asdict(issue)
    data["state"] = issue.state.name if issue.state is not None else None
    return data


def _deserialize_issue(raw: dict[str, Any]) -> ErrorInfo:
    st = CaseRunState[raw["state"]] if raw.get("state") is not None else None
    return ErrorInfo(
        code=str(raw.get("code", "")),
        message=str(raw.get("message", "")),
        state=st,
        phase=str(raw.get("phase", "call")),
        exception_type=str(raw.get("exception_type", "")),
        traceback=str(raw.get("traceback", "")),
        target=str(raw.get("target", "")),
    )


class XatCollector:
    """pytest 会话内状态归因与报告聚合器（同时兼容单进程与 pytest-xdist 并发）。"""

    def __init__(self, config: pytest.Config) -> None:
        self.config = config
        self.is_worker = hasattr(config, "workerinput")
        self._started = time.perf_counter()
        self._cases_by_id: dict[str, CaseResult] = {}
        self.result = RunResult()

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_protocol(self, item: pytest.Item, nextitem: pytest.Item | None):
        run_id = str(uuid4())
        item._xat_run_id = run_id  # type: ignore[attr-defined]
        exchanges: deque[dict[str, Any]] = deque(maxlen=MAX_EXCHANGES_PER_CASE)
        ctx_token = case_context.set((item.nodeid, run_id))
        ex_token = case_exchanges.set(exchanges)
        try:
            yield
        finally:
            case_exchanges.reset(ex_token)
            case_context.reset(ctx_token)

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_makereport(self, item: pytest.Item, call: pytest.CallInfo[Any]):
        outcome = yield
        report: pytest.TestReport = outcome.get_result()
        meta = extract_case_meta(item)

        # 在 setup 阶段将 @case_meta 同步写入 user_properties，原生 --junitxml 可直接带出属性
        if call.when == "setup" and meta:
            existing_keys = {k for k, _ in report.user_properties}
            for key, value in sorted(meta.items()):
                if key not in existing_keys:
                    prop_val = ",".join(str(v) for v in value) if isinstance(value, (list, tuple)) else str(value)
                    report.user_properties.append((key, prop_val))

        phase_issue: ErrorInfo | None = None
        phase_execution = "completed"
        failed = False

        if report.failed:
            failed = True
            if call.excinfo is not None:
                exc_type = call.excinfo.type
                exc_val = call.excinfo.value
                state, code = classify_exception(
                    exc_type,
                    exc_val,
                    phase=call.when,
                    has_pending_http=has_pending_exchange(),
                )
                exc_name = f"{exc_type.__module__}.{exc_type.__qualname__}"
                tb_text = "".join(tb_mod.format_exception(exc_type, exc_val, call.excinfo.tb))
                phase_issue = ErrorInfo(
                    code=code,
                    message=str(exc_val),
                    state=state,
                    phase=call.when,
                    exception_type=exc_name,
                    traceback=tb_text,
                    target=item.nodeid,
                )
            else:
                # 例如 @pytest.mark.xfail(strict=True) 意外通过（XPASS strict）
                msg = str(report.longrepr) if report.longrepr else "XPASS(strict)"
                phase_issue = ErrorInfo(
                    code="xpass",
                    message=msg,
                    state=CaseRunState.ASSERT_ERROR,
                    phase=call.when,
                    exception_type="XPassStrict",
                    traceback="",
                    target=item.nodeid,
                )
        elif report.skipped:
            is_xfail = hasattr(report, "wasxfail")
            phase_execution = "xfail" if is_xfail else "skipped"
            phase_issue = ErrorInfo(
                code="xfail" if is_xfail else "skipped",
                message=_extract_skip_reason(report),
                state=None,
                phase=call.when,
                target=item.nodeid,
            )

        # 仅失败阶段携带完整 HTTP 抓包现场，通过阶段置空防报告膨胀
        captured = get_current_exchanges() if failed else []
        source_file = str(report.fspath) if getattr(report, "fspath", None) else (
            str(report.location[0]) if report.location else ""
        )

        # 挂载到 report.xat_phase：自动经由 TestReport._to_json() 跨越 pytest-xdist 传回 Controller，不污染 JUnit XML
        report.xat_phase = {  # type: ignore[attr-defined]
            "when": call.when,
            "outcome": report.outcome,
            "case_run_id": getattr(item, "_xat_run_id", ""),
            "source_file": source_file,
            "execution": phase_execution,
            "meta": meta,
            "issue": _serialize_issue(phase_issue) if phase_issue is not None else None,
            "http_exchanges": captured,
        }

    def _get_or_create_case(self, nodeid: str, source_file: str = "", case_run_id: str = "") -> CaseResult:
        case = self._cases_by_id.get(nodeid)
        if case is None:
            case = CaseResult(
                case_id=nodeid,
                state=CaseRunState.SUCCESS,
                source_file=source_file,
                case_run_id=case_run_id or str(uuid4()),
            )
            self._cases_by_id[nodeid] = case
            self.result.cases.append(case)
        else:
            if not case.source_file and source_file:
                case.source_file = source_file
            if case_run_id:
                case.case_run_id = case_run_id
        return case

    @staticmethod
    def _recompute_case_state(case: CaseResult) -> None:
        failure_states = [
            i.state for i in case.issues if i.state is not None and i.state != CaseRunState.SUCCESS
        ]
        if failure_states:
            case.state = max(failure_states)
            if case.state == CaseRunState.SYSTEM_ERROR and any(i.code == "worker_crash" for i in case.issues):
                case.execution = "interrupted"
            else:
                case.execution = "completed"
        elif any(i.code in ("skipped", "xfail") for i in case.issues):
            case.state = None
            case.execution = "xfail" if any(i.code == "xfail" for i in case.issues) else "skipped"
            case.http_exchanges = []
        else:
            case.state = CaseRunState.SUCCESS
            case.execution = "completed"
            case.http_exchanges = []

    @pytest.hookimpl(optionalhook=True)
    def pytest_handlecrashitem(self, crashitem: str, report: pytest.TestReport, sched: Any) -> None:
        if self.is_worker:
            return
        report.xat_crash = True  # type: ignore[attr-defined]

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        if self.is_worker:
            return

        if getattr(report, "xat_crash", False):
            self.result.complete = False
            source_file = str(report.location[0]) if report.location else ""
            case = self._get_or_create_case(report.nodeid, source_file=source_file)
            msg = str(report.longrepr) if report.longrepr else "worker 进程异常崩溃"
            case.issues.append(
                ErrorInfo(
                    code="worker_crash",
                    message=msg,
                    state=CaseRunState.SYSTEM_ERROR,
                    phase="call",
                    exception_type="WorkerCrash",
                    traceback=msg,
                    target=report.nodeid,
                )
            )
            self._recompute_case_state(case)
            return

        payload = getattr(report, "xat_phase", None)
        if not isinstance(payload, dict):
            return

        case = self._get_or_create_case(
            report.nodeid,
            source_file=payload.get("source_file", ""),
            case_run_id=payload.get("case_run_id", ""),
        )
        case.duration += float(getattr(report, "duration", 0.0) or 0.0)
        if payload.get("meta") and not case.meta:
            case.meta = dict(payload["meta"])

        raw_issue = payload.get("issue")
        if isinstance(raw_issue, dict):
            case.issues.append(_deserialize_issue(raw_issue))

        exchanges = payload.get("http_exchanges")
        if exchanges:
            case.http_exchanges = list(exchanges)

        self._recompute_case_state(case)

    def pytest_collectreport(self, report: pytest.CollectReport) -> None:
        if self.is_worker or not report.failed:
            return
        msg = str(report.longrepr) if report.longrepr else f"收集失败：{report.nodeid}"
        self.result.issues.append(
            ErrorInfo(
                code="collect_error",
                message=msg.splitlines()[-1] if msg else "收集失败",
                state=CaseRunState.SCRIPT_ERROR,
                phase="collect",
                exception_type="CollectError",
                traceback=msg,
                target=report.nodeid,
            )
        )

    def pytest_keyboard_interrupt(self, excinfo: pytest.ExceptionInfo[BaseException]) -> None:
        if self.is_worker:
            return
        self.result.complete = False
        self.result.issues.append(
            ErrorInfo(
                code="interrupted",
                message="运行已中断",
                state=CaseRunState.SYSTEM_ERROR,
                phase="run",
                exception_type="KeyboardInterrupt",
                target="run",
            )
        )

    def pytest_sessionfinish(self, session: pytest.Session, exitstatus: int | pytest.ExitCode) -> None:
        if self.is_worker:
            return
        self.result.duration = time.perf_counter() - self._started
        self.result.exit_code = int(exitstatus)
        self.result.recompute_counts()

        json_path = self.config.getoption("xat_out", default=None)
        if json_path:
            try:
                self.result.write_json(json_path)
            except (OSError, ValueError, TypeError) as exc:
                self.result.complete = False
                self.result.issues.append(
                    ErrorInfo(
                        code="report_write_error",
                        message=str(exc),
                        state=CaseRunState.SYSTEM_ERROR,
                        phase="run",
                        exception_type=type(exc).__name__,
                        traceback=tb_mod.format_exc(),
                        target=str(json_path),
                    )
                )
                self.result.exit_code = 1

        junit_path = self.config.getoption("xat_junit", default=None)
        if junit_path:
            try:
                write_junit_xml(self.result, junit_path)
            except (OSError, ValueError, TypeError) as exc:
                self.result.complete = False
                self.result.issues.append(
                    ErrorInfo(
                        code="junit_write_error",
                        message=str(exc),
                        state=CaseRunState.SYSTEM_ERROR,
                        phase="run",
                        exception_type=type(exc).__name__,
                        traceback=tb_mod.format_exc(),
                        target=str(junit_path),
                    )
                )
                self.result.exit_code = 1

        self.config._xat_result = self.result  # type: ignore[attr-defined]

    def pytest_terminal_summary(self, terminalreporter, exitstatus, config) -> None:
        if self.is_worker:
            return
        c = self.result.counts
        terminalreporter.write_sep("=", "xat 五态执行汇总")
        terminalreporter.write_line(
            f"Total: {c['total']} | "
            f"SUCCESS: {c['passed']} | "
            f"ASSERT_ERROR: {c['assert_error']} | "
            f"CONNECT_ERROR: {c['connect_error']} | "
            f"SCRIPT_ERROR: {c['script_error']} | "
            f"SYSTEM_ERROR: {c['system_error']} | "
            f"SKIP: {c['skipped']} | "
            f"Duration: {self.result.duration:.2f}s"
        )
        json_path = config.getoption("xat_out", default=None)
        if json_path:
            terminalreporter.write_line(f"JSON 报告: {json_path}")
