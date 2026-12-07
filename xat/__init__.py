"""xat 0.8.0：基于 pytest 底座的轻量 HTTP 与契约业务测试框架。

PYTEST_DONT_REWRITE
"""
from xat.contract import (
    OMIT,
    ContractError,
    ContractProvider,
    JsonTemplateProvider,
    RequestContractError,
    ResponseContractError,
    validate_pydantic,
)
from xat.http import HttpClient, HttpRequest, HttpResponse, HttpTransport, RequestsTransport, request
from xat.http_capture import configure_http_logging, configure_http_redactor, get_current_exchanges
from xat.junit import to_junit_xml, write_junit_xml
from xat.log import configure_logging, get_logger, logger
from xat.meta import case_meta, extract_case_meta
from xat.result import CaseResult, CaseRunState, ErrorInfo, RunResult
from xat.runner import RunRequest, run
from xat.wait import WaitTimeoutError, async_wait_until, wait_until

__all__ = [
    "OMIT",
    "ContractError",
    "RequestContractError",
    "ResponseContractError",
    "ContractProvider",
    "JsonTemplateProvider",
    "validate_pydantic",
    "request",
    "HttpRequest",
    "HttpResponse",
    "HttpClient",
    "HttpTransport",
    "RequestsTransport",
    "configure_http_logging",
    "configure_http_redactor",
    "get_current_exchanges",
    "configure_logging",
    "get_logger",
    "logger",
    "case_meta",
    "extract_case_meta",
    "wait_until",
    "async_wait_until",
    "WaitTimeoutError",
    "CaseRunState",
    "ErrorInfo",
    "CaseResult",
    "RunResult",
    "RunRequest",
    "run",
    "to_junit_xml",
    "write_junit_xml",
]
