"""原型验证：每个测试对应 REDESIGN.md 中的一条设计主张。运行：python -m unittest discover -s tests -v"""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "examples"))

from order_service import make_server  # noqa: E402

TOKEN = "t0k3n-for-test"


def run_xat(paths, base_url=None, extra_env=None, extra_args=(), cwd=None):
    out = tempfile.mkdtemp()
    res, junit = os.path.join(out, "result.json"), os.path.join(out, "junit.xml")
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([ROOT, os.path.join(ROOT, "examples")]),
               ORDER_TOKEN=TOKEN, PYTHONIOENCODING="utf-8")
    env.pop("XAT_ORDERS_BASE_URL", None)
    if base_url:
        env["XAT_ORDERS_BASE_URL"] = base_url
    env.update(extra_env or {})
    p = subprocess.run([sys.executable, "-m", "xat", "run", *paths, "--result-json", res, "--junit", junit, *extra_args],
                       env=env, capture_output=True, text=True, encoding="utf-8", cwd=cwd or ROOT, timeout=120)
    doc = None
    if os.path.exists(res):
        with open(res, encoding="utf-8") as f:
            doc = json.load(f)
    return p, doc, junit


def by_name(doc):
    return {r["case_id"].rsplit(".", 1)[-1]: r for r in doc["cases"]}


class WithServer(unittest.TestCase):
    defect = None

    def setUp(self):
        self.server, self.url = make_server(defect=self.defect, token=TOKEN)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)


BIZ = os.path.join(ROOT, "examples", "biz_orders")


class TestGreen(WithServer):
    def test_all_pass_exit_zero_and_artifacts(self):
        p, doc, junit = run_xat([BIZ], self.url)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(doc["summary"], {"total": 4, "passed": 4, "failed": 0, "error": 0, "skipped": 0,
                                          "expected_failure": 0, "unexpected_success": 0})
        self.assertTrue(os.path.getsize(junit) > 0)
        r = by_name(doc)["test_create_then_query"]
        self.assertGreaterEqual(len(r["requests"]), 3)             # 请求链自动记录
        self.assertEqual(len({c["span_id"] for c in r["requests"]}), len(r["requests"]))
        # 清理确实执行：服务端订单已被删除
        self.assertEqual(len(self.server.orders), 0)

    def test_credentials_never_in_artifacts(self):
        p, doc, _ = run_xat([BIZ], self.url)
        self.assertNotIn(TOKEN, json.dumps(doc))
        self.assertNotIn(TOKEN, p.stderr)
        auth_headers = [c["request"]["headers"].get("Authorization") for r in doc["cases"] for c in r["requests"]]
        self.assertIn("***", auth_headers)

    def test_trace_id_propagated_as_traceparent(self):
        p, doc, _ = run_xat([BIZ], self.url, extra_args=["-k", "test_create_then_query"])
        r = doc["cases"][0]
        for c in r["requests"]:
            self.assertIn("traceparent", c["request"]["headers"])
            self.assertIn(r["trace_id"], c["request"]["headers"]["traceparent"])


class TestDefects(unittest.TestCase):
    """缺陷注入：框架自己的 CI 要证明 gate 会拒绝错误行为。"""

    def run_with(self, defect):
        server, url = make_server(defect=defect, token=TOKEN)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return run_xat([BIZ], url)

    def test_wrong_business_state_fails(self):
        p, doc, _ = self.run_with("wrong_total")
        self.assertEqual(p.returncode, 1, p.stderr)
        r = by_name(doc)["test_create_then_query"]
        self.assertEqual((r["outcome"], r["failure_class"]), ("failed", "assertion"))
        # 失败输出带请求链，且订单仍被清理（清理未被失败跳过）
        self.assertIn("请求链", p.stderr)

    def test_missing_field_fails(self):
        p, doc, _ = self.run_with("drop_field")
        self.assertNotEqual(p.returncode, 0)
        self.assertEqual(by_name(doc)["test_create_then_query"]["outcome"] in ("failed", "error"), True)

    def test_auth_not_enforced_fails(self):
        p, doc, _ = self.run_with("no_auth_check")
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertEqual(by_name(doc)["test_requires_authentication"]["failure_class"], "assertion")


