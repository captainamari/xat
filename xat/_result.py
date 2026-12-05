"""只收集 unittest 执行事实；不推断 HTTP 或业务报文是否成功。"""
from collections import deque
import sys
import time
import traceback
import unittest

from xat.case import get_case_meta
from xat.result import CaseResult, CaseRunState, ErrorInfo
from xat._console import case_context, case_start, case_end, event, issue_detail
from xat._http_log import _MAX_EXCHANGES_PER_CASE, case_exchange_hook, case_exchanges


class StructuredResult(unittest.TextTestResult):
    def __init__(self, *args, report, **kwargs):
        super().__init__(*args, **kwargs)
        self._verbose = self.showAll
        self.showAll = self.dots = False
        self._context_token = None
        self._exchanges_token = None
        self._exchange_hook_token = None
        self._active_exchanges = None
        self.report = report
        self._active = self._case = None
        self._started = 0.0
        self._phase = None
        self.defer_end = False
        self.case_timeout = 300

    def _on_exchange(self):
        if self._case is not None and self._active_exchanges is not None:
            self._case.http_exchanges = list(self._active_exchanges)
            self._publish("exchange")

    def startTest(self, test):
        super().startTest(test)
        self._active = test
        self._started = time.perf_counter()
        if not hasattr(test, "_xat_import_path"):
            self._case = CaseResult(test.id(), CaseRunState.SYSTEM_ERROR,
                                    getattr(test, "_xat_source_file", ""), execution="interrupted",
                                    meta=get_case_meta(test))
            if hasattr(test, "_xat_run_id"):
                self._case.case_run_id = test._xat_run_id
            self.report.cases.append(self._case)
            self._context_token = case_context.set((self._case.case_id, self._case.case_run_id))
            self._active_exchanges = deque(maxlen=_MAX_EXCHANGES_PER_CASE)
            self._exchanges_token = case_exchanges.set(self._active_exchanges)
            hook = self._on_exchange if getattr(self, "progress", None) is not None else None
            self._exchange_hook_token = case_exchange_hook.set(hook)
            test._xat_result = self
            self._phase = None
            self._publish("start")
            case_start(self.stream, self._case, test.shortDescription(), self.case_timeout)

    def stopTest(self, test):
        try:
            if self._case is not None:
                if isinstance(sys.exc_info()[1], KeyboardInterrupt):
                    self._case.state = CaseRunState.SYSTEM_ERROR
                    self._case.execution = "interrupted"
                self._case.duration = time.perf_counter() - self._started
                if self._active_exchanges and (
                    self._case.state not in (None, CaseRunState.SUCCESS)
                    or self._case.duration > self.case_timeout
                ):
                    self._case.http_exchanges = list(self._active_exchanges)
                else:
                    self._case.http_exchanges = []
                if self._active_exchanges and getattr(self, "progress", None) is not None:
                    self.progress.record_exchanges(self._case.case_id, list(self._active_exchanges))
                self._publish("stop")
                if not self.defer_end and self._case.duration <= self.case_timeout:
                    case_end(self.stream, self._case)
        finally:
            test._xat_result = None
            if self._exchange_hook_token is not None:
                case_exchange_hook.reset(self._exchange_hook_token)
                self._exchange_hook_token = None
            if self._exchanges_token is not None:
                case_exchanges.reset(self._exchanges_token)
                self._exchanges_token = None
            self._active_exchanges = None
            if self._context_token is not None:
                case_context.reset(self._context_token)
                self._context_token = None
            self._active = self._case = None
            super().stopTest(test)

    def _event(self, test, state, code, event, message="", err=None):
        is_case = self._case is not None and (test is self._active or
                  getattr(test, "test_case", None) is self._active)
        source = getattr(self._active if is_case else test, "_xat_source_file", "")
        # unittest fixture holders 不携带文件属性，由执行器补齐。
        if not source:
            source = next((path for name, path in getattr(self, "fixture_sources", {}).items()
                           if f"({name})" in test.id()), "")
        if not source and len(self.report.files) == 1:
            source = self.report.files[0]
        scope = "case" if test is self._active else "subtest" if is_case else "fixture"
        if hasattr(test, "_xat_import_path"):
            scope, source, code = "import", test._xat_import_path, "import_error"
        elif not is_case and event == "error":
            code = "fixture_error"
        info = ErrorInfo(code, str(err[1]) if err else message, state,
                         f"{err[0].__module__}.{err[0].__qualname__}" if err else "",
                         "".join(traceback.format_exception(*err)) if err else "",
                         test.id(), scope, source, event)
        if is_case:
            self._case.issues.append(info)
            failures = [i.state for i in self._case.issues if i.state is not None and i.state != CaseRunState.SUCCESS]
            if failures:
                # 同一方法有多个失败时保留全部事实，主结果取更严重的执行错误。
                rank = {CaseRunState.ASSERT_ERROR: 1, CaseRunState.SCRIPT_ERROR: 2,
                        CaseRunState.TIMEOUT_ERROR: 3, CaseRunState.SYSTEM_ERROR: 4}
                self._case.state = max(failures, key=rank.get)
                self._case.execution = "completed"
            else:
                self._case.state = None
                self._case.execution = "expected_failure" if event == "expected_failure" else "skipped"
        else:
            self.report.issues.append(info)
        self._publish("event")
        issue_detail(self.stream, info, case=self._case if is_case else None,
                     phase=("TEST" if event in ("expected_failure", "unexpected_success") else self._phase) if is_case else None)

    def addSuccess(self, test):
        super().addSuccess(test)
        if self._case is not None and not self._case.issues:
            self._case.state = CaseRunState.SUCCESS
            self._case.execution = "completed"

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self._event(test, CaseRunState.ASSERT_ERROR, "assertion_failed", "failure", err=err)

    @staticmethod
    def _error_state(err):
        # HTTP/业务抛出的 TimeoutError 属于脚本异常；执行时限由父进程判断。
        return CaseRunState.SCRIPT_ERROR

    def addError(self, test, err):
        super().addError(test, err)
        self._event(test, self._error_state(err), "script_error", "error", err=err)

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self._event(test, None, "skipped", "skip", message=reason)

    def addExpectedFailure(self, test, err):
        super().addExpectedFailure(test, err)
        self._event(test, None, "expected_failure", "expected_failure", err=err)

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        self._event(test, CaseRunState.ASSERT_ERROR, "unexpected_success", "unexpected_success",
                    message="用例声明 expectedFailure，但实际未失败")

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err:
            failure = issubclass(err[0], test.failureException)
            self._event(subtest, CaseRunState.ASSERT_ERROR if failure else self._error_state(err),
                        "assertion_failed" if failure else "script_error", "failure" if failure else "error", err=err)

    def phase_start(self, phase):
        self._phase = phase
        event(self.stream, f'[{phase}] 开始 | run_id={self._case.case_run_id}')

    def phase_end(self, phase, outcome):
        event(self.stream, f'[{phase}] {outcome} | run_id={self._case.case_run_id}')

    def _exc_info_to_string(self, err, test):
        # unittest 默认实现会原地裁剪 traceback；在父类记录 failure/error 前
        # 就使用完整格式化，避免阶段包装导致业务帧被一起删掉。
        return ''.join(traceback.format_exception(*err))

    def printErrors(self):
        # _event 已在所属方法/fixture 内打印全部详情，禁止 suite 收尾重复输出。
        pass

    def _publish(self, phase):
        if getattr(self, "progress", None) is not None:
            self.progress.update(self, phase)

    def update_counts(self):
        self.report.counts.update(tests=len(self.report.cases), failures=len(self.failures), errors=len(self.errors),
                                 skipped=len(self.skipped), expected_failures=len(self.expectedFailures),
                                 unexpected_successes=len(self.unexpectedSuccesses))
