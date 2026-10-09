"""请求层：Service（一个被测服务一个类）、Endpoint（声明式接口）、Transport（可替换传输）、Response。

业务接入只需要：
  1. 继承 Service，设置 name（base_url 从配置取），按需覆盖 parse（解析业务信封）、prepare（签名等）、auth；
  2. 用 Endpoint 声明接口。
其余（trace、脱敏、超时、错误分类）由框架完成。非 HTTP 协议：实现 Transport 即可，上层不变。
"""
import copy
import json as _json
import os
import re
import secrets
import time
from collections import namedtuple
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Optional
from urllib.parse import quote, urlsplit

from . import config, hooks
from .context import Call, current
from .data import Data, wrap
from .errors import ConfigError, ExpectationError, TransportError
from .redact import redact_headers, redact_obj, summarize_body, truncate

Parsed = namedtuple("Parsed", "ok code message data")

_DEFAULT_PORTS = {"http": 80, "https": 443}


def _origin(url):
    """（协议, 主机, 端口）。注意：用 urlsplit 解析，不要用字符串前缀比较，
    否则 http://可信主机:端口@攻击者主机/ 这类含用户信息的地址会被误判为同源。"""
    u = urlsplit(url)
    scheme = u.scheme.lower()
    return scheme, (u.hostname or "").lower(), u.port or _DEFAULT_PORTS.get(scheme)


@dataclass
class Request:
    method: str
    url: str
    headers: dict = field(default_factory=dict)
    params: Optional[dict] = None
    json: object = None
    data: object = None
    timeout: float = 10.0


@dataclass
class RawResponse:
    status_code: int
    headers: dict
    body: bytes
    elapsed_ms: float


class Transport:
    """传输扩展点：send(Request) -> RawResponse；失败抛 TransportError。"""

    def send(self, req):
        raise NotImplementedError


# 连接层重试次数：只覆盖“连接建立失败”（DNS、建立连接、连接超时），请求尚未送达服务端，重试不会重复产生副作用。
# 默认 1：实测（Windows，目标端口无人监听）每次尝试约 2 秒，重试 3 次会让一次失败的请求耗时 8 秒；
# 目标不可达时，每个请求的失败耗时是 (1+重试次数) 倍。
CONNECT_RETRIES = 1


def _new_http_session():
    import requests
    from requests.adapters import HTTPAdapter
    session = requests.Session()
    adapter = HTTPAdapter(max_retries=CONNECT_RETRIES)   # requests 文档：仅 DNS 失败、建立连接、连接超时
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


class HttpTransport(Transport):
    """基于 requests 的 HTTP 传输。

    每次请求不同的数据在 Request 里；对目标服务这条“连接”的配置在这里（每个目标服务一份）：
      client_cert  客户端证书：证书文件路径，或 (证书路径, 私钥路径)
      verify       True（默认，校验服务端证书）、False，或 CA 文件路径
    未知的参数会在构造时抛 TypeError，不会被静默忽略。
    同一用例内的请求共用一个会话（复用连接、保持 cookie）；不同用例互不可见，用例结束时关闭。
    默认不跟随重定向（2026-10-09 决定）：3xx 响应原样返回，用例可直接断言 status_code 与 Location 头。
    """

    def __init__(self, client_cert=None, verify=True):
        self.client_cert = client_cert
        self.verify = verify

    def send(self, req):
        import requests
        session = current().scoped("http.session", _new_http_session)
        t0 = time.perf_counter()
        try:
            r = session.request(req.method, req.url, headers=req.headers, params=req.params,
                                json=req.json, data=req.data, timeout=req.timeout,
                                cert=self.client_cert, verify=self.verify, allow_redirects=False)
        except requests.Timeout as e:
            raise TransportError("请求超时（%ss）：%s" % (req.timeout, e), kind="timeout")
        except requests.exceptions.SSLError as e:
            raise TransportError("TLS 失败（证书校验或握手）：%s" % e, kind="tls")
        except requests.RequestException as e:
            raise TransportError("连接失败：%s" % e, kind="connect")
        return RawResponse(r.status_code, dict(r.headers), r.content, (time.perf_counter() - t0) * 1000)


