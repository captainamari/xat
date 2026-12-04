"""轻量业务接口与契约测试框架。"""
from xat.http import request, HttpRequest, HttpResponse, HttpClient, HttpTransport, RequestsTransport
from xat.case import BaseCase, CaseContext, case_meta, get_case_meta, is_case_class
from xat.log import configure_logging, get_logger, logger
from xat.cache import memoize
from xat.json_view import JsonView
from xat.contract import OMIT, ContractError, ContractProvider, JsonTemplateProvider
from xat.wait import wait_until
from xat.junit import to_junit_xml, write_junit_xml

__all__ = [
    "request", "BaseCase", "CaseContext", "case_meta", "get_case_meta", "is_case_class",
    "configure_logging", "get_logger", "logger", "memoize", "JsonView",
    "OMIT", "ContractError", "ContractProvider", "JsonTemplateProvider",
    "wait_until", "to_junit_xml", "write_junit_xml",
]

from xat.result import CaseRunState, ErrorInfo, CaseResult, RunResult
from xat.runner import RunRequest, run

__all__ += ["HttpRequest", "HttpResponse", "HttpClient", "HttpTransport", "RequestsTransport",
            "CaseRunState", "ErrorInfo", "CaseResult", "RunResult", "RunRequest", "run"]

from xat._http_log import configure_http_logging, configure_http_redactor, default_redactor
__all__ += ["configure_http_logging", "configure_http_redactor", "default_redactor"]
