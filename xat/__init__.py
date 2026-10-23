"""轻量业务接口测试框架。"""
from xat.apicall import api_call
from xat.case import XBaseCase, XCaseContext, check_is_case
from xat.log import configure_logging, get_logger, x_log
from xat.util.decorator import memoize, memorize

__all__ = ["api_call", "XBaseCase", "XCaseContext", "check_is_case",
           "configure_logging", "get_logger", "x_log", "memoize", "memorize"]
