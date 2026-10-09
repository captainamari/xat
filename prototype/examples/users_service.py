"""第二个虚构服务（原型验证“第二个业务只增加业务包与配置”）。

与订单服务刻意不同：无信封（直接返回资源）、先登录取 token、每个请求要 HMAC 签名、
创建返回 201、删除返回 204 且无响应体。
"""
import hashlib
import hmac
import json
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SECRET = b"shared-signing-secret"


def sign(method, path, body: bytes):
    return hmac.new(SECRET, method.encode() + b"\n" + path.encode() + b"\n" + body, hashlib.sha256).hexdigest()


def make_server(password="pw", port=0):
    users, tokens, lock = {}, set(), threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, status, obj=None):
            body = json.dumps(obj).encode() if obj is not None else b""
            self.send_response(status)
            if body:
                self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read(self):
            return self.rfile.read(int(self.headers.get("Content-Length", 0)))

        def _guard(self, body):
            if self.headers.get("Authorization", "")[7:] not in tokens:
                self._send(401, {"error": "bad token"})
                return False
            if self.headers.get("X-Signature") != sign(self.command, self.path, body):
                self._send(403, {"error": "bad signature"})
                return False
            return True

        def do_POST(self):
            body = self._read()
            if self.path == "/login":
                req = json.loads(body)
                if req.get("password") != password:
                    return self._send(401, {"error": "bad credentials"})
                t = uuid.uuid4().hex
                tokens.add(t)
                return self._send(200, {"token": t})
            if not self._guard(body):
                return
            u = {"id": uuid.uuid4().hex[:8], "name": json.loads(body)["name"]}
            with lock:
                users[u["id"]] = u
            self._send(201, u)

        def do_GET(self):
            if not self._guard(b""):
                return
            u = users.get(self.path.rsplit("/", 1)[-1])
            self._send(200, u) if u else self._send(404, {"error": "not found"})

        def do_DELETE(self):
            if not self._guard(b""):
                return
            with lock:
                u = users.pop(self.path.rsplit("/", 1)[-1], None)
            self._send(204) if u else self._send(404, {"error": "not found"})

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.users = users
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, "http://127.0.0.1:%d" % server.server_address[1]
