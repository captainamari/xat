"""第二个业务包：先登录取 token、请求签名、无信封。全部通过扩展点实现，核心 xat 未改动。"""
import hashlib
import hmac
import json
import os

import xat


class LoginAuth(xat.Auth):
    """登录换 token，进程内缓存。登录请求自身不带鉴权。"""
    _token = None

    def apply(self, req, ctx):
        if LoginAuth._token is None:
            r = users.using(auth=None).login(user=os.environ["USER_NAME"], password=os.environ["USER_PASSWORD"])
            LoginAuth._token = r.expect_ok().data.token
        req.headers["Authorization"] = "Bearer " + LoginAuth._token


class UserApi(xat.Service):
    name = "users"
    auth = LoginAuth()

    def prepare(self, req):
        """对方法、路径、请求体做 HMAC 签名；自己序列化请求体，保证签名内容与实际发送一致。"""
        if req.json is not None:
            req.data = json.dumps(req.json).encode()
            req.json = None
            req.headers["Content-Type"] = "application/json"
        body = req.data or b""
        path = req.url.split("://", 1)[1].split("/", 1)[1]
        key = os.environ["SIGNING_SECRET"].encode()
        req.headers["X-Signature"] = hmac.new(key, req.method.encode() + b"\n/" + path.encode() + b"\n" + body,
                                              hashlib.sha256).hexdigest()
        return req

    login = xat.Endpoint("POST", "/login")
    create = xat.Endpoint("POST", "/users")
    get = xat.Endpoint("GET", "/users/{id}")
    delete = xat.Endpoint("DELETE", "/users/{id}")


users = UserApi()
