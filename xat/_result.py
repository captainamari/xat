"""通过 unittest 结果回调收集事实，不替换 TestCase.run 或清理流程。"""
import time
import unittest

import requests

from xat.result import CaseResult, CaseStatus, ErrorInfo
from xat._console import case_context, case_start, case_end


class StructuredResult(unittest.TextTestResult):
    def __init__(self, *args, report, **kwargs):
        super().__init__(*args, **kwargs)
        self._verbose = self.showAll
        self.showAll = self.dots = False
        self._context_token = None
        self.report = report
        self._active = None
        self._case = None
        self._started = 0.0

    def startTest(self, test):
        super().startTest(test)
        self._active = test
        self._started = time.perf_counter()
        if not hasattr(test, "_xat_import_path"):
            self._case = CaseResult(test.id(), CaseStatus.INTERRUPTED,
                                    getattr(test, "_xat_source_file", ""))
            self.report.cases.append(self._case)
            self._context_token = case_context.set((self._case.case_id, self._case.case_run_id))
            case_start(self.stream, self._case, test.shortDescription() if self._verbose else None)

    def stopTest(self, test):
        try:
            if self._case is not None:
                self._case.duration = time.perf_counter() - self._started
                case_end(self.stream, self._case)
        finally:
            if self._context_token is not None:
                case_context.reset(self._context_token)
                self._context_token = None
            self._active = self._case = None
            super().stopTest(test)

    def _event(self, test, status, code, message="", err=None):
        is_case = self._case is not None and (test is self._active or
                  getattr(test, "test_case", None) is self._active)
        source = getattr(self._active if is_case else test, "_xat_source_file", "")
        scope = "case" if test is self._active else "subtest" if is_case else "fixture"
        if hasattr(test, "_xat_import_path"):
            scope, source, code = "import", test._xat_import_path, "import_error"
        elif not is_case and status == CaseStatus.ERROR:
            code = "fixture_error"
        elif err and status == CaseStatus.ERROR:
            if isinstance(err[1], requests.Timeout):
                code = "http_timeout"
            elif isinstance(err[1], requests.ConnectionError):
                code = "connection_error"
            elif isinstance(err[1], requests.RequestException):
                code = "request_error"
        info = ErrorInfo(code, str(err[1]) if err else message, status,
                         f"{err[0].__module__}.{err[0].__qualname__}" if err else "",
                         self._exc_info_to_string(err, test) if err else "",
                         test.id(), scope, source)
        if is_case:
            self._case.issues.append(info)
            rank = {CaseStatus.INTERRUPTED: -1, CaseStatus.PASSED: 0, CaseStatus.SKIPPED: 1,
                    CaseStatus.EXPECTED_FAILURE: 2, CaseStatus.UNEXPECTED_SUCCESS: 3,
                    CaseStatus.FAILED: 4, CaseStatus.ERROR: 5}
            if rank[status] > rank[self._case.status]:
                self._case.status = status
        else:
            self.report.issues.append(info)

    def addSuccess(self, test):
        super().addSuccess(test)
        if self._case is not None and not self._case.issues:
            self._case.status = CaseStatus.PASSED

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self._event(test, CaseStatus.FAILED, "assertion_failed", err=err)

    def addError(self, test, err):
        super().addError(test, err)
        self._event(test, CaseStatus.ERROR, "script_error", err=err)

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self._event(test, CaseStatus.SKIPPED, "skipped", message=reason)

    def addExpectedFailure(self, test, err):
        super().addExpectedFailure(test, err)
        self._event(test, CaseStatus.EXPECTED_FAILURE, "expected_failure", err=err)

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        self._event(test, CaseStatus.UNEXPECTED_SUCCESS, "unexpected_success")

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err:
            failure = issubclass(err[0], test.failureException)
            self._event(subtest, CaseStatus.FAILED if failure else CaseStatus.ERROR,
                        "assertion_failed" if failure else "script_error", err=err)

    def update_counts(self):
        self.report.counts.update(
            tests=self.testsRun, failures=len(self.failures), errors=len(self.errors),
            skipped=len(self.skipped), expected_failures=len(self.expectedFailures),
            unexpected_successes=len(self.unexpectedSuccesses))
