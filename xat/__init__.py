"""轻量业务接口测试框架。"""
from xat.http import request
from xat.case import BaseCase, CaseContext, is_case_class
from xat.log import configure_logging, get_logger, logger
from xat.cache import memoize
from xat.json_view import JsonView

__all__ = ["request", "BaseCase", "CaseContext", "is_case_class",
           "configure_logging", "get_logger", "logger", "memoize", "JsonView"]
