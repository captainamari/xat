"""请求数据接口（REDESIGN 4.9）的验证：每个测试对应文档中的一条设计主张。仅面向 unittest。"""
import contextlib
import json
import logging
import os
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import textwrap
import threading
import unittest
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

import xat  # noqa: E402
from test_prototype import run_xat  # noqa: E402


def make_echo_server(ssl_context=None):
    """回显服务：返回收到的请求头与客户端证书的 CN；/set-cookie 下发 cookie；/status/NNN 返回指定状态码。
    server.hits 记录收到的 “方法 路径”，用来数服务端实际收到了几次请求。"""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _reply(self):
            server.hits.append("%s %s" % (self.command, self.path))
            length = int(self.headers.get("Content-Length", 0))
            if length:
                self.rfile.read(length)
            status = int(self.path.rsplit("/", 1)[-1]) if self.path.startswith("/status/") else 200
            if self.path.startswith("/redirect"):
                status = 302
            peer_cn = None
            if ssl_context is not None:
                cert = self.connection.getpeercert()
                if cert:
                    peer_cn = dict(item[0] for item in cert["subject"]).get("commonName")
            body = json.dumps({"headers": {k.lower(): v for k, v in self.headers.items()},
                               "peer_cn": peer_cn}).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            if self.path.startswith("/set-cookie"):
                self.send_header("Set-Cookie", "sid=abc123; Path=/")
            if self.path.startswith("/redirect"):
                self.send_header("Location", server.redirect_to or "/whoami")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_POST = do_DELETE = _reply

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.hits = []
    server.redirect_to = None      # /redirect 的跳转目标；缺省为本服务的 /whoami
    if ssl_context is not None:
        server.socket = ssl_context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    scheme = "https" if ssl_context is not None else "http"
    return server, "%s://127.0.0.1:%d" % (scheme, server.server_address[1])


@contextlib.contextmanager
def case_ctx(name="t"):
    """在测试进程内临时建立一个用例上下文，结束时关闭其中的会话。"""
    ctx = xat.Ctx(name)
    token = xat.context.set_current(ctx)
    try:
        yield ctx
    finally:
        xat.context.reset_current(token)
        ctx.close()


def write_case_dir(body):
    d = tempfile.mkdtemp()
    with open(os.path.join(d, "test_case.py"), "w", encoding="utf-8") as f:
        f.write(textwrap.dedent(body))
    return d


class EchoTestCase(unittest.TestCase):
    def start_echo(self, ssl_context=None):
        server, url = make_echo_server(ssl_context)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server, url


class TestSessionPerCase(EchoTestCase):
    def test_cookie_persists_within_a_case_but_not_across_cases(self):
        _, url = self.start_echo()
        d = write_case_dir("""
            import xat
            class Echo(xat.Service):
                name = "echo"
                trace_header = None
            echo = Echo()
            class T(xat.TestCase):
                def test_a_cookie_persists_within_the_case(self):
                    echo.request("GET", "/set-cookie")
                    seen = echo.request("GET", "/whoami").json()
                    self.assertEqual(seen.headers.cookie, "sid=abc123")
                def test_b_next_case_starts_clean(self):
                    seen = echo.request("GET", "/whoami").json()
                    self.assertNotIn("cookie", seen.headers)
        """)
        p, doc, _ = run_xat([d], extra_env={"XAT_ECHO_BASE_URL": url}, cwd=d)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(doc["summary"]["passed"], 2)

    def test_scoped_objects_are_shared_within_a_case_and_closed_at_its_end(self):
        closed = []

        class Resource:
            def close(self):
                closed.append(1)

        class T(xat.TestCase):
            def test_x(self):
                first = self.ctx.scoped("probe", Resource)
                self.assertIs(first, self.ctx.scoped("probe", Resource))
                self.assertEqual(closed, [])          # 用例进行中不关闭

        result = unittest.TestResult()
        T("test_x").run(result)
        self.assertTrue(result.wasSuccessful(), result.failures + result.errors)
        self.assertEqual(closed, [1])                 # 用例结束后恰好关闭一次


