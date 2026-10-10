"""评审整改的回归测试：2026-10-09 项目评审中 F-01 ~ F-07、A-02 的反例都固化在这里。
每个测试对应评审文档中的一条探针或验收要点；原先只是一次性的临时探针，现在随仓库重复执行。
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

import xat  # noqa: E402
from xat import redact  # noqa: E402
from xat import runner  # noqa: E402
from test_prototype import by_name, run_xat  # noqa: E402
from test_request_layer import EchoTestCase, case_ctx, write_case_dir  # noqa: E402

SECRET = "S3CR3T-MARK"


def start_server(handler_cls):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    server.hits = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, "http://127.0.0.1:%d" % server.server_address[1]


class Quiet(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _read_body(self):
        n = int(self.headers.get("Content-Length", 0))
        return self.rfile.read(n) if n else b""


class DropAfterRead(Quiet):
    """读完请求后不回应直接断开：请求已送达，客户端无法知道服务端是否执行。"""

    def do_POST(self):
        self.server.hits.append("POST " + self.path)
        self._read_body()
        self.close_connection = True


class RetryAfter503(Quiet):
    def do_GET(self):
        self.server.hits.append("GET " + self.path)
        self.send_response(503)
        self.send_header("Retry-After", "0")
        self.send_header("Content-Length", "0")
        self.end_headers()


class Slow(Quiet):
    def do_POST(self):
        self.server.hits.append("POST " + self.path)
        self._read_body()
        time.sleep(1.5)
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()


class ServerTestCase(unittest.TestCase):
    def serve(self, handler_cls):
        server, url = start_server(handler_cls)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server, url


def run_cli(args, cwd=None):
    env = dict(os.environ, PYTHONPATH=ROOT, PYTHONIOENCODING="utf-8")
    return subprocess.run([sys.executable, "-m", "xat", "run", *args], env=env, capture_output=True, text=True,
                          encoding="utf-8", cwd=cwd, timeout=120)


# ---------------------------------------------------------------- F-01 重试
class TestF01RetrySemantics(ServerTestCase):
    def setUp(self):
        old = xat.retrying._sleep
        xat.retrying._sleep = lambda s: None
        self.addCleanup(setattr, xat.retrying, "_sleep", old)

    def test_post_with_lost_response_is_not_resent_by_default_policy(self):
        server, url = self.serve(DropAfterRead)

        @xat.retry(tries=3, delay=0)
        def create(svc):
            return svc.request("POST", "/orders", json={"sku": "A"})

        with case_ctx():
            with self.assertRaises(xat.TransportError) as cm:
                create(xat.Service(base_url=url, trace_header=None))
        self.assertEqual(cm.exception.kind, "aborted")        # 已送达、结果未知，不再是 connect
        self.assertEqual(server.hits, ["POST /orders"])        # 服务端只收到一次

    def test_explicit_on_error_still_allows_retrying_unknown_outcome(self):
        server, url = self.serve(DropAfterRead)

        @xat.retry(tries=3, delay=0, on_error=xat.TransportError)
        def create(svc):
            return svc.request("POST", "/orders", json={})

        with case_ctx():
            with self.assertRaises(xat.TransportError):
                create(xat.Service(base_url=url, trace_header=None))
        self.assertEqual(len(server.hits), 3)                  # 使用者显式要求，保留该能力

    def test_retry_after_header_does_not_trigger_hidden_retry(self):
        server, url = self.serve(RetryAfter503)
        with case_ctx():
            r = xat.Service(base_url=url, trace_header=None).request("GET", "/x")
        self.assertEqual(r.status_code, 503)
        self.assertEqual(server.hits, ["GET /x"])              # 底层不按状态码或 Retry-After 重试

    def test_timeout_after_send_is_timeout_and_not_retried_by_default(self):
        server, url = self.serve(Slow)

        @xat.retry(tries=3, delay=0)
        def create(svc):
            return svc.request("POST", "/slow", json={}, timeout=0.3)

        with case_ctx():
            with self.assertRaises(xat.TransportError) as cm:
                create(xat.Service(base_url=url, trace_header=None))
        self.assertEqual(cm.exception.kind, "timeout")
        self.assertEqual(len(server.hits), 1)

    def test_connection_refused_is_connect_and_still_retried(self):
        import socket
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        calls = []

        @xat.retry(tries=2, delay=0)
        def f():
            calls.append(1)
            return xat.Service(base_url="http://127.0.0.1:%d" % port, trace_header=None).request("GET", "/x")

        with case_ctx():
            with self.assertRaises(xat.TransportError) as cm:
                f()
        self.assertEqual(cm.exception.kind, "connect")
        self.assertEqual(len(calls), 2)

    def test_invalid_url_is_not_a_connect_failure(self):
        with case_ctx():
            with self.assertRaises(xat.TransportError) as cm:
                xat.Service(base_url="not-a-scheme://x", trace_header=None).request("GET", "/x")
        self.assertNotEqual(cm.exception.kind, "connect")

    def test_underlying_retry_object_is_explicit(self):
        r = xat.client._new_retry()
        self.assertEqual(r.connect, xat.client.CONNECT_RETRIES)
        self.assertFalse(r.read)
        self.assertEqual(r.status, 0)
        self.assertFalse(r.respect_retry_after_header)
        self.assertEqual(r.other, 0)


# ---------------------------------------------------------------- F-02 / F-03 运行器
class TestF02ResultMapping(unittest.TestCase):
    def run_case(self, body):
        d = write_case_dir(body)
        return run_xat([d], cwd=d)

    def test_expected_failure_keeps_real_status_and_does_not_fail_the_run(self):
        p, doc, junit = self.run_case("""
            import unittest, xat
            class T(xat.TestCase):
                @unittest.expectedFailure
                def test_known_bug(self): self.fail("known bug")
                def test_ok(self): pass
        """)
        self.assertEqual(p.returncode, 0, p.stderr)
        r = by_name(doc)
        self.assertEqual(r["test_known_bug"]["outcome"], "expected_failure")      # 不是普通 passed
        self.assertIn("known bug", r["test_known_bug"]["expected_failure"]["message"])
        self.assertEqual((doc["summary"]["passed"], doc["summary"]["expected_failure"]), (1, 1))
        tc = [t for t in ET.parse(junit).getroot() if t.get("name") == "test_known_bug"][0]
        self.assertEqual(tc.find("skipped").get("type"), "expected_failure")      # JUnit 同样保留标记

    def test_unexpected_success_fails_the_run_like_unittest(self):
        p, doc, junit = self.run_case("""
            import unittest, xat
            class T(xat.TestCase):
                @unittest.expectedFailure
                def test_fixed_now(self): pass
        """)
        self.assertEqual(p.returncode, runner.EXIT_FAILED, p.stderr)
        rec = doc["cases"][0]
        self.assertEqual((rec["outcome"], rec["failure_class"]), ("unexpected_success", "unexpected_success"))
        self.assertEqual(doc["run"]["exit_code"], 1)
        root = ET.parse(junit).getroot()
        self.assertEqual(root.get("failures"), "1")
        self.assertIsNotNone(root.find("testcase/failure"))

    def test_mixed_outcomes_are_consistent_across_json_junit_and_exit_code(self):
        p, doc, junit = self.run_case("""
            import unittest, xat
            class T(xat.TestCase):
                def test_a_pass(self): pass
                def test_b_fail(self): self.fail("x")
                def test_c_error(self): raise RuntimeError("y")
                @unittest.skip("later")
                def test_d_skip(self): pass
                @unittest.expectedFailure
                def test_e_xfail(self): self.fail("z")
                @unittest.expectedFailure
                def test_f_xpass(self): pass
        """)
        self.assertEqual(p.returncode, runner.EXIT_ERROR)        # 有 error，错误优先于失败
        s = doc["summary"]
        self.assertEqual((s["total"], s["passed"], s["failed"], s["error"], s["skipped"],
                          s["expected_failure"], s["unexpected_success"]), (6, 1, 1, 1, 1, 1, 1))
        root = ET.parse(junit).getroot()
        self.assertEqual((root.get("tests"), root.get("failures"), root.get("errors"), root.get("skipped")),
                         ("6", "2", "1", "2"))                    # failures = failed + unexpected_success

    def test_unknown_outcome_is_never_counted_as_passed(self):
        recs = [{"case_id": "a.b", "outcome": "weird", "failure_class": None, "issues": []}]
        self.assertEqual(runner.exit_code(recs), runner.EXIT_ERROR)
        self.assertEqual(runner._summary(recs)["error"], 1)
        self.assertEqual(runner.exit_code([{"case_id": "a.b", "outcome": "expected_failure",
                                            "failure_class": None, "issues": []}]), runner.EXIT_OK)


class TestF03ExceptionPaths(unittest.TestCase):
    def test_class_level_skip_is_reported_as_skipped_not_crash(self):
        d = write_case_dir("""
            import unittest, xat
            class Skipped(xat.TestCase):
                @classmethod
                def setUpClass(cls): raise unittest.SkipTest("no env")
                def test_a(self): pass
                def test_b(self): pass
            class Ok(xat.TestCase):
                def test_c(self): pass
        """)
        events = os.path.join(d, "events.jsonl")
        p, doc, _ = run_xat([d], cwd=d, extra_args=["--events", events])
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("TypeError", p.stderr)
        r = by_name(doc)
        self.assertEqual((r["test_a"]["outcome"], r["test_a"]["skip_reason"]), ("skipped", "no env"))
        self.assertEqual(r["test_b"]["outcome"], "skipped")
        self.assertEqual(r["test_c"]["outcome"], "passed")
        with open(events, encoding="utf-8") as f:
            self.assertIn("run_end", [json.loads(x)["event"] for x in f])

    def test_all_skipped_by_class_level_skip_exit_code(self):
        d = write_case_dir("""
            import unittest, xat
            class T(xat.TestCase):
                @classmethod
                def setUpClass(cls): raise unittest.SkipTest("nope")
                def test_a(self): pass
        """)
        p, doc, _ = run_xat([d], cwd=d)
        self.assertEqual(p.returncode, runner.EXIT_ALL_SKIPPED, p.stderr)

    def test_module_level_skip(self):
        d = write_case_dir("""
            import unittest, xat
            def setUpModule(): raise unittest.SkipTest("module off")
            class T(xat.TestCase):
                def test_a(self): pass
        """)
        p, doc, _ = run_xat([d], cwd=d)
        self.assertEqual(p.returncode, runner.EXIT_ALL_SKIPPED, p.stderr)
        self.assertEqual(doc["cases"][0]["skip_reason"], "module off")

    def test_invalid_k_regex_is_configuration_error_with_result_and_events(self):
        d = write_case_dir("""
            import xat
            class T(xat.TestCase):
                def test_a(self): pass
        """)
        events = os.path.join(d, "events.jsonl")
        p, doc, _ = run_xat([d], cwd=d, extra_args=["-k", "[", "--events", events])
        self.assertEqual(p.returncode, runner.EXIT_CONFIG, p.stderr)
        self.assertEqual((doc["run"]["exit_code"], doc["run"]["phase"]), (4, "collect"))
        self.assertIn("正则", doc["run"]["error"])
        with open(events, encoding="utf-8") as f:
            self.assertEqual([json.loads(x)["event"] for x in f], ["run_end"])      # 事件文件不再为空

    def test_invalid_config_structure_is_configuration_error(self):
        d = write_case_dir("""
            import xat
            class T(xat.TestCase):
                def test_a(self): pass
        """)
        for toml, extra in (("default = 1\n", []), ("[env]\ntest = 1\n", ["--env", "test"]),
                            ("env = 'x'\n", ["--env", "test"])):
            cfg = os.path.join(d, "bad.toml")
            with open(cfg, "w") as f:
                f.write(toml)
            p, doc, _ = run_xat([d], cwd=d, extra_args=["--config", cfg, *extra])
            self.assertEqual(p.returncode, runner.EXIT_CONFIG, (toml, p.stderr))
            self.assertNotIn("AttributeError", p.stderr)
            self.assertEqual(doc["run"]["phase"], "config")

    def test_missing_path_is_configuration_error(self):
        d = tempfile.mkdtemp()
        p, doc, _ = run_xat([os.path.join(d, "nope")], cwd=d)
        self.assertEqual(p.returncode, runner.EXIT_CONFIG, p.stderr)
        self.assertIsNotNone(doc)

    def test_import_error_during_discovery_is_reported_not_lost(self):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "test_broken.py"), "w") as f:
            f.write("import module_that_does_not_exist_xyz\n")
        p, doc, _ = run_xat([d], cwd=d)
        self.assertEqual(p.returncode, runner.EXIT_ERROR, p.stderr)
        self.assertIsNotNone(doc)
        self.assertEqual(doc["cases"][0]["outcome"], "error")

    def test_unexpected_discovery_exception_gets_structured_result(self):
        old = runner.collect
        self.addCleanup(setattr, runner, "collect", old)

        def boom(*a, **k):
            raise RuntimeError("loader exploded")

        runner.collect = boom
        out = os.path.join(tempfile.mkdtemp(), "r.json")
        saved = sys.stderr
        sys.stderr = open(os.devnull, "w")
        try:
            code = runner.run(["x"], result_json=out)
        finally:
            sys.stderr.close()
            sys.stderr = saved
        self.assertEqual(code, runner.EXIT_INTERNAL)                 # 不是 1：不会被当成业务断言失败
        with open(out, encoding="utf-8") as f:
            doc = json.load(f)
        self.assertEqual((doc["run"]["exit_code"], doc["run"]["phase"]), (6, "collect"))

    def test_unwritable_result_path_exits_non_zero_and_is_identifiable(self):
        d = write_case_dir("""
            import xat
            class T(xat.TestCase):
                def test_a(self): pass
        """)
        p = run_cli([d, "--result-json", os.path.join(d, "no-such-dir", "r.json")], cwd=d)
        self.assertEqual(p.returncode, runner.EXIT_ARTIFACT, p.stderr)   # 用例全绿也不能报成功
        self.assertIn("工件错误", p.stderr)

    def test_unwritable_events_path_exits_non_zero(self):
        d = write_case_dir("""
            import xat
            class T(xat.TestCase):
                def test_a(self): pass
        """)
        p = run_cli([d, "--events", os.path.join(d, "no-such-dir", "e.jsonl")], cwd=d)
        self.assertEqual(p.returncode, runner.EXIT_ARTIFACT, p.stderr)

    def test_result_files_are_written_atomically_without_leftovers(self):
        d = write_case_dir("""
            import xat
            class T(xat.TestCase):
                def test_a(self): pass
        """)
        p, doc, junit = run_xat([d], cwd=d)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual([n for n in os.listdir(os.path.dirname(junit)) if n.startswith(".xat-")], [])


# ---------------------------------------------------------------- F-04 / F-05 脱敏与请求体
class TestF04F05RedactionAndBody(EchoTestCase):
    def dump(self, call):
        return json.dumps(call.to_dict(), ensure_ascii=False)

    def test_url_query_params_and_userinfo_are_redacted_but_diagnostics_kept(self):
        server, url = self.start_echo()
        with case_ctx() as ctx:
            svc = xat.Service(base_url=url, trace_header=None)
            svc.request("GET", "/whoami?token=%s&keep=visible" % SECRET, params={"password": SECRET, "q": "1"})
            svc.request("GET", url.replace("http://", "http://user:%s@" % SECRET) + "/whoami")
        for call in ctx.calls:
            self.assertNotIn(SECRET, self.dump(call))
        first = ctx.calls[0]
        self.assertIn("keep=visible", first.url)                     # 普通诊断字段保留
        self.assertIn("token=***", first.url)
        self.assertEqual(first.request["params"], {"password": "***", "q": "1"})

    def test_transport_error_message_is_redacted(self):
        import socket
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        with case_ctx() as ctx:
            with self.assertRaises(xat.TransportError) as cm:
                xat.Service(base_url="http://u:%s@127.0.0.1:%d" % (SECRET, port), trace_header=None).request(
                    "GET", "/x?access_token=" + SECRET)
        self.assertNotIn(SECRET, str(cm.exception))
        self.assertNotIn(SECRET, self.dump(ctx.calls[0]))

    def test_raw_data_body_is_recorded_and_redacted(self):
        server, url = self.start_echo()
        with case_ctx() as ctx:
            svc = xat.Service(base_url=url, trace_header=None)
            svc.request("POST", "/whoami", data=json.dumps({"user": "bob", "password": SECRET}).encode(),
                        headers={"Content-Type": "application/json"})
            svc.request("POST", "/whoami", data="user=bob&password=%s" % SECRET,
                        headers={"Content-Type": "application/x-www-form-urlencoded"})
            svc.request("POST", "/whoami", data={"user": "bob", "secret": SECRET})
            svc.request("POST", "/whoami", data=b"\x00\x01\x02\xff")
            svc.request("POST", "/whoami", data=f"plain text token={SECRET}")
        bodies = [(c.request["body"], c.request["body_type"]) for c in ctx.calls]
        for c in ctx.calls:
            self.assertNotIn(SECRET, self.dump(c))
        self.assertEqual(bodies[0][1], "json")
        self.assertIn('"user": "bob"', bodies[0][0])                 # 业务字段保留
        self.assertIn('"password": "***"', bodies[0][0])
        self.assertEqual(bodies[1], ("user=bob&password=***", "form"))
        self.assertEqual(bodies[2][1], "form")
        self.assertEqual(bodies[3], ("<binary 4 bytes>", "binary"))
        self.assertEqual(bodies[4][1], "text")

    def test_signed_request_example_records_what_is_actually_sent(self):
        server, url = self.start_echo()

        class Signed(xat.Service):
            trace_header = None

            def prepare(self, req):
                import json as j
                req.data = j.dumps(req.json).encode()      # 与 biz_users 的签名做法一致：json 转 data 并清空 json
                req.json = None
                req.headers["Content-Type"] = "application/json"
                return req

        with case_ctx() as ctx:
            Signed(base_url=url).request("POST", "/whoami", json={"name": "alice", "password": SECRET})
        call = ctx.calls[0]
        self.assertIsNotNone(call.request["body"])                   # 不再是 null
        self.assertIn("alice", call.request["body"])
        self.assertNotIn(SECRET, self.dump(call))

    def test_exception_text_and_issue_output_go_through_redaction(self):
        d = write_case_dir("""
            import xat
            class T(xat.TestCase):
                def test_a(self):
                    raise RuntimeError("login failed for http://u:%s@h/x?password=%s Bearer abcdef123456")
        """ % (SECRET, SECRET))
        p, doc, junit = run_xat([d], cwd=d)
        with open(junit, encoding="utf-8") as f:
            self.assertNotIn(SECRET, f.read())
        self.assertNotIn(SECRET, json.dumps(doc))
        self.assertNotIn(SECRET, p.stderr)

    def test_business_can_extend_sensitive_rules(self):
        self.addCleanup(setattr, redact, "SENSITIVE_KEY_PARTS", list(redact.SENSITIVE_KEY_PARTS))
        self.addCleanup(setattr, redact, "_text_rules", None)
        self.assertEqual(redact.redact_obj({"otp": "1"}), {"otp": "1"})
        xat.add_sensitive_keys("otp")
        self.assertEqual(redact.redact_obj({"otp": "1"}), {"otp": "***"})
        self.assertIn("otp=***", redact.redact_text("sent otp=123456"))

    def test_redact_helpers(self):
        self.assertEqual(redact.redact_url("http://u:p@h:80/a?token=X&q=1#f"), "http://***@h:80/a?token=***&q=1#f")
        self.assertEqual(redact.redact_params([("password", "x"), ("a", "b")]), [["password", "***"], ["a", "b"]])
        self.assertEqual(redact.redact_params("a=1&secret=2"), "a=1&secret=***")
        self.assertEqual(redact.summarize_request_body(None, None), (None, None))
        self.assertNotIn(SECRET, redact.redact_text("Authorization: Bearer %s0000" % SECRET))


# ---------------------------------------------------------------- F-06 会话隔离
class TestF06SessionIsolation(EchoTestCase):
    def test_different_services_in_one_case_do_not_share_cookies(self):
        _, url_a = self.start_echo()
        _, url_b = self.start_echo()
        with case_ctx():
            a = xat.Service(base_url=url_a, trace_header=None)
            b = xat.Service(base_url=url_b, trace_header=None)      # 同主机、不同端口
            a.request("GET", "/set-cookie")
            self.assertEqual(a.request("GET", "/whoami").json().headers.cookie, "sid=abc123")
            self.assertNotIn("cookie", b.request("GET", "/whoami").json().headers)

    def test_different_identities_of_one_service_do_not_share_cookies(self):
        _, url = self.start_echo()

        class KeyAuth(xat.Auth):
            def apply(self, req, ctx):
                req.headers["X-Api-Key"] = "k"

        with case_ctx():
            logged_in = xat.Service(base_url=url, trace_header=None, auth=KeyAuth())
            anonymous = logged_in.using(auth=None)
            logged_in.request("GET", "/set-cookie")
            self.assertEqual(logged_in.request("GET", "/whoami").json().headers.cookie, "sid=abc123")
            self.assertNotIn("cookie", anonymous.request("GET", "/whoami").json().headers)   # 鉴权负向用例是干净的

    def test_explicit_session_scope_shares_login_state(self):
        _, url = self.start_echo()
        with case_ctx():
            a = xat.Service(base_url=url, trace_header=None, session_scope="sso")
            b = xat.Service(base_url=url, trace_header=None, session_scope="sso")
            a.request("GET", "/set-cookie")
            self.assertEqual(b.request("GET", "/whoami").json().headers.cookie, "sid=abc123")

    def test_sessions_are_still_isolated_across_cases_and_closed(self):
        _, url = self.start_echo()
        with case_ctx() as first:
            xat.Service(base_url=url, trace_header=None).request("GET", "/set-cookie")
        self.assertEqual(first._scoped, {})                           # 用例结束后全部关闭
        with case_ctx():
            self.assertNotIn("cookie", xat.Service(base_url=url, trace_header=None)
                             .request("GET", "/whoami").json().headers)


# ---------------------------------------------------------------- F-07 wait_until / wait_assert
class TestF07Waiting(unittest.TestCase):
    def setUp(self):
        class T(xat.TestCase):
            def test_x(self):
                pass

        self.t = T("test_x")

    def test_wait_assert_succeeds_when_assertion_passes_even_though_it_returns_none(self):
        self.assertIsNone(self.t.wait_assert(lambda: self.t.assertEqual(1, 1), timeout=1, interval=0.01))

    def test_wait_assert_returns_check_value(self):
        self.assertEqual(self.t.wait_assert(lambda: 42, timeout=1, interval=0.01), 42)

    def test_wait_assert_retries_until_assertion_passes(self):
        n = []

        def check():
            n.append(1)
            self.t.assertGreaterEqual(len(n), 3)

        self.t.wait_assert(check, timeout=5, interval=0.01)
        self.assertEqual(len(n), 3)

    def test_wait_assert_persistent_failure_times_out_with_last_reason(self):
        with self.assertRaises(xat.ExpectationError) as cm:
            self.t.wait_assert(lambda: self.t.assertEqual(1, 2), timeout=0.1, interval=0.02, desc="never")
        self.assertIn("never", str(cm.exception))
        self.assertIn("1 != 2", str(cm.exception))

    def test_script_errors_are_not_swallowed(self):
        calls = []

        def boom():
            calls.append(1)
            raise ValueError("bug in the test script")

        for fn in (self.t.wait_assert, self.t.wait_until):
            calls.clear()
            with self.assertRaises(ValueError):
                fn(boom, timeout=2, interval=0.01)
            self.assertEqual(len(calls), 1)                           # 立即抛出，没有等到超时

    def test_wait_until_boolean_semantics(self):
        self.assertTrue(self.t.wait_until(lambda: True, timeout=1, interval=0.01))
        with self.assertRaises(xat.ExpectationError) as cm:
            self.t.wait_until(lambda: False, timeout=0.1, interval=0.02)
        self.assertIn("条件为假", str(cm.exception))

    def test_wait_until_with_assertion_style_check_points_to_wait_assert(self):
        with self.assertRaises(xat.ExpectationError) as cm:
            self.t.wait_until(lambda: self.t.assertEqual(1, 1), timeout=0.1, interval=0.02)
        self.assertIn("wait_assert", str(cm.exception))


# ---------------------------------------------------------------- A-02 钩子策略
class TestA02HookPolicy(EchoTestCase):
    def setUp(self):
        xat.hooks.clear()
        self.addCleanup(xat.hooks.clear)

    def test_failing_request_before_hook_aborts_and_request_is_not_sent(self):
        server, url = self.start_echo()

        @xat.hooks.on("request_before")
        def reroute(ctx, req):
            raise RuntimeError("router down")

        with case_ctx() as ctx:
            with self.assertRaises(xat.HookError):
                xat.Service(base_url=url, trace_header=None).request("GET", "/whoami")
            self.assertIn("router down", ctx.hook_errors[0])          # 仍然可见
        self.assertEqual(server.hits, [])                              # 没有向被测系统发出任何请求

    def test_failing_observer_hook_is_recorded_and_execution_continues(self):
        server, url = self.start_echo()

        @xat.hooks.on("call_done")
        def collector(ctx, call):
            raise RuntimeError("collector down")

        with case_ctx() as ctx:
            r = xat.Service(base_url=url, trace_header=None).request("GET", "/whoami")
            self.assertEqual(r.status_code, 200)
            self.assertIn("collector down", ctx.hook_errors[0])

    def test_policy_can_be_overridden_per_hook(self):
        server, url = self.start_echo()
        xat.hooks.on("call_done", lambda ctx, call: 1 / 0, critical=True)
        xat.hooks.on("request_before", lambda ctx, req: 1 / 0, critical=False)
        with case_ctx() as ctx:
            with self.assertRaises(xat.HookError):                    # call_done 被声明为关键
                xat.Service(base_url=url, trace_header=None).request("GET", "/whoami")
        self.assertEqual(len(server.hits), 1)                          # request_before 被声明为观察型：请求照常发出
        self.assertEqual(len(ctx.hook_errors), 2)

    def test_failing_case_start_hook_marks_the_case_as_error_and_skips_the_body(self):
        marker = os.path.join(tempfile.mkdtemp(), "ran.txt")
        d = write_case_dir("""
            import xat
            @xat.hooks.on("case_start", critical=True)
            def prepare_state(ctx): raise RuntimeError("state provider down")
            class T(xat.TestCase):
                def test_a(self): open(%r, "w").write("ran")
        """ % marker)
        p, doc, _ = run_xat([d], cwd=d)
        self.assertEqual(p.returncode, runner.EXIT_ERROR, p.stderr)
        self.assertFalse(os.path.exists(marker))                       # 前置状态没准备好，用例体不执行
        rec = doc["cases"][0]
        self.assertEqual(rec["outcome"], "error")
        self.assertEqual(rec["issues"][0]["type"], "HookError")
        self.assertIn("state provider down", rec["hook_errors"][0])


if __name__ == "__main__":
    unittest.main()
