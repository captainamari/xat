"""通用 HTTP 请求；业务协议由调用方构造和断言。"""
import requests
import time

from xat._http_log import HttpExchange


def request(method, url, *, params=None, json=None, data=None, headers=None,
             timeout=10, allow_redirects=False, session=None, **kwargs):
    """返回 requests.Response；网络异常原样抛出，HTTP 4xx/5xx 原样返回。

    默认超时 10 秒、不跟随重定向，不增加自动重试或共享 cookie。
    params/json/data/headers 保持 requests 语义；json 与 data 不可同时指定。
    auth、files、verify、cert 等参数通过 kwargs 直接交给 requests。
    如需复用连接或登录 cookie，传入自己创建并负责关闭的 requests.Session。
    """
    if json is not None and data is not None:
        raise ValueError("json 与 data 只能二选一")
    send = requests.request if session is None else session.request
    exchange = None
    try:
        exchange = HttpExchange(method, url, params=params, headers=headers, json_body=json,
                                data=data, files=kwargs.get("files"))
    except Exception:
        pass  # 日志准备不能改变请求参数校验或请求结果。
    started = time.perf_counter()
    try:
        response = send(method, url, params=params, json=json, data=data,
                        headers=headers, timeout=timeout,
                        allow_redirects=allow_redirects, **kwargs)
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


# 下面是可选的对象接口；上面的 request 保持 0.4.0 的参数、响应及异常语义。
from dataclasses import dataclass, field, replace
from typing import Any, Protocol


@dataclass
class HttpRequest:
    """一次本地 HTTP 调用的参数；不是远程引擎的序列化协议。"""
    method: str
    url: str
    params: Any = None
    json: Any = None
    data: Any = None
    headers: dict | None = None
    timeout: Any = 10
    allow_redirects: bool = False
    options: dict = field(default_factory=dict)
    metadata: dict = field(default_factory=dict)


class HttpResponse:
    """惰性响应视图；不提前解析 JSON、不读取流、不改变业务报文。"""
    def __init__(self, native_response, request):
        self.native_response = native_response
        self.request = request
        self.metadata = dict(request.metadata)

    @property
    def status_code(self):
        return self.native_response.status_code

    @property
    def headers(self):
        return self.native_response.headers

    @property
    def content(self):
        return self.native_response.content

    @property
    def text(self):
        return self.native_response.text

    @property
    def elapsed(self):
        return self.native_response.elapsed

    @property
    def url(self):
        return self.native_response.url

    @property
    def encoding(self):
        return self.native_response.encoding

    @encoding.setter
    def encoding(self, value):
        self.native_response.encoding = value

    def json(self, **kwargs):
        return self.native_response.json(**kwargs)

    def raise_for_status(self):
        return self.native_response.raise_for_status()

    def iter_content(self, *args, **kwargs):
        return self.native_response.iter_content(*args, **kwargs)

    def iter_lines(self, *args, **kwargs):
        return self.native_response.iter_lines(*args, **kwargs)

    def close(self):
        self.native_response.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def __bool__(self):
        return bool(self.native_response)


class HttpTransport(Protocol):
    """代发单次 HTTP 请求的边界；不负责执行 Python 用例。"""
    def send(self, request: HttpRequest) -> HttpResponse: ...


class RequestsTransport:
    def __init__(self, session=None):
        self._owns_session = session is None
        self.session = requests.Session() if session is None else session
        self._closed = False

    def send(self, spec):
        if self._closed:
            raise RuntimeError("HTTP transport 已关闭")
        reserved = {"method", "url", "params", "json", "data", "headers", "timeout",
                    "allow_redirects", "session"}
        if reserved.intersection(spec.options):
            raise ValueError("options 不可重复指定请求字段或 session")
        native = request(spec.method, spec.url, params=spec.params, json=spec.json, data=spec.data,
                         headers=spec.headers, timeout=spec.timeout,
                         allow_redirects=spec.allow_redirects, session=self.session, **spec.options)
        return HttpResponse(native, spec)

    def close(self):
        if not self._closed and self._owns_session:
            self.session.close()
        self._closed = True


class HttpClient:
    """显式拥有会话的可扩展客户端；外部 session/transport 的生命周期属于调用者。"""
    def __init__(self, *, session=None, transport=None):
        if session is not None and transport is not None:
            raise ValueError("session 与 transport 只能指定一个")
        self._owns_transport = transport is None
        self.transport = RequestsTransport(session) if transport is None else transport
        self._closed = False

    def prepare_request(self, request):
        """业务扩展：设置认证、签名或追踪元数据；返回 HttpRequest。"""
        return request

    def wrap_response(self, response):
        """业务扩展：增加响应视图或元数据；不应默认判定业务成功。"""
        return response

    def send(self, spec):
        if self._closed:
            raise RuntimeError("HTTP client 已关闭")
        if not isinstance(spec, HttpRequest):
            raise TypeError("send 需要 HttpRequest")
        # 仅隔离顶层配置；请求体、文件流等按 requests 语义传递，不做深拷贝。
        spec = replace(spec, headers=dict(spec.headers) if spec.headers is not None else None,
                       options=dict(spec.options), metadata=dict(spec.metadata))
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

    def request(self, method, url, *, params=None, json=None, data=None, headers=None,
                timeout=10, allow_redirects=False, metadata=None, **kwargs):
        return self.send(HttpRequest(method, url, params, json, data, headers, timeout,
                                     allow_redirects, kwargs, {} if metadata is None else metadata))

    def close(self):
        if not self._closed and self._owns_transport:
            self.transport.close()
        self._closed = True

    def __enter__(self):
        if self._closed:
            raise RuntimeError("HTTP client 已关闭")
        return self

    def __exit__(self, *args):
        self.close()
