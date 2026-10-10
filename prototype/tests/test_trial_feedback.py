"""选型试用反馈整改的回归测试：不能静默给出误导结果。

对应 docs/SUPPORT.md 里的约定：失败不被后来的跳过覆盖、收集错误不被过滤掉、
结束状态各出口一致、json 与 data 并存直接报错、跳过原因经过脱敏；以及 README 描述的演示路径可以真正跑通。
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REPO = os.path.dirname(ROOT)
sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

import xat  # noqa: E402
from xat import runner  # noqa: E402
from test_prototype import by_name, run_xat  # noqa: E402
from test_request_layer import EchoTestCase, case_ctx, write_case_dir  # noqa: E402

SECRET = "S3CR3T-MARK"


class TestFailureIsNeverOverwritten(unittest.TestCase):
    def test_skip_after_a_failure_does_not_turn_the_case_into_skipped(self):
        d = write_case_dir("""
            import xat
            class T(xat.TestCase):
                def test_a(self):
                    with self.subTest("first"):
                        self.fail("real failure")
                    self.skipTest("gave up afterwards")
        """)
        p, doc, junit = run_xat([d], cwd=d)
        rec = doc["cases"][0]
        self.assertEqual(rec["outcome"], "failed")               # 失败不会被后来的跳过改写
        self.assertEqual(p.returncode, runner.EXIT_FAILED, p.stderr)
        self.assertIn("real failure", rec["issues"][0]["message"])

    def test_error_is_not_downgraded_by_later_failure(self):
        r = runner.XatResult()
        rec = r._new_record("a.b")
        r._escalate(rec, "error")
        r._escalate(rec, "failed")
        r._escalate(rec, "skipped")
        r._escalate(rec, "passed")
        self.assertEqual(rec["outcome"], "error")

    def test_skip_reason_is_redacted(self):
        d = write_case_dir("""
            import unittest, xat
            class T(xat.TestCase):
                @unittest.skip("env not ready: token=%s")
                def test_a(self): pass
            class C(xat.TestCase):
                @classmethod
                def setUpClass(cls): raise unittest.SkipTest("needs password=%s")
                def test_b(self): pass
        """ % (SECRET, SECRET))
        p, doc, junit = run_xat([d], cwd=d)
        with open(junit, encoding="utf-8") as f:
            self.assertNotIn(SECRET, f.read())
        self.assertNotIn(SECRET, json.dumps(doc))
        self.assertNotIn(SECRET, p.stderr)
        self.assertEqual(sorted(c["outcome"] for c in doc["cases"]), ["skipped", "skipped"])


class TestCollectionErrorsDoNotVanish(unittest.TestCase):
    def make_dir(self):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "test_broken.py"), "w") as f:
            f.write("import module_that_does_not_exist_xyz\n")
        with open(os.path.join(d, "test_good.py"), "w") as f:
            f.write("import xat\nclass GoodTests(xat.TestCase):\n    def test_ok(self): pass\n")
        return d

    def test_k_filter_does_not_hide_a_file_that_failed_to_import(self):
        d = self.make_dir()
        p, doc, _ = run_xat([d], cwd=d, extra_args=["-k", "GoodTests"])
        self.assertEqual(p.returncode, runner.EXIT_ERROR, p.stderr)       # 坏文件不会因为 -k 变成绿色
        self.assertEqual(sorted(c["outcome"] for c in doc["cases"]), ["error", "passed"])

    def test_case_filter_does_not_hide_a_file_that_failed_to_import(self):
        d = self.make_dir()
        p, doc, _ = run_xat([d], cwd=d, extra_args=["--case", "test_good.GoodTests.test_ok"])
        self.assertEqual(p.returncode, runner.EXIT_ERROR, p.stderr)
        self.assertEqual(sorted(c["outcome"] for c in doc["cases"]), ["error", "passed"])


class TestEndStateConsistency(unittest.TestCase):
    def test_unwritable_events_file_is_reflected_in_json_and_exit_code(self):
        d = write_case_dir("""
            import xat
            class T(xat.TestCase):
                def test_a(self): pass
        """)
        res = os.path.join(d, "r.json")
        env = dict(os.environ, PYTHONPATH=ROOT, PYTHONIOENCODING="utf-8")
        p = subprocess.run([sys.executable, "-m", "xat", "run", d, "--result-json", res,
                            "--events", os.path.join(d, "no-such-dir", "e.jsonl")],
                           env=env, capture_output=True, text=True, encoding="utf-8", cwd=d, timeout=120)
        self.assertEqual(p.returncode, runner.EXIT_ARTIFACT, p.stderr)
        with open(res, encoding="utf-8") as f:
            doc = json.load(f)
        self.assertEqual(doc["run"]["exit_code"], p.returncode)           # JSON 与进程退出码一致，不自相矛盾
        self.assertIn("事件文件", doc["run"]["error"])

    def test_events_run_end_matches_json_and_exit_code_on_a_normal_run(self):
        d = write_case_dir("""
            import xat
            class T(xat.TestCase):
                def test_a(self): self.fail("x")
        """)
        events = os.path.join(d, "e.jsonl")
        p, doc, _ = run_xat([d], cwd=d, extra_args=["--events", events])
        with open(events, encoding="utf-8") as f:
            end = [json.loads(x) for x in f][-1]
        self.assertEqual((end["event"], end["exit_code"]), ("run_end", p.returncode))
        self.assertEqual(doc["run"]["exit_code"], p.returncode)


class TestJsonAndDataTogether(EchoTestCase):
    def test_both_json_and_data_is_an_error_and_nothing_is_sent(self):
        server, url = self.start_echo()
        with case_ctx():
            svc = xat.Service(base_url=url, trace_header=None)
            with self.assertRaises(ValueError) as cm:
                svc.request("POST", "/x", json={"a": 1}, data=b"raw")
        self.assertIn("二选一", str(cm.exception))
        self.assertEqual(server.hits, [])

    def test_prepare_that_forgets_to_clear_json_is_caught(self):
        server, url = self.start_echo()

        class Forgetful(xat.Service):
            trace_header = None

            def prepare(self, req):
                req.data = b"signed-body"           # 忘了把 req.json 置空
                return req

        with case_ctx():
            with self.assertRaises(ValueError):
                Forgetful(base_url=url).request("POST", "/x", json={"a": 1})
        self.assertEqual(server.hits, [])


class TestTrialPath(unittest.TestCase):
    """README 描述的"30 分钟上手"路径必须真的能跑通。"""

    def test_demo_script_runs_green_then_detects_the_injected_defect(self):
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        p = subprocess.run([sys.executable, os.path.join(ROOT, "examples", "demo.py")],
                           env=env, capture_output=True, text=True, encoding="utf-8", timeout=180)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("演示符合预期", p.stdout)
        self.assertIn("100 != 200", p.stderr)                  # 失败诊断里有具体的差异和请求链
        self.assertIn("请求链", p.stderr)

    def test_example_server_can_be_started_by_hand_with_a_defect(self):
        import socket
        import time
        import urllib.request
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        proc = subprocess.Popen([sys.executable, os.path.join(ROOT, "examples", "order_service.py"),
                                 "--port", str(port), "--token", "demo-token", "--defect", "wrong_total"],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
        self.addCleanup(proc.wait)
        self.addCleanup(proc.terminate)
        self.assertIn("已启动", proc.stdout.readline())
        url = "http://127.0.0.1:%d" % port
        env = dict(os.environ, PYTHONPATH=ROOT, PYTHONIOENCODING="utf-8", ORDER_TOKEN="demo-token")
        env.pop("XAT_ORDERS_BASE_URL", None)
        cfg = os.path.join(tempfile.mkdtemp(), "xat.toml")
        with open(cfg, "w") as f:
            f.write('[default.orders]\nbase_url = "%s"\n[env.local.orders]\nbase_url = "%s"\n' % (url, url))
        for _ in range(50):                                     # 等服务可连接
            try:
                urllib.request.urlopen(url, timeout=0.2)
            except urllib.error.HTTPError:
                break
            except OSError:
                time.sleep(0.1)
        r = subprocess.run([sys.executable, "-m", "xat", "run", os.path.join(ROOT, "examples", "biz_orders"),
                            "--config", cfg, "--env", "local"],
                           env=env, capture_output=True, text=True, encoding="utf-8", timeout=120)
        self.assertEqual(r.returncode, runner.EXIT_FAILED, r.stderr)       # 配置文件路径 + 缺陷模式都按文档工作
        self.assertIn("2 件 A-1 的订单总价", r.stderr)

    def test_repository_has_license_and_readme_and_docs(self):
        for rel in ("LICENSE", "README.md", "docs/INTEGRATION.md", "docs/SUPPORT.md"):
            self.assertTrue(os.path.getsize(os.path.join(REPO, rel)) > 0, rel)
        with open(os.path.join(REPO, "LICENSE"), encoding="utf-8") as f:
            self.assertIn("xat contributors", f.read())


if __name__ == "__main__":
    unittest.main()