_default_transport = HttpTransport()


class Auth:
    """鉴权扩展点：apply(request, ctx) 就地修改请求。"""

    def apply(self, req, ctx):
        raise NotImplementedError


class Bearer(Auth):
    """Bearer token；token 来自环境变量（不进配置文件与日志）。"""

    def __init__(self, token=None, env=None):
        self.token, self.env = token, env

    def apply(self, req, ctx):
        token = self.token or (os.environ.get(self.env) if self.env else None)
        if not token:
            raise ConfigError("缺少 Bearer token：请设置环境变量 %s" % self.env)
        req.headers["Authorization"] = "Bearer " + token


class Response:
    """命名向 requests 对齐：status_code、content、headers、elapsed、text、json()。
    文本固定按 UTF-8 解码（与业务端约定）；非 UTF-8 的服务请自行用 content 解码。
    """

    def __init__(self, service, request, raw, call):
        self.service, self.request, self.call = service, request, call
        self.status_code = raw.status_code
        self.headers = raw.headers
        self.content = raw.body
        self.elapsed_ms = raw.elapsed_ms
        self.elapsed = timedelta(milliseconds=raw.elapsed_ms)
        self.text = raw.body.decode("utf-8", errors="replace")
        self._json = None
        self._parsed = None

    def json(self, strict=True):
        """解析为 Data（点号访问）。strict=False 时无法解析返回 None。"""
        if self._json is None:
            try:
                self._json = _json.loads(self.text)
            except ValueError:
                if strict:
                    raise ExpectationError("响应不是合法 JSON\n" + self.describe())
                return None
        return wrap(self._json)

    @property
    def parsed(self):
        if self._parsed is None:
            self._parsed = self.service.parse(self)
        return self._parsed

    @property
    def ok(self):
        return self.parsed.ok

    @property
    def code(self):
        return self.parsed.code

    @property
    def message(self):
        return self.parsed.message

    @property
    def data(self):
        """业务数据。响应不成功时直接失败并附请求链，避免后面出现莫名的 None 错误。"""
        if not self.parsed.ok:
            raise ExpectationError("响应不成功：code=%s message=%s\n%s" % (
                self.parsed.code, self.parsed.message, self.describe()))
        return wrap(self.parsed.data)

    def expect_ok(self):
        if not self.ok:
            raise ExpectationError("期望成功，实际 code=%s message=%s\n%s" % (self.code, self.message, self.describe()))
        return self

    def expect_status(self, *codes):
        if self.status_code not in codes:
            raise ExpectationError("期望 HTTP 状态码 %s，实际 %s\n%s" % (list(codes), self.status_code, self.describe()))
        return self

    def expect_code(self, code):
        if self.code != code:
            raise ExpectationError("期望业务码 %r，实际 %r\n%s" % (code, self.code, self.describe()))
        return self

    def describe(self):
        c = self.call
        return "%s\n  request:  %s\n  response: %s" % (
            c.line(), _json.dumps(c.request, ensure_ascii=False), _json.dumps(c.response, ensure_ascii=False))

    def __repr__(self):
        return "<Response %s %s code=%s>" % (self.request.method, self.status_code, self.code)