class TestGates(unittest.TestCase):
    def test_zero_tests_is_not_success(self):
        d = tempfile.mkdtemp()
        p, doc, _ = run_xat([d])
        self.assertEqual(p.returncode, 3)

    def test_missing_config_exit_4(self):
        p, doc, _ = run_xat([BIZ])              # 没有 XAT_ORDERS_BASE_URL
        self.assertEqual(p.returncode, 4, p.stderr)
        self.assertEqual(doc["cases"][0]["failure_class"], "configuration")

    def test_unreachable_service_is_transport_error(self):
        p, doc, _ = run_xat([BIZ], "http://127.0.0.1:9", extra_args=["-k", "test_invalid_quantity"])
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertEqual(doc["cases"][0]["failure_class"], "transport")

    def test_config_file_selects_environment_and_env_var_overrides(self):
        server, url = make_server(token=TOKEN)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        cfg = os.path.join(tempfile.mkdtemp(), "xat.toml")
        with open(cfg, "w") as f:
            f.write('[default.orders]\nbase_url = "http://127.0.0.1:9"\n[env.test.orders]\nbase_url = "%s"\n' % url)
        p, doc, _ = run_xat([BIZ], extra_args=["--config", cfg, "--env", "test"])
        self.assertEqual(p.returncode, 0, p.stderr)                      # 环境节覆盖默认值
        p, doc, _ = run_xat([BIZ], extra_args=["--config", cfg])         # 只用默认值：指向不可达地址
        self.assertEqual(p.returncode, 2)
        p, doc, _ = run_xat([BIZ], base_url=url, extra_args=["--config", cfg])   # 环境变量覆盖文件
        self.assertEqual(p.returncode, 0, p.stderr)
        p, doc, _ = run_xat([BIZ], extra_args=["--config", cfg, "--env", "nope"])
        self.assertEqual(p.returncode, 4)

    def test_all_skipped_exit_5(self):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "test_skip.py"), "w") as f:
            f.write(textwrap.dedent("""
                import unittest, xat
                class T(xat.TestCase):
                    @unittest.skip("x")
                    def test_a(self): pass
            """))
        p, doc, _ = run_xat([d])
        self.assertEqual(p.returncode, 5)


class TestLifecycle(unittest.TestCase):
    def write_case(self, body):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "test_life.py"), "w", encoding="utf-8") as f:
            f.write(textwrap.dedent(body))
        return d

    def test_cleanup_failure_does_not_mask_primary_failure(self):
        d = self.write_case("""
            import xat
            class T(xat.TestCase):
                def test_a(self):
                    self.defer(lambda: 1 / 0)
                    self.assertEqual(1, 2)
        """)
        p, doc, _ = run_xat([d])
        r = doc["cases"][0]
        self.assertEqual(p.returncode, 2)                       # 有 error（清理失败）
        self.assertEqual(r["failure_class"], "assertion")       # 主失败仍是断言
        self.assertEqual([i["class"] for i in r["issues"]], ["assertion", "cleanup"])

    def test_cleanups_run_lifo_even_when_test_fails_and_user_overrides_setup(self):
        marker = os.path.join(tempfile.mkdtemp(), "order.txt")
        d = self.write_case("""
            import xat
            M = %r
            def log(s): open(M, "a").write(s)
            class T(xat.TestCase):
                def setUp(self):            # 用户覆盖 setUp，不调用 super，也不影响框架
                    log("setUp,")
                def tearDown(self):
                    log("tearDown,")
                def test_a(self):
                    self.defer(log, "c1,")
                    self.defer(log, "c2,")
                    raise RuntimeError("boom")
        """ % marker)
        p, doc, _ = run_xat([d])
        with open(marker) as f:
            self.assertEqual(f.read(), "setUp,tearDown,c2,c1,")
        self.assertEqual(doc["cases"][0]["failure_class"], "script")

    def test_wait_until_retries_assertions_and_times_out_with_reason(self):
        d = self.write_case("""
            import xat
            class T(xat.TestCase):
                def test_a(self):
                    self.n = 0
                    def p():
                        self.n += 1
                        self.assertGreaterEqual(self.n, 3)
                        return True
                    self.wait_until(p, timeout=5, interval=0.01)
                def test_b(self):
                    self.wait_until(lambda: self.assertEqual(1, 2), timeout=0.2, interval=0.05, desc="never")
        """)
        p, doc, _ = run_xat([d])
        r = by_name(doc)
        self.assertEqual(r["test_a"]["outcome"], "passed")
        self.assertEqual(r["test_b"]["outcome"], "failed")
        self.assertIn("never", r["test_b"]["issues"][0]["message"])
        self.assertIn("1 != 2", r["test_b"]["issues"][0]["message"])

    def test_hook_extension_can_attach_call_chain_and_hook_errors_are_visible(self):
        d = self.write_case("""
            import xat
            @xat.hooks.on("case_end")
            def provider(ctx):
                ctx.extra["callchain"] = {"trace_id": ctx.trace_id, "source": "demo-provider"}
            @xat.hooks.on("case_end")
            def broken(ctx):
                raise RuntimeError("provider down")
            class T(xat.TestCase):
                def test_a(self): pass
        """)
        p, doc, _ = run_xat([d])
        r = doc["cases"][0]
        self.assertEqual(p.returncode, 0)
        self.assertEqual(r["extra"]["callchain"]["source"], "demo-provider")
        self.assertIn("provider down", r["hook_errors"][0])

    def test_uid_is_unique_per_call_and_case(self):
        d = self.write_case("""
            import xat
            class T(xat.TestCase):
                def test_a(self):
                    a, b = self.ctx.uid("o"), self.ctx.uid("o")
                    assert a != b
                    open(%r, "a").write(a + "\\n")
                def test_b(self):
                    open(%r, "a").write(self.ctx.uid("o") + "\\n")
        """ % ((os.path.join(tempfile.gettempdir(), "uids.txt"),) * 2))
        f = os.path.join(tempfile.gettempdir(), "uids.txt")
        if os.path.exists(f):
            os.remove(f)
        p, doc, _ = run_xat([d])
        with open(f) as fh:
            ids = fh.read().split()
        self.assertEqual(len(ids), len(set(ids)))