class TestAbsoluteUrl(EchoTestCase):
    def test_auth_is_attached_only_to_the_services_own_origin(self):
        main, main_url = self.start_echo()
        other, other_url = self.start_echo()
        secret = "s3cret-token"

        class KeyAuth(xat.Auth):
            """用自定义头携带凭证。不用 Authorization：requests 会把地址里的用户信息转成 Basic 认证头并覆盖它，
            那样即使同源判断出错，凭证也不会发出去，测试就没有区分能力（变异检查发现过这一点）。"""

            def apply(self, req, ctx):
                req.headers["X-Api-Key"] = secret

        class Api(xat.Service):
            base_url = main_url
            auth = KeyAuth()
            trace_header = None

        class NoBase(xat.Service):             # 没有配置 base_url：无法证明同源
            auth = KeyAuth()
            trace_header = None

        main_port = main.server_address[1]
        other_port = other.server_address[1]
        with case_ctx():
            api = Api()
            self.assertEqual(api.request("GET", "/whoami").json().headers["x-api-key"], secret)
            self.assertEqual(api.request("GET", main_url + "/whoami").json().headers["x-api-key"], secret)

            foreign = api.request("GET", other_url + "/whoami").json()
            self.assertNotIn(secret, json.dumps(foreign.raw()))      # 其他主机：不带本服务的凭证

            # 含用户信息的地址：按字符串前缀比较会误判为同源，实际连接的是另一个端口
            tricky = "http://127.0.0.1:%d@127.0.0.1:%d/whoami" % (main_port, other_port)
            sneaky = api.request("GET", tricky).json()
            self.assertNotIn(secret, json.dumps(sneaky.raw()))
            self.assertEqual(other.hits.count("GET /whoami"), 2)       # 两个请求确实都到了“其他”服务

            bare = NoBase().request("GET", other_url + "/whoami").json()
            self.assertNotIn(secret, json.dumps(bare.raw()))


class TestResponseShape(EchoTestCase):
    def test_requests_style_attributes(self):
        _, url = self.start_echo()
        with case_ctx():
            r = xat.Service(base_url=url, trace_header=None).request("GET", "/whoami")
        self.assertEqual(r.status_code, 200)
        self.assertFalse(hasattr(r, "status"))              # 只有一个名字，不并存别名
        self.assertIsInstance(r.content, bytes)
        self.assertEqual(r.text, r.content.decode("utf-8"))
        self.assertEqual(r.elapsed, timedelta(milliseconds=r.elapsed_ms))
        self.assertGreater(r.elapsed_ms, 0)

    def test_text_is_fixed_utf8_and_content_keeps_the_raw_bytes_for_other_encodings(self):
        class Gbk(xat.Transport):
            def send(self, req):
                return xat.RawResponse(200, {}, "你好".encode("gbk"), 1.0)

        with case_ctx():
            r = xat.Service(base_url="x://y", transport=Gbk()).request("GET", "/")
        self.assertIn("\ufffd", r.text)                      # 固定按 UTF-8 解码：非 UTF-8 的文本不会被还原
        self.assertEqual(r.content.decode("gbk"), "你好")     # 原始字节完好，需要时自行解码


