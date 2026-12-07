"""HTTP 诊断抓包与日志：基于 ContextVar 捕获当前用例请求现场（默认原样记录，不脱敏）。"""
from __future__ import annotations

from collections import deque
from collections.abc import Callable, Mapping
from contextvars import ContextVar
import json
import logging
import math
from typing import Any
from uuid import uuid4

from xat.log import get_logger

_mode: str = "brief"
_redactor: Callable[[dict[str, Any]], dict[str, Any]] | None = None
_log = get_logger("http")

MAX_EXCHANGES_PER_CASE = 20
MAX_EXCHANGE_TEXT = 4096

case_context: ContextVar[tuple[str, str] | None] = ContextVar("xat_case_context", default=None)
case_exchanges: ContextVar[deque[dict[str, Any]] | None] = ContextVar("xat_case_exchanges", default=None)


def configure_http_logging(mode: str = "brief") -> None:
    """设置控制台 HTTP 日志档位：brief（默认摘要）/ full（含报文）/ off（关闭日志，仍保留失败抓包）。"""
    global _mode
    if mode not in ("full", "brief", "off"):
        raise ValueError("http_log 必须是 full、brief 或 off")
    _mode = mode


def get_http_logging_mode() -> str:
    return _mode


def configure_http_redactor(redactor: Callable[[dict[str, Any]], dict[str, Any]] | None = None) -> None:
    """可选 HTTP 现场处理钩子；默认 None（内部使用原样记录），按需传入自定义函数过滤敏感字段。"""
    global _redactor
    if redactor is not None and not callable(redactor):
        raise TypeError("redactor 必须是可调用对象或 None")
    _redactor = redactor


def get_current_exchanges() -> list[dict[str, Any]]:
    """返回当前用例已捕获的 HTTP 交互快照列表。"""
    bucket = case_exchanges.get()
    return list(bucket) if bucket is not None else []


def has_pending_exchange() -> bool:
    """判断当前用例是否存在尚未返回的在途 HTTP 请求（用于区分网络挂起超时与脚本死循环超时）。"""
    bucket = case_exchanges.get()
    if not bucket:
        return False
    return any(bool(item.get("pending")) for item in bucket)


def _normalize(value: Any, depth: int = 0) -> Any:
    if depth > 20:
        return "<嵌套过深，未展开>"
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, (bytes, bytearray)):
        try:
            return bytes(value).decode("utf-8")
        except UnicodeDecodeError:
            return f"<二进制 {len(value)} bytes>"
    if isinstance(value, (list, tuple)):
        return [_normalize(v, depth + 1) for v in value]
    if isinstance(value, Mapping):
        return {
            str(k) if isinstance(k, (str, int, float, bool)) else "<非文本键>": _normalize(v, depth + 1)
            for k, v in value.items()
        }
    return f"<{type(value).__name__}: 未展开>"


def _truncate(value: Any, limit: int = MAX_EXCHANGE_TEXT) -> Any:
    if isinstance(value, str) and len(value) > limit:
        return value[:limit] + f"...<截断，共 {len(value)} 字符>"
    if isinstance(value, list):
        return [_truncate(item, limit) for item in value[:50]]
    if isinstance(value, dict):
        return {k: _truncate(v, limit) for k, v in value.items()}
    return value


def _prepare_entry(entry: dict[str, Any]) -> dict[str, Any]:
    data = _normalize(entry)
    if _redactor is not None:
        data = _normalize(_redactor(data))
    return _truncate(data)


def _record_exchange(entry: dict[str, Any], *, target: dict[str, Any] | None = None) -> dict[str, Any] | None:
    bucket = case_exchanges.get()
    if bucket is None:
        return None
    prepared = _prepare_entry(entry)
    if target is not None:
        target.clear()
        target.update(prepared)
        return target
    bucket.append(prepared)
    return prepared


def _emit(level: int, message: str, payload: dict[str, Any] | None = None) -> None:
    try:
        if payload is not None:
            safe = _prepare_entry(payload)
            message += "\n" + json.dumps(safe, ensure_ascii=False, indent=2, allow_nan=False)
        _log.log(level, message)
    except Exception:
        pass


class HttpExchange:
    """单次 HTTP 请求诊断记录器，不消费流式响应体，不改变正常请求异常语义。"""

    def __init__(self, method: str, url: str, *, params, headers, json_body, data, files):
        self.mode = _mode
        self.request_id = uuid4().hex[:12]
        self._req_snapshot: dict[str, Any] = {
            "http_id": self.request_id,
            "method": method,
            "url": url,
            "params": params,
            "headers": dict(headers) if isinstance(headers, Mapping) else (headers or {}),
            "request_body": json_body if json_body is not None else data,
        }
        if files is not None:
            self._req_snapshot["files"] = _normalize(files)

        self._entry: dict[str, Any] | None = None
        if case_exchanges.get() is not None:
            try:
                self._entry = _record_exchange({**self._req_snapshot, "pending": True})
            except Exception:
                self._entry = None

        context = case_context.get()
        self.label = f"http_id={self.request_id}"
        if context:
            self.label += f" | case={context[0]}"

        if self.mode == "off" or not _log.isEnabledFor(logging.INFO):
            return
        payload = self._req_snapshot if self.mode == "full" else None
        _emit(logging.INFO, f"[HTTP REQ] {method} {url} | {self.label}", payload)

    @staticmethod
    def _extract_response_body(response, stream: bool) -> Any:
        if stream:
            return "<stream=True: 响应体未读取>"
        raw = response.content
        try:
            return json.loads(raw)
        except (ValueError, UnicodeError):
            try:
                return raw.decode(response.encoding or "utf-8")
            except (UnicodeError, LookupError):
                return f"<二进制 {len(raw)} bytes>"

    def response(self, response, duration: float, stream: bool = False) -> None:
        need_body = self.mode == "full" or case_exchanges.get() is not None
        body: Any = None
        body_failed = False
        if need_body:
            try:
                body = self._extract_response_body(response, stream)
            except Exception:
                body_failed = True

        if case_exchanges.get() is not None:
            try:
                _record_exchange(
                    {
                        **self._req_snapshot,
                        "status_code": response.status_code,
                        "response_url": response.url,
                        "response_headers": dict(response.headers),
                        "response_body": "<无法读取响应体>" if body_failed else body,
                        "duration": round(duration, 6),
                    },
                    target=self._entry,
                )
            except Exception:
                pass

        if self.mode == "off" or not _log.isEnabledFor(logging.INFO):
            return
        payload = None
        if self.mode == "full" and not body_failed:
            payload = {
                "status_code": response.status_code,
                "url": response.url,
                "headers": dict(response.headers),
                "body": body,
            }
        _emit(logging.INFO, f"[HTTP RES] {response.status_code} ({duration:.3f}s) | {self.label}", payload)

    def error(self, error: BaseException, duration: float) -> None:
        error_text = f"{type(error).__name__}: {error}"
        if case_exchanges.get() is not None:
            try:
                _record_exchange(
                    {
                        **self._req_snapshot,
                        "error": error_text,
                        "duration": round(duration, 6),
                    },
                    target=self._entry,
                )
            except Exception:
                pass

        if self.mode != "off":
            _emit(logging.ERROR, f"[HTTP ERR] {error_text} ({duration:.3f}s) | {self.label}")
