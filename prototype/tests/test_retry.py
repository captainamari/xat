"""重试装饰器 xat.retry 的测试。等待时间通过替换 xat.retrying._sleep 记录，不真等待。"""
import os
import socket
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import xat  # noqa: E402
from test_request_layer import EchoTestCase, case_ctx  # noqa: E402


class FakeResponse:
    def __init__(self, status_code):
        self.status_code = status_code


class RetryTestCase(EchoTestCase):
    def setUp(self):
        self.sleeps = []
        old = xat.retrying._sleep
        xat.retrying._sleep = self.sleeps.append
        self.addCleanup(setattr, xat.retrying, "_sleep", old)


class TestRetryByStatus(RetryTestCase):
    def test_default_does_not_retry_any_status(self):
        calls = []

        @xat.retry()
        def f():
            calls.append(1)
            return FakeResponse(503)

        self.assertEqual(f().status_code, 503)
        self.assertEqual(len(calls), 1)

    def test_retries_listed_status_then_returns_success(self):
        seq = iter([503, 502, 200])

        @xat.retry(on_status=(502, 503))
        def f():
            return FakeResponse(next(seq))

        self.assertEqual(f().status_code, 200)
        self.assertEqual(self.sleeps, [1.0, 2.0])               # 指数退避：1、2

    def test_exhausted_returns_last_response_instead_of_raising(self):
        calls = []

        @xat.retry(tries=3, on_status=(503,))
        def f():
            calls.append(1)
            return FakeResponse(503)

        self.assertEqual(f().status_code, 503)                   # 可继续断言
        self.assertEqual(len(calls), 3)                          # tries 含第一次
        self.assertEqual(len(self.sleeps), 2)                    # 最后一次之后不再等待

    def test_unlisted_status_and_non_response_results_are_not_retried(self):
        calls = []

        @xat.retry(on_status=(503,))
        def f(value):
            calls.append(1)
            return value

        self.assertEqual(f(FakeResponse(500)).status_code, 500)
        self.assertEqual(f("plain"), "plain")
        self.assertEqual(f(None), None)
        self.assertEqual(len(calls), 3)

    def test_real_requests_each_attempt_is_a_row_in_the_request_chain(self):
        server, url = self.start_echo()

        @xat.retry(tries=3, on_status=(503,))
        def probe(svc):
            return svc.request("GET", "/status/503")

        with case_ctx() as ctx:
            r = probe(xat.Service(base_url=url, trace_header=None))
            self.assertEqual(r.status_code, 503)
            self.assertEqual([c.seq for c in ctx.calls], [1, 2, 3])
        self.assertEqual(len(server.hits), 3)


class TestRetryByError(RetryTestCase):
    def test_default_retries_connect_failure_only(self):
        seq = [xat.TransportError("x", kind="connect"), xat.TransportError("x", kind="connect"), "ok"]

        @xat.retry()
        def connect_then_ok():
            v = seq.pop(0)
            if isinstance(v, Exception):
                raise v
            return v

        self.assertEqual(connect_then_ok(), "ok")

        calls = []

        @xat.retry()
        def timeout():
            calls.append(1)
            raise xat.TransportError("t", kind="timeout")

        with self.assertRaises(xat.TransportError):
            timeout()
        self.assertEqual(len(calls), 1)                          # 超时的请求可能已被处理，默认不重试

    def test_explicit_on_error_includes_timeouts_and_reraises_when_exhausted(self):
        calls = []

        @xat.retry(tries=2, on_error=xat.TransportError)
        def timeout():
            calls.append(1)
            raise xat.TransportError("t", kind="timeout")

        with self.assertRaises(xat.TransportError):
            timeout()
        self.assertEqual(len(calls), 2)

    def test_other_exceptions_pass_through_immediately(self):
        calls = []

        @xat.retry()
        def f():
            calls.append(1)
            raise xat.ExpectationError("bad")

        with self.assertRaises(xat.ExpectationError):
            f()
        self.assertEqual(len(calls), 1)

    def test_real_connect_failure_is_retried_by_the_decorator(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        calls = []

        @xat.retry(tries=2)
        def f():
            calls.append(1)
            return xat.Service(base_url="http://127.0.0.1:%d" % port, trace_header=None).request("GET", "/x")

        with case_ctx():
            with self.assertRaises(xat.TransportError):
                f()
        self.assertEqual(len(calls), 2)


class TestRetryGuards(RetryTestCase):
    def test_backoff_is_capped_by_max_delay(self):
        @xat.retry(tries=5, delay=1, backoff=10, max_delay=5, on_status=(503,))
        def f():
            return FakeResponse(503)

        f()
        self.assertEqual(self.sleeps, [1, 5, 5, 5])

    def test_tries_one_means_no_retry(self):
        calls = []

        @xat.retry(tries=1, on_status=(503,))
        def f():
            calls.append(1)
            return FakeResponse(503)

        f()
        self.assertEqual(len(calls), 1)

    def test_invalid_arguments_are_rejected_at_decoration_time(self):
        for kwargs in ({"tries": 0}, {"tries": 1.5}, {"delay": -1}, {"backoff": 0.5}):
            with self.assertRaises(xat.ConfigError, msg=kwargs):
                xat.retry(**kwargs)

    def test_decorating_a_test_method_is_refused(self):
        with self.assertRaises(xat.ConfigError) as cm:
            @xat.retry()
            def test_create_and_check(self):
                pass
        self.assertIn("副作用", str(cm.exception))

    def test_wrapped_function_keeps_its_name_and_arguments(self):
        @xat.retry()
        def get_order(a, b=2):
            """doc"""
            return (a, b)

        self.assertEqual((get_order.__name__, get_order.__doc__), ("get_order", "doc"))
        self.assertEqual(get_order(1, b=3), (1, 3))


if __name__ == "__main__":
    unittest.main()