class TestTransportConfig(EchoTestCase):
    def test_unknown_constructor_arguments_are_rejected_not_ignored(self):
        with self.assertRaises(TypeError):
            xat.HttpTransport(host_ip="203.0.113.1")        # 指定解析 IP 第一版不支持，必须显式报错
        with self.assertRaises(TypeError):
            xat.HttpTransport(cookie="a=b")

    def test_connection_level_retry_is_on_but_status_retry_is_off(self):
        records = []

        class Capture(logging.Handler):
            def emit(self, record):
                records.append(record.getMessage())

        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        dead_port = s.getsockname()[1]
        s.close()                                            # 关闭后无人监听：连接被拒绝

        pool_log = logging.getLogger("urllib3.connectionpool")
        handler, old_level = Capture(), pool_log.level
        pool_log.addHandler(handler)
        pool_log.setLevel(logging.WARNING)
        self.addCleanup(pool_log.removeHandler, handler)
        self.addCleanup(pool_log.setLevel, old_level)

        with case_ctx():
            with self.assertRaises(xat.TransportError) as cm:
                xat.Service(base_url="http://127.0.0.1:%d" % dead_port).request("GET", "/x")
        self.assertEqual(cm.exception.kind, "connect")
        retries = [m for m in records if m.startswith("Retrying")]
        self.assertGreater(xat.client.CONNECT_RETRIES, 0)              # 连接层重试默认开启
        self.assertEqual(len(retries), xat.client.CONNECT_RETRIES)     # 实际重试次数与常量一致

        server, url = self.start_echo()
        with case_ctx():
            svc = xat.Service(base_url=url, trace_header=None)
            self.assertEqual(svc.request("GET", "/status/503").status_code, 503)
            self.assertEqual(svc.request("POST", "/status/503", json={}).status_code, 503)
        self.assertEqual(server.hits, ["GET /status/503", "POST /status/503"])   # 状态码层：一次都不重试


class TestStatusCodeNaming(EchoTestCase):
    """状态码在结果文档与失败输出里统一叫 status_code（2026-10-09 决定）。"""

    def test_result_document_and_failure_output_use_status_code(self):
        _, url = self.start_echo()
        d = write_case_dir("""
            import xat
            class Echo(xat.Service):
                name = "echo"
                trace_header = None
            echo = Echo()
            class T(xat.TestCase):
                def test_ok(self):
                    echo.request("GET", "/whoami")
                def test_fails_on_404(self):
                    echo.request("GET", "/status/404").expect_status(200)
        """)
        p, doc, _ = run_xat([d], extra_env={"XAT_ECHO_BASE_URL": url}, cwd=d)
        self.assertEqual(p.returncode, 1, p.stderr)
        by_name = {c["case_id"].rsplit(".", 1)[-1]: c for c in doc["cases"]}
        call = by_name["test_ok"]["requests"][0]
        self.assertEqual(call["status_code"], 200)
        self.assertEqual(call["response"]["status_code"], 200)
        self.assertNotIn("status", call)                              # 只有一个名字
        self.assertNotIn("status", call["response"])
        self.assertIn("-> 404", p.stderr)                             # 失败时打印的请求链也用到该字段
        self.assertIn("HTTP 状态码", by_name["test_fails_on_404"]["issues"][0]["message"])


class TestRedirects(EchoTestCase):
    def test_redirects_are_not_followed_by_default(self):
        origin, origin_url = self.start_echo()
        target, target_url = self.start_echo()
        origin.redirect_to = target_url + "/landing"                 # 跳到另一台主机

        class KeyAuth(xat.Auth):
            def apply(self, req, ctx):
                req.headers["X-Api-Key"] = "s3cret-token"

        with case_ctx():
            svc = xat.Service(base_url=origin_url, auth=KeyAuth(), trace_header=None)
            r = svc.request("GET", "/redirect")
            self.assertEqual(r.status_code, 302)                      # 3xx 原样返回，可直接断言
            self.assertEqual(r.headers["Location"], target_url + "/landing")
            self.assertEqual(svc.request("POST", "/redirect", json={"a": 1}).status_code, 302)
        self.assertEqual(origin.hits, ["GET /redirect", "POST /redirect"])
        self.assertEqual(target.hits, [])                            # 跳转目标一次都没有被访问

    def test_a_redirect_is_not_a_successful_response_by_default(self):
        origin, origin_url = self.start_echo()
        with case_ctx():
            r = xat.Service(base_url=origin_url, trace_header=None).request("GET", "/redirect")
        self.assertFalse(r.ok)                                       # 默认只有 2xx 算成功，3xx 不是
        self.assertEqual(r.code, 302)


