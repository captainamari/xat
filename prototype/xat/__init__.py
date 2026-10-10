"""xat：通用化自动化测试框架内核原型。"""
from . import config, hooks
from .case import TestCase
from .client import Auth, Bearer, Endpoint, HttpTransport, Parsed, Request, RawResponse, Response, Service, Transport
from .context import Call, Ctx, current
from .data import Data
from .errors import CleanupError, ConfigError, ExpectationError, HookError, TransportError, XatError
from .redact import add_sensitive_headers, add_sensitive_keys
from .retrying import retry

__all__ = [
    "config", "hooks", "retry", "TestCase", "Auth", "Bearer", "Endpoint", "HttpTransport", "Parsed", "Request",
    "RawResponse", "Response", "Service", "Transport", "Call", "Ctx", "current", "Data",
    "CleanupError", "ConfigError", "ExpectationError", "HookError", "TransportError", "XatError",
    "add_sensitive_headers", "add_sensitive_keys",
]