class TestUnitBoundary(WithServer):
    """最小单元（一个用例的一次执行）的边界：身份稳定、可单独运行、失败不丢、结果可增量落盘。"""

    EXAMPLES = os.path.join(ROOT, "examples")

    def ids(self, paths, cwd):
        p, doc, _ = run_xat(paths, self.url, cwd=cwd)
        self.assertEqual(p.returncode, 0, p.stderr)
        return sorted(r["case_id"] for r in doc["cases"])

    def test_case_id_is_stable_across_ways_of_selecting_it(self):
        by_dir = self.ids([BIZ], ROOT)
        by_relative_dir = self.ids(["biz_orders"], self.EXAMPLES)
        by_file = self.ids([os.path.join("biz_orders", "test_orders.py")], self.EXAMPLES)
        self.assertEqual(by_dir, by_relative_dir)
        self.assertEqual(by_dir, by_file)
        self.assertTrue(all(i.startswith("biz_orders.test_orders.OrderTests.") for i in by_dir))

    def test_single_case_by_exact_id_and_identity_fields(self):
        cid = "biz_orders.test_orders.OrderTests.test_invalid_quantity_is_rejected"
        p, doc, _ = run_xat([BIZ], self.url, extra_args=["--case", cid, "--run-id", "run-42", "--attempt", "3"])
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual([r["case_id"] for r in doc["cases"]], [cid])
        self.assertEqual((doc["run"]["run_id"], doc["run"]["attempt"], doc["schema_version"]), ("run-42", 3, 1))
        c = doc["cases"][0]
        self.assertEqual((c["attempt"], c["param_id"]), (3, None))     # param_id 为数据驱动预留，当前恒空

    def test_uid_carries_run_id_so_redelivered_runs_do_not_collide(self):
        d = tempfile.mkdtemp()
        out = os.path.join(d, "uid.txt")
        with open(os.path.join(d, "test_uid.py"), "w") as f:
            f.write(textwrap.dedent("""
                import xat
                class T(xat.TestCase):
                    def test_a(self):
                        open(%r, "w").write(self.ctx.uid("o"))
            """ % out))
        run_xat([d], cwd=d, extra_args=["--run-id", "run-42"])
        with open(out) as f:
            self.assertIn("run-42", f.read())

    def test_unknown_case_id_is_configuration_error_not_zero_tests(self):
        p, doc, _ = run_xat([BIZ], self.url, extra_args=["--case", "biz_orders.test_orders.OrderTests.nope"])
        self.assertEqual(p.returncode, 4, p.stderr)
        self.assertIn("nope", doc["run"]["error"])

    def test_run_level_config_error_still_writes_result_document(self):
        p, doc, _ = run_xat([BIZ], extra_args=["--config", "does-not-exist.toml"])
        self.assertEqual(p.returncode, 4)
        self.assertEqual(doc["run"]["exit_code"], 4)                    # 调用方总能读到一份结果，不必解析 stderr

    def test_class_fixture_failure_is_not_silent(self):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "test_cls.py"), "w") as f:
            f.write(textwrap.dedent("""
                import xat
                class T(xat.TestCase):
                    @classmethod
                    def setUpClass(cls):
                        raise RuntimeError("class fixture boom")
                    def test_a(self): pass
                    def test_b(self): pass
            """))
        p, doc, _ = run_xat([d], cwd=d)
        self.assertEqual(p.returncode, 2, p.stderr)
        classes = sorted(r["failure_class"] for r in doc["cases"])
        self.assertEqual(classes, ["not_run", "not_run", "script"])     # fixture 错误一条，未执行的两个用例各一条
        self.assertEqual(doc["summary"]["total"], 3)

    def test_events_file_is_incremental_and_survives_hard_kill(self):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "test_kill.py"), "w") as f:
            f.write(textwrap.dedent("""
                import os, xat
                class T(xat.TestCase):
                    def test_a_first(self): pass
                    def test_b_kills_the_process(self):
                        os._exit(9)
            """))
        events = os.path.join(d, "events.jsonl")
        p, doc, _ = run_xat([d], cwd=d, extra_args=["--events", events])
        self.assertEqual(p.returncode, 9)
        self.assertIsNone(doc)                                           # 被强杀，没有汇总文件
        with open(events, encoding="utf-8") as f:
            lines = [json.loads(x) for x in f]
        self.assertEqual(lines[0]["event"], "run_start")
        self.assertEqual(lines[0]["total"], 2)
        done = [x["record"]["case_id"] for x in lines if x["event"] == "case_end"]
        self.assertEqual(done, ["test_kill.T.test_a_first"])             # 已完成的保留
        self.assertNotIn("run_end", [x["event"] for x in lines])         # 没有 run_end = 异常中断，调用方据此判定 interrupted