class Service:
    name = None
    base_url = None
    timeout = 10.0
    auth = None
    transport = None
    trace_header = "traceparent"   # 设为 None 则不注入

    def __init__(self, **overrides):
        for k, v in overrides.items():
            setattr(self, k, v)

    def using(self, **overrides):
        """返回覆盖了属性的副本，如 orders.using(auth=None) 用于鉴权负向用例。"""
        c = copy.copy(self)
        for k, v in overrides.items():
            setattr(c, k, v)
        return c

    # ---- 可覆盖的扩展点 ----
    def prepare(self, req):
        """发送前处理（签名、公共头等）。返回 req 或 None。"""
        return req

    def parse(self, resp):
        """把响应解析为 Parsed(ok, code, message, data)。默认：2xx 为成功，data 为 JSON 体。"""
        ok = 200 <= resp.status_code < 300
        return Parsed(ok, resp.status_code, None if ok else truncate(resp.text, 200), resp.json(strict=False))

    # ---- 发请求 ----
    def _base(self):
        if self.base_url:
            return self.base_url.rstrip("/")
        if not self.name:
            raise ConfigError("Service 需要设置 name 或 base_url")
        return config.require(self.name + ".base_url").rstrip("/")

    def _resolve(self, path):
        """相对路径拼上 base_url；绝对 URL 原样使用。返回（url, 是否与 base_url 同源）。
        只有同源的请求才会附加本服务的鉴权，避免把凭证发给其他主机（例如响应里带回的第三方链接）。
        """
        if path.startswith(("http://", "https://")):
            try:
                base = self._base()
            except ConfigError:
                return path, False          # 没有配置 base_url：无法证明同源，不附加鉴权
            return path, _origin(path) == _origin(base)
        return self._base() + path, True

    def request(self, method, path, *, params=None, json=None, data=None, headers=None, timeout=None):
        ctx = current()
        url, same_origin = self._resolve(path)
        req = Request(method.upper(), url, dict(headers or {}), params, json, data,
                      timeout if timeout is not None else self.timeout)
        seq, span = ctx.next_seq(), secrets.token_hex(8)
        if self.trace_header:
            req.headers.setdefault(self.trace_header, "00-%s-%s-01" % (ctx.trace_id, span))
        if self.auth is not None and same_origin:
            self.auth.apply(req, ctx)
        req = self.prepare(req) or req
        hooks.emit("request_before", ctx, req)

        req_summary = {
            "headers": redact_headers(req.headers),
            "params": req.params,
            "body": truncate(_json.dumps(redact_obj(req.json), ensure_ascii=False)) if req.json is not None else None,
        }
        t0 = time.perf_counter()
        try:
            raw = (self.transport or _default_transport).send(req)
        except TransportError as e:
            call = Call(seq, span, req.method, req.url, None, (time.perf_counter() - t0) * 1000,
                        req_summary, None, error="%s: %s" % (e.kind, e))
            ctx.calls.append(call)
            hooks.emit("call_done", ctx, call)
            raise
        call = Call(seq, span, req.method, req.url, raw.status_code, raw.elapsed_ms, req_summary,
                    {"status_code": raw.status_code,
                     "body": summarize_body(raw.body.decode("utf-8", errors="replace"))})
        ctx.calls.append(call)
        hooks.emit("call_done", ctx, call)
        return Response(self, req, raw, call)


class Endpoint:
    """声明式接口：
        create = Endpoint("POST", "/orders")        # api.create(sku="A", qty=1)  -> JSON 体
        get    = Endpoint("GET", "/orders/{id}")    # api.get(id=1, verbose=1)    -> 路径参数 + 查询参数
    GET/DELETE/HEAD 的其余参数作查询参数，其他方法作 JSON 体；可用 _json= 强制指定 JSON 体。
    特殊参数：_headers、_timeout。
    """
    _QUERY_METHODS = ("GET", "DELETE", "HEAD")

    def __init__(self, method, path):
        self.method, self.path, self.name = method.upper(), path, None

    def __set_name__(self, owner, name):
        self.name = name

    def __get__(self, obj, objtype=None):
        if obj is None:
            return self

        def call(**kwargs):
            headers = kwargs.pop("_headers", None)
            timeout = kwargs.pop("_timeout", None)
            body = kwargs.pop("_json", None)
            path = self.path
            for p in re.findall(r"{(\w+)}", self.path):
                if p not in kwargs:
                    raise TypeError("%s() 缺少路径参数 %r" % (self.name, p))
                path = path.replace("{%s}" % p, quote(str(kwargs.pop(p)), safe=""))
            params = None
            if body is None and kwargs:
                if self.method in self._QUERY_METHODS:
                    params = kwargs
                else:
                    body = kwargs
            elif kwargs:
                params = kwargs
            return obj.request(self.method, path, params=params, json=body, headers=headers, timeout=timeout)

        call.__name__ = self.name or "endpoint"
        return call
