"""HTTP 调用与业务用例生命周期；不依赖外部服务。"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import time
import unittest

import requests

from xat import XBaseCase, api_call


class HttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def handle_request(self):
                self.server.hits.append(self.path)
                raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                if self.path == "/drop":
                    self.close_connection = True
                    return
                if self.path == "/slow":
                    time.sleep(0.15)
                status = 302 if self.path == "/redirect" else 400 if self.path == "/bad" else 200
                body = json.dumps({"path": self.path, "method": self.command,
                                   "body": raw.decode(), "key": self.headers.get("X-Key"),
                                   "cookie": self.headers.get("Cookie")}).encode()
                self.send_response(status)
                if self.path == "/redirect":
                    self.send_header("Location", "/target")
                if self.path == "/cookie":
                    self.send_header("Set-Cookie", "sid=demo; Path=/")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass  # 超时测试已主动关闭客户端

            do_GET = do_POST = do_DELETE = handle_request

        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.server.hits = []
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = "http://127.0.0.1:%d" % cls.server.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def test_json_headers_and_query_are_not_wrapped_in_a_company_protocol(self):
        response = api_call("POST", self.url + "/echo", params={"page": 2},
                            json={"name": "alice"}, headers={"X-Key": "local-demo"})
        self.assertIsInstance(response, requests.Response)
        body = response.json()
        self.assertEqual(body["path"], "/echo?page=2")
        self.assertEqual(body["key"], "local-demo")
        self.assertEqual(json.loads(body["body"]), {"name": "alice"})

    def test_form_and_bytes_bodies(self):
        for data, expected in [({"name": "alice"}, "name=alice"), (b"raw-body", "raw-body")]:
            with self.subTest(data=data):
                response = api_call("POST", self.url + "/echo", data=data)
                self.assertEqual(response.json()["body"], expected)

    def test_http_errors_remain_available_for_negative_assertions(self):
        response = api_call("GET", self.url + "/bad")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["path"], "/bad")

    def test_redirect_requires_explicit_opt_in(self):
        response = api_call("GET", self.url + "/redirect")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/target")
        response = api_call("GET", self.url + "/redirect", allow_redirects=True)
        self.assertEqual(response.json()["path"], "/target")

    def test_session_sharing_is_explicit(self):
        api_call("GET", self.url + "/cookie")
        self.assertIsNone(api_call("GET", self.url + "/echo").json()["cookie"])
        with requests.Session() as session:
            api_call("GET", self.url + "/cookie", session=session)
            self.assertEqual(api_call("GET", self.url + "/echo", session=session).json()["cookie"], "sid=demo")

    def test_ambiguous_body_is_rejected_before_sending(self):
        before = len(self.server.hits)
        with self.assertRaisesRegex(ValueError, "二选一"):
            api_call("POST", self.url + "/echo", json={}, data=b"")
        self.assertEqual(len(self.server.hits), before)

    def test_request_after_send_is_not_retried(self):
        before = self.server.hits.count("/drop")
        with self.assertRaises(requests.ConnectionError):
            api_call("POST", self.url + "/drop", json={"create": True})
        self.assertEqual(self.server.hits.count("/drop") - before, 1)

    def test_timeout_is_a_network_error(self):
        with self.assertRaises(requests.Timeout):
            api_call("GET", self.url + "/slow", timeout=0.02)


class LifecycleTests(unittest.TestCase):
    def test_failed_test_still_runs_teardown_and_cleanup(self):
        events = []

        class Case(XBaseCase):
            def setup(self, context):
                context["value"] = "ready"
                events.append("setup")
                self.addCleanup(events.append, "cleanup")

            def test_business(self):
                events.append(self.context["value"])
                self.fail("business defect")

            def teardown(self, context):
                events.append("teardown")

        result = unittest.TestResult()
        Case("test_business").run(result)
        self.assertEqual(events, ["setup", "ready", "teardown", "cleanup"])
        self.assertEqual(len(result.failures), 1)

    def test_partial_setup_failure_runs_registered_cleanups_in_reverse_order(self):
        events = []

        class Case(XBaseCase):
            def setup(self, context):
                self.addCleanup(events.append, "first resource")
                self.addCleanup(events.append, "second resource")
                raise RuntimeError("setup failed")

            def test_business(self):
                events.append("unexpected test")

            def teardown(self, context):
                events.append("unexpected teardown")

        result = unittest.TestResult()
        Case("test_business").run(result)
        self.assertEqual(events, ["second resource", "first resource"])
        self.assertEqual(len(result.errors), 1)

    def test_context_is_independent_for_each_method(self):
        contexts = []

        class Case(XBaseCase):
            def setup(self, context):
                self.assertEqual(context, {})
                contexts.append(context)
                context["value"] = self.id()

            def test_one(self):
                pass

            def test_two(self):
                pass

        result = unittest.TestResult()
        unittest.defaultTestLoader.loadTestsFromTestCase(Case).run(result)
        self.assertTrue(result.wasSuccessful())
        self.assertEqual(len(contexts), 2)
        self.assertIsNot(contexts[0], contexts[1])

    def test_native_unittest_setup_style_works(self):
        class Case(XBaseCase):
            def setUp(self):
                self.context["native"] = True

            def test_business(self):
                self.assertTrue(self.context["native"])

        result = unittest.TestResult()
        Case("test_business").run(result)
        self.assertTrue(result.wasSuccessful())


if __name__ == "__main__":
    unittest.main()