def _find_openssl():
    for candidate in (shutil.which("openssl"),
                      r"C:\Program Files\Git\mingw64\bin\openssl.exe",
                      r"C:\Program Files\Git\usr\bin\openssl.exe"):
        if candidate and os.path.exists(candidate):
            return candidate
    return None


def _make_pki(openssl, d):
    """生成一次性的 CA、服务端证书（SAN 为 127.0.0.1）与客户端证书。失败时抛 SkipTest 并带上原因。"""

    def run(*args):
        p = subprocess.run([openssl, *args], cwd=d, capture_output=True, text=True, timeout=60)
        if p.returncode != 0:
            raise unittest.SkipTest("openssl 失败（%s）：%s" % (" ".join(args[:2]), p.stderr.strip()[:200]))

    def write(name, text):
        with open(os.path.join(d, name), "w") as f:
            f.write(text)

    run("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key", "-out", "ca.pem",
        "-subj", "/CN=xat-test-ca", "-days", "2")
    write("server.ext", "subjectAltName=IP:127.0.0.1\n")
    write("client.ext", "extendedKeyUsage=clientAuth\n")
    for name, cn, ext in (("server", "localhost", "server.ext"), ("client", "xat-client", "client.ext")):
        run("req", "-newkey", "rsa:2048", "-nodes", "-keyout", name + ".key", "-out", name + ".csr", "-subj", "/CN=" + cn)
        run("x509", "-req", "-in", name + ".csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial",
            "-out", name + ".pem", "-days", "2", "-extfile", ext)
    return {k: os.path.join(d, k) for k in ("ca.pem", "server.pem", "server.key", "client.pem", "client.key")}


class TestTls(EchoTestCase):
    """verify 与 client_cert 的真实 TLS 验证。需要本机有 openssl（PATH 或 Git for Windows 自带）；没有则跳过。"""

    @classmethod
    def setUpClass(cls):
        openssl = _find_openssl()
        if openssl is None:
            raise unittest.SkipTest("本机没有 openssl，TLS 相关测试未运行")
        cls.dir = tempfile.mkdtemp()
        cls.pki = _make_pki(openssl, cls.dir)

    def server_context(self, require_client_cert):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(self.pki["server.pem"], self.pki["server.key"])
        if require_client_cert:
            ctx.verify_mode = ssl.CERT_REQUIRED
            ctx.load_verify_locations(self.pki["ca.pem"])
        return ctx

    def test_server_certificate_is_verified_by_default(self):
        _, url = self.start_echo(self.server_context(False))
        with case_ctx():
            with self.assertRaises(xat.TransportError) as cm:
                xat.Service(base_url=url).request("GET", "/x")           # 默认 verify=True，私有 CA 不被信任
            self.assertEqual(cm.exception.kind, "tls")
            ok = xat.Service(base_url=url, transport=xat.HttpTransport(verify=self.pki["ca.pem"]), trace_header=None)
            self.assertEqual(ok.request("GET", "/x").status_code, 200)   # 指定 CA 文件后通过

    def test_client_certificate_is_presented_when_configured(self):
        _, url = self.start_echo(self.server_context(True))
        ca = self.pki["ca.pem"]
        with case_ctx():
            without = xat.Service(base_url=url, transport=xat.HttpTransport(verify=ca), trace_header=None)
            with self.assertRaises(xat.TransportError):                   # 服务端要求客户端证书
                without.request("GET", "/x")
            cert = (self.pki["client.pem"], self.pki["client.key"])
            with_cert = xat.Service(base_url=url, trace_header=None,
                                    transport=xat.HttpTransport(verify=ca, client_cert=cert))
            self.assertEqual(with_cert.request("GET", "/x").json().peer_cn, "xat-client")


if __name__ == "__main__":
    unittest.main()
