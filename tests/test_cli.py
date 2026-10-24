"""从真实子进程验证发现、失败退出码与本地业务闭环。"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import threading
import unittest

from demo.server import make_server

ROOT = Path(__file__).resolve().parents[1]


class CliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def write(self, name, source):
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(source), encoding="utf-8")
        return path

    def run_cli(self, path, *args):
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        env.pop("PYTHONPATH", None)
        proc = subprocess.run([sys.executable, "-m", "xat", str(path), *args, "--json-report", str(self.folder/"cli-result.json")],
                              cwd=self.folder, env=env, capture_output=True,
                              text=True, encoding="utf-8", timeout=20)

        proc.report = json.loads((self.folder/"cli-result.json").read_text()) if (self.folder/"cli-result.json").exists() else None
        return proc

    def test_directory_and_single_file_with_relative_import(self):
        self.write("business/__init__.py", "")
        self.write("business/helper.py", "VALUE = 42\n")
        file = self.write("business/test_one.py", """
            from xat import BaseCase
            from .helper import VALUE
            class Case(BaseCase):
                def test_value(self): self.assertEqual(VALUE, 42)
        """)
        self.write("business/test_two.py", """
            from xat import BaseCase
            class Other(BaseCase):
                def test_other(self): pass
        """)
        for path, count in [(file, 1), (file.parent, 2)]:
            with self.subTest(path=path):
                p = self.run_cli(path, "-v")
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertIn("方法结果：%d" % count, p.stderr)

    def test_assertion_failure_and_cleanup_failure_both_survive(self):
        file = self.write("test_case.py", """
            from xat import BaseCase
            class Case(BaseCase):
                def test_business(self): self.fail("business defect")
                def teardown(self, context): raise RuntimeError("cleanup defect")
        """)
        p = self.run_cli(file)
        self.assertEqual(p.returncode, 1)
        self.assertIn("business defect", p.stderr)
        self.assertIn("cleanup defect", p.stderr)

    def test_failure_followed_by_skip_is_still_failure(self):
        file = self.write("test_case.py", """
            from xat import BaseCase
            class Case(BaseCase):
                def test_business(self): self.fail("real failure")
                def teardown(self, context): self.skipTest("cleanup unavailable")
        """)
        p = self.run_cli(file)
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertIn("real failure", p.stderr)

    def test_import_error_is_not_silently_ignored(self):
        self.write("test_broken.py", "import missing_dependency_xat_trial\n")
        p = self.run_cli(self.folder)
        self.assertEqual(p.returncode, 1)
        self.assertIn("missing_dependency_xat_trial", p.stderr)

    def test_missing_path_and_empty_directory_have_distinct_nonzero_codes(self):
        self.assertEqual(self.run_cli(self.folder / "missing.py").returncode, 2)
        self.assertEqual(self.run_cli(self.folder).returncode, 3)

    def test_subtest_skips_are_visible_using_unittest_semantics(self):
        file = self.write("test_case.py", """
            from xat import BaseCase
            class Case(BaseCase):
                def test_business(self):
                    for n in range(2):
                        with self.subTest(n=n): self.skipTest("not configured")
        """)
        p = self.run_cli(file, "-v")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.report["counts"]["skipped"], 2)
        self.assertIn("not configured", p.stderr)

    def test_expected_failure_and_unexpected_success(self):
        for statement, code, message in [("self.fail('known')", 0, "expected_failure"),
                                          ("pass", 1, "unexpected_success")]:
            with self.subTest(statement=statement):
                file = self.write("test_case.py", """
                    import unittest
                    from xat import BaseCase
                    class Case(BaseCase):
                        @unittest.expectedFailure
                        def test_business(self): %s
                """ % statement)
                p = self.run_cli(file)
                self.assertEqual(p.returncode, code, p.stderr)
                self.assertIn(message, p.stderr)

    def test_class_fixture_skip_and_failure(self):
        for statement, code, message in [("raise unittest.SkipTest('no env')", 0, "no env"),
                                          ("raise RuntimeError('fixture broken')", 1, "fixture broken")]:
            with self.subTest(statement=statement):
                file = self.write("test_case.py", """
                    import unittest
                    from xat import BaseCase
                    class Case(BaseCase):
                        @classmethod
                        def setUpClass(cls): %s
                        def test_business(self): pass
                """ % statement)
                p = self.run_cli(file)
                self.assertEqual(p.returncode, code, p.stderr)
                self.assertIn(message, p.stderr)

    def test_custom_discovery_pattern(self):
        self.write("check_order.py", """
            from xat import BaseCase
            class Case(BaseCase):
                def test_business(self): pass
        """)
        p = self.run_cli(self.folder, "-p", "check*.py")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("方法结果：1", p.stderr)

    def test_demo_passes_detects_a_defect_and_cleans_resources(self):
        for wrong_total, code, concurrent in [(False, 0, 1), (True, 1, 1),
                                               (False, 0, 3), (True, 1, 3)]:
            with self.subTest(wrong_total=wrong_total, concurrent=concurrent):
                server = make_server(port=0, wrong_total=wrong_total)
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    env = dict(os.environ, PYTHONIOENCODING="utf-8",
                               XAT_DEMO_URL="http://127.0.0.1:%d" % server.server_address[1])
                    env.pop("PYTHONPATH", None)
                    p = subprocess.run([sys.executable, "-m", "xat", str(ROOT / "demo"), "-v",
                                        "-c", str(concurrent)],
                                       cwd=self.folder, env=env, capture_output=True,
                                       text=True, encoding="utf-8", timeout=20)
                    self.assertEqual(p.returncode, code, p.stderr)
                    self.assertIn("方法结果：10", p.stderr)
                    self.assertEqual(server.orders, {})
                    if wrong_total:
                        self.assertIn("100 != 200", p.stderr)
                finally:
                    server.shutdown()
                    server.server_close()
                    thread.join()


if __name__ == "__main__":
    unittest.main()