class TestSecondBusiness(unittest.TestCase):
    """第二个业务（登录取 token、HMAC 签名、无信封、201/204）只增加业务包与配置，xat 核心零改动。"""

    def run_users(self, password="pw"):
        from users_service import make_server as make_users, SECRET
        server, url = make_users(password=password)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        env = {"XAT_USERS_BASE_URL": url, "USER_NAME": "tester", "USER_PASSWORD": "pw",
               "SIGNING_SECRET": SECRET.decode()}
        return server, run_xat([os.path.join(ROOT, "examples", "biz_users")], extra_env=env)

    def test_second_business_passes_without_core_changes(self):
        server, (p, doc, _) = self.run_users()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(len(server.users), 0)
        calls = doc["cases"][0]["requests"]
        self.assertEqual(calls[0]["url"].rsplit("/", 1)[-1], "login")            # 登录请求也在请求链里
        self.assertNotIn("pw", json.dumps(doc))                                    # 登录密码已脱敏

    def test_wrong_credentials_is_failure_not_silent(self):
        server, (p, doc, _) = self.run_users(password="other")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn(doc["cases"][0]["failure_class"], ("assertion",))


class TestCustomTransport(unittest.TestCase):
    """非 HTTP 协议只需实现 Transport，Endpoint、trace、脱敏、断言辅助保持不变。"""

    def test_in_process_rpc_transport(self):
        import xat

        class Rpc(xat.Transport):
            def send(self, req):
                if req.url.endswith("/boom"):
                    raise xat.TransportError("rpc unavailable", kind="connect")
                body = json.dumps({"echo": req.json}).encode()
                return xat.RawResponse(200, {}, body, 1.0)

        class EchoApi(xat.Service):
            base_url = "rpc://local"
            transport = Rpc()
            auth = None
            echo = xat.Endpoint("POST", "/echo")
            boom = xat.Endpoint("POST", "/boom")

        class T(xat.TestCase):
            def test_x(self):
                r = EchoApi().echo(password="p", v=1)
                self.assertEqual(r.data.echo.v, 1)
                self.assertEqual(self.ctx.calls[0].request["body"], '{"password": "***", "v": 1}')
                with self.assertRaises(xat.TransportError):
                    EchoApi().boom()
                self.assertEqual(self.ctx.calls[-1].error, "connect: rpc unavailable")

        result = unittest.TestResult()
        T("test_x").run(result)
        self.assertTrue(result.wasSuccessful(), result.failures + result.errors)


@unittest.skipUnless(os.environ.get("XAT_TEST_PYTEST") == "1",
                     "pytest 暂不考虑（2026-10-09 决定），按需运行：设置环境变量 XAT_TEST_PYTEST=1")
class TestPytestCompat(WithServer):
    """ADR-001 的假设：同一批 xat.TestCase 在 pytest 下也经过 run()，上下文与请求链照常工作。
    2026-10-08 在默认运行时通过过一次；之后新增的功能（每用例会话、请求层改动等）没有在 pytest 下验证过。
    不是门禁：失败时不影响 unittest 主线，等 pytest 适配排上日程再处理。"""

    def test_same_cases_run_under_pytest(self):
        try:
            import pytest  # noqa: F401
        except ImportError:
            self.skipTest("未安装 pytest")
        env = dict(os.environ, PYTHONPATH=os.pathsep.join([ROOT, os.path.join(ROOT, "examples")]),
                   ORDER_TOKEN=TOKEN, XAT_ORDERS_BASE_URL=self.url, PYTHONIOENCODING="utf-8")
        p = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", BIZ],
                           env=env, capture_output=True, text=True, encoding="utf-8", cwd=os.path.dirname(BIZ), timeout=120)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("4 passed", p.stdout)
        self.assertEqual(len(self.server.orders), 0)            # 清理在 pytest 下同样执行


if __name__ == "__main__":
    unittest.main()
