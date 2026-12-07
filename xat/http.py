"""通用 HTTP 请求与可扩展客户端；保持 requests 语义，4xx/5xx 原样返回。"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import time
from typing import Any, Protocol

import requests

from xat.http_capture import HttpExchange


def request(
    method: str,
    url: str,
    *,
    params=None,
    json=None,
    data=None,
    headers=None,
    timeout=10,
    allow_redirects: bool = False,
    session: requests.Session | None = None,
    **kwargs,
) -> requests.Response:
    """发送 HTTP 请求并返回原生 requests.Response；网络异常原样抛出，4xx/5xx 原样返回。"""
    if json is not None and data is not None:
        raise ValueError("json 与 data 只能二选一")
    send = requests.request if session is None else session.request
    exchange = None
    try:
        exchange = HttpExchange(
            method,
            url,
            params=params,
            headers=headers,
            json_body=json,
            data=data,
            files=kwargs.get("files"),
        )
    except Exception:
        pass
    started = time.perf_counter()
    try:
        response = send(
            method,
            url,
            params=params,
            json=json,
            data=data,
            headers=headers,
            timeout=timeout,
            allow_redirects=allow_redirects,
            **kwargs,
        )
    except Exception as exc:
        if exchange is not None:
            try:
                exchange.error(exc, time.perf_counter() - started)
            except Exception:
                pass
        raise
    if exchange is not None:
        try:
            exchange.response(response, time.perf_counter() - started, stream=kwargs.get("stream", False))
        except Exception:
            pass
    return response


@dataclass
class HttpRequest:
    """一次 HTTP 请求的参数描述。"""

    method: str
    url: str
    params: Any = None
    json: Any = None
    data: Any = None
    headers: dict[str, Any] | None = None
    timeout: Any = 10
    allow_redirects: bool = False
    options: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)


class HttpResponse:
    """惰性响应视图；不提前解析 JSON，不消费流，不改写业务报文。"""

    def __init__(self, native_response: requests.Response, request: HttpRequest):
        self.native_response = native_response
        self.request = request
        self.metadata = dict(request.metadata)

    @property
    def status_code(self) -> int:
        return self.native_response.status_code

    @property
    def headers(self):
        return self.native_response.headers

    @property
    def content(self) -> bytes:
        return self.native_response.content

    @property
    def text(self) -> str:
        return self.native_response.text

    @property
    def elapsed(self):
        return self.native_response.elapsed

    @property
    def url(self) -> str:
        return self.native_response.url

    @property
    def encoding(self):
        return self.native_response.encoding

    @encoding.setter
    def encoding(self, value) -> None:
        self.native_response.encoding = value

    def json(self, **kwargs):
        return self.native_response.json(**kwargs)

    def raise_for_status(self) -> None:
        self.native_response.raise_for_status()

    def iter_content(self, *args, **kwargs):
        return self.native_response.iter_content(*args, **kwargs)

    def iter_lines(self, *args, **kwargs):
        return self.native_response.iter_lines(*args, **kwargs)

    def close(self) -> None:
        self.native_response.close()

    def __enter__(self) -> "HttpResponse":
        return self

    def __exit__(self, *args) -> None:
        self.close()

    def __bool__(self) -> bool:
        return bool(self.native_response)


class HttpTransport(Protocol):
    """单次 HTTP 请求传输抽象边界。"""

    def send(self, request: HttpRequest) -> HttpResponse: ...


class RequestsTransport:
    def __init__(self, session: requests.Session | None = None):
        self._owns_session = session is None
        self.session = requests.Session() if session is None else session
        self._closed = False

    def send(self, spec: HttpRequest) -> HttpResponse:
        if self._closed:
            raise RuntimeError("HTTP transport 已关闭")
        reserved = {
            "method",
            "url",
            "params",
            "json",
            "data",
            "headers",
            "timeout",
            "allow_redirects",
            "session",
        }
        if reserved.intersection(spec.options):
            raise ValueError("options 不可重复指定请求字段或 session")
        native = request(
            spec.method,
            spec.url,
            params=spec.params,
            json=spec.json,
            data=spec.data,
            headers=spec.headers,
            timeout=spec.timeout,
            allow_redirects=spec.allow_redirects,
            session=self.session,
            **spec.options,
        )
        return HttpResponse(native, spec)

    def clear_cookies(self) -> None:
        self.session.cookies.clear()

    def close(self) -> None:
        if not self._closed and self._owns_session:
            self.session.close()
        self._closed = True


class HttpClient:
    """可扩展 HTTP 客户端：支持 base_url、连接复用、请求预处理与响应包装。"""

    def __init__(
        self,
        *,
        base_url: str = "",
        headers: dict[str, Any] | None = None,
        timeout: Any = 10,
        session: requests.Session | None = None,
        transport: HttpTransport | None = None,
    ):
        if session is not None and transport is not None:
            raise ValueError("session 与 transport 只能指定一个")
        self.base_url = base_url.rstrip("/")
        self.default_headers = dict(headers) if headers else {}
        self.default_timeout = timeout
        self._owns_transport = transport is None
        self.transport: Any = RequestsTransport(session) if transport is None else transport
        self._closed = False

    def _resolve_url(self, url: str) -> str:
        if not self.base_url or url.startswith(("http://", "https://")):
            return url
        return f"{self.base_url}/{url.lstrip('/')}"

    def prepare_request(self, request: HttpRequest) -> HttpRequest:
        """业务扩展钩子：补充鉴权、签名或追踪元数据。"""
        return request

    def wrap_response(self, response: HttpResponse) -> Any:
        """业务扩展钩子：包装响应视图或附加元数据。"""
        return response

    def send(self, spec: HttpRequest) -> Any:
        if self._closed:
            raise RuntimeError("HTTP client 已关闭")
        if not isinstance(spec, HttpRequest):
            raise TypeError("send 需要 HttpRequest")
        merged_headers = {**self.default_headers, **(spec.headers or {})} if (self.default_headers or spec.headers) else None
        spec = replace(
            spec,
            url=self._resolve_url(spec.url),
            headers=merged_headers,
            options=dict(spec.options),
            metadata=dict(spec.metadata),
        )
        prepared = self.prepare_request(spec)
        if not isinstance(prepared, HttpRequest):
            raise TypeError("prepare_request 必须返回 HttpRequest")
        response = self.transport.send(prepared)
        try:
            return self.wrap_response(response)
        except BaseException as exc:
            try:
                response.close()
            except Exception as close_error:
                exc.add_note(f"关闭响应时另有异常：{close_error}")
            raise

    def request(
        self,
        method: str,
        url: str,
        *,
        params=None,
        json=None,
        data=None,
        headers=None,
        timeout=None,
        allow_redirects: bool = False,
        metadata: dict[str, Any] | None = None,
        **kwargs,
    ) -> Any:
        effective_timeout = self.default_timeout if timeout is None else timeout
        return self.send(
            HttpRequest(
                method=method,
                url=url,
                params=params,
                json=json,
                data=data,
                headers=headers,
                timeout=effective_timeout,
                allow_redirects=allow_redirects,
                options=kwargs,
                metadata={} if metadata is None else metadata,
            )
        )

    def get(self, url: str, **kwargs) -> Any:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs) -> Any:
        return self.request("POST", url, **kwargs)

    def put(self, url: str, **kwargs) -> Any:
        return self.request("PUT", url, **kwargs)

    def patch(self, url: str, **kwargs) -> Any:
        return self.request("PATCH", url, **kwargs)

    def delete(self, url: str, **kwargs) -> Any:
        return self.request("DELETE", url, **kwargs)

    def clear_cookies(self) -> None:
        if hasattr(self.transport, "clear_cookies"):
            self.transport.clear_cookies()

    def close(self) -> None:
        if not self._closed and self._owns_transport and hasattr(self.transport, "close"):
            self.transport.close()
        self._closed = True

    def __enter__(self) -> "HttpClient":
        if self._closed:
            raise RuntimeError("HTTP client 已关闭")
        return self

    def __exit__(self, *args) -> None:
        self.close()
