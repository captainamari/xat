"""轻量业务接口测试框架。"""
from xat.http import request, HttpRequest, HttpResponse, HttpClient, HttpTransport, RequestsTransport
from xat.case import BaseCase, CaseContext, is_case_class
from xat.log import configure_logging, get_logger, logger
from xat.cache import memoize
from xat.json_view import JsonView

__all__ = ["request", "BaseCase", "CaseContext", "is_case_class",
           "configure_logging", "get_logger", "logger", "memoize", "JsonView"]

from xat.result import CaseStatus, RunStatus, ErrorInfo, CaseResult, RunResult
from xat.runner import RunRequest, run

__all__ += ["HttpRequest", "HttpResponse", "HttpClient", "HttpTransport", "RequestsTransport",
            "CaseStatus", "RunStatus", "ErrorInfo", "CaseResult", "RunResult", "RunRequest", "run"]

from xat._http_log import configure_http_logging
__all__ += ["configure_http_logging"]
