"""真实子进程验证文件级并发、隔离、结果汇总及中断回收。"""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest


class ParallelTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def write(self, name, source):
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(source), encoding="utf-8")
        return path

    def run_cli(self, *args):
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        env.pop("PYTHONPATH", None)
        proc = subprocess.run([sys.executable, "-m", "xat", *map(str, args), "--parallel-scope", "file", "--json-report", str(self.folder/"cli-result.json")],
                              cwd=self.folder, env=env, capture_output=True,
                              text=True, encoding="utf-8", timeout=25)

        proc.report = json.loads((self.folder/"cli-result.json").read_text()) if (self.folder/"cli-result.json").exists() else None
        return proc

    def test_files_overlap_limit_is_respected_and_fixtures_run_once(self):
        for n in range(3):
            self.write(f"test_{n}.py", f'''
                import json, os, time
                from pathlib import Path
                from xat import BaseCase
                events = []
                def setUpModule(): events.append("module setup")
                def tearDownModule():
                    events.append("module teardown")
                    Path("events-{n}.json").write_text(json.dumps(events))
                class Case(BaseCase):
                    @classmethod
                    def setUpClass(cls): events.append("class setup")
                    @classmethod
                    def tearDownClass(cls): events.append("class teardown")
                    def setup(self, context):
                        self.addCleanup(events.append, "cleanup")
                    def test_a(self):
                        events.append("a")
                        Path("start-{n}").write_text(str(time.monotonic_ns()))
                        deadline = time.monotonic() + 8
                        while len(list(Path('.').glob('start-*'))) < 2:
                            if time.monotonic() > deadline: self.fail("files did not overlap")
                            time.sleep(0.02)
                        time.sleep(0.15)
                        Path("end-{n}").write_text(str(time.monotonic_ns()))
                        Path("pid-{n}").write_text(str(os.getpid()))
                    def test_b(self): events.append("b")
                    def teardown(self, context): events.append("teardown")
            ''')
        result = self.run_cli(".", "-c", 2, "-v")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.report["counts"]["tests"], 6)
        self.assertEqual(result.report["counts"]["failures"], 0)
        self.assertEqual(result.report["counts"]["errors"], 0)
        events = []
        pids = set()
        for n in range(3):
            events.extend([(int((self.folder/f"start-{n}").read_text()), 1),
                           (int((self.folder/f"end-{n}").read_text()), -1)])
            pids.add((self.folder/f"pid-{n}").read_text())
            self.assertEqual(json.loads((self.folder/f"events-{n}.json").read_text()),
                             ["module setup", "class setup", "a", "teardown", "cleanup",
                              "b", "teardown", "cleanup", "class teardown", "module teardown"])
        active = peak = 0
        for _, delta in sorted(events):
            active += delta
            peak = max(peak, active)
        self.assertEqual(peak, 2)
        self.assertEqual(len(pids), 3)

    def test_single_file_methods_stay_serial_with_high_concurrency(self):
        file = self.write("test_order.py", '''
            import os
            from xat import BaseCase
            events = []
            class Case(BaseCase):
                def test_a(self): events.append(os.getpid())
                def test_b(self): self.assertEqual(events, [os.getpid()])
        ''')
        p = self.run_cli(file, "-c", 8)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.report["counts"]["tests"], 2)

    def test_each_file_has_fresh_import_state(self):
        self.write("business/__init__.py", "")
        self.write("business/helper.py", "state = []")
        for n in range(3):
            self.write(f"business/test_{n}.py", '''
                from .helper import state
                from xat import BaseCase
                class Case(BaseCase):
                    def test_isolated(self):
                        self.assertEqual(state, [])
                        state.append(1)
            ''')
        p = self.run_cli("business", "-c", 2)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.report["counts"]["tests"], 3)
        self.assertEqual(p.report["counts"]["failures"], 0)
        self.assertEqual(p.report["counts"]["errors"], 0)

    def test_multiple_inputs_and_links_are_deduplicated_in_both_modes(self):
        file = self.write("cases/nested/test_once.py", '''
            from pathlib import Path
            from xat import BaseCase
            class Case(BaseCase):
                def test_once(self):
                    with Path("runs").open("a") as output: output.write("run\\n")
        ''')
        alias = self.folder / "test_alias.py"
        try:
            alias.symlink_to(file)
        except OSError:
            alias = file
        for concurrent in (1, 3):
            p = self.run_cli("cases", "cases/nested", file, alias, "-c", concurrent)
            self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual((self.folder/"runs").read_text(), "run\nrun\n")

    def test_invalid_inputs_are_rejected_before_executing_any_file(self):
        file = self.write("test_valid.py", "from pathlib import Path\nPath('EXECUTED').touch()")
        for args in ((file, "missing.py", "-c", 2), (file, "-c", 0),
                     (file, "-c", -1), (file, "-c", "oops")):
            p = self.run_cli(*args)
            self.assertEqual(p.returncode, 2, p.stderr)
        self.assertFalse((self.folder/"EXECUTED").exists())

    def test_import_error_does_not_prevent_other_files(self):
        bad = self.write("test_bad.py", 'raise RuntimeError("BROKEN_IMPORT")')
        self.write("test_good.py", '''
            from xat import BaseCase
            class Case(BaseCase):
                def test_good(self): pass
        ''')
        p = self.run_cli(".", "-c", 2, "-v")
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertIn(str(bad), p.stderr)
        self.assertIn("BROKEN_IMPORT", p.stderr)
        self.assertIn("test_good", p.stderr)
        self.assertEqual(p.report["counts"]["tests"], 1)
        self.assertEqual(p.report["counts"]["failures"], 0)
        self.assertEqual(p.report["counts"]["errors"], 1)

    def test_custom_pattern_and_explicit_nonmatching_file(self):
        file = self.write("check_order.py", '''
            from xat import BaseCase
            class Case(BaseCase):
                def test_order(self): pass
        ''')
        self.write("test_ignored.py", 'raise RuntimeError("WRONG_PATTERN")')
        for paths in ((".", "-p", "check*.py"), (file,)):
            p = self.run_cli(*paths, "-c", 2)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(p.report["counts"]["tests"], 1)
            self.assertNotIn("WRONG_PATTERN", p.stderr)

    def test_only_skips_and_expected_failures_are_successful(self):
        self.write("test_known.py", '''
            import unittest
            from xat import BaseCase
            class Case(BaseCase):
                @unittest.expectedFailure
                def test_known(self): self.fail("known")
                def test_skipped(self): self.skipTest("not ready")
        ''')
        p = self.run_cli(".", "-c", 2)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.report["counts"]["tests"], 2)
        self.assertEqual(p.report["counts"]["failures"], 0)
        self.assertEqual(p.report["counts"]["errors"], 0)
        self.assertEqual(p.report["counts"]["skipped"], 1)
        self.assertEqual(p.report["counts"]["expected_failures"], 1)

    def test_partial_setup_failure_still_releases_registered_resources(self):
        self.write("test_setup.py", '''
            from pathlib import Path
            from xat import BaseCase
            class Case(BaseCase):
                def setup(self, context):
                    resource = Path("RESOURCE")
                    resource.touch()
                    self.addCleanup(resource.unlink)
                    raise RuntimeError("SETUP_FAILED")
                def test_body(self): raise AssertionError("SHOULD_NOT_RUN")
        ''')
        p = self.run_cli(".", "-c", 2)
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertIn("SETUP_FAILED", p.stderr)
        self.assertFalse((self.folder/"RESOURCE").exists())

    def test_failures_errors_skips_and_expected_outcomes_are_not_lost(self):
        self.write("test_states.py", '''
            import unittest
            from xat import BaseCase
            class Case(BaseCase):
                def test_pass(self): pass
                def test_fail(self): self.fail("BUSINESS_FAIL")
                def test_error(self): raise ValueError("SCRIPT_ERROR")
                def test_skip(self): self.skipTest("NOT_CONFIGURED")
                @unittest.expectedFailure
                def test_expected(self): self.fail("KNOWN")
                @unittest.expectedFailure
                def test_unexpected(self): pass
                def test_subtests(self):
                    for n in range(2):
                        with self.subTest(n=n): self.skipTest("SUB_SKIP")
                def test_cleanup(self):
                    self.addCleanup(self.fail, "CLEANUP_FAIL")
                    self.fail("PRIMARY_FAIL")
        ''')
        p = self.run_cli(".", "-c", 2, "-v")
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertEqual(p.report["counts"]["tests"], 8)
        self.assertEqual(p.report["counts"]["failures"], 3)
        self.assertEqual(p.report["counts"]["errors"], 1)
        self.assertEqual(p.report["counts"]["skipped"], 3)
        self.assertEqual(p.report["counts"]["expected_failures"], 1)
        self.assertEqual(p.report["counts"]["unexpected_successes"], 1)
        self.assertEqual(p.report["counts"]["worker_errors"], 0)
        for text in ("BUSINESS_FAIL", "SCRIPT_ERROR", "CLEANUP_FAIL", "PRIMARY_FAIL"):
            self.assertIn(text, p.stderr)

    def test_class_fixture_failures_and_skips_with_zero_tests_run(self):
        for statement, status, summary in (("raise RuntimeError('CLASS_ERROR')", 1, "errors=1"),
                                           ("raise unittest.SkipTest('CLASS_SKIP')", 0, "skipped=1")):
            self.write("test_class.py", f'''
                import unittest
                from xat import BaseCase
                class Case(BaseCase):
                    @classmethod
                    def setUpClass(cls): {statement}
                    def test_not_run(self): pass
            ''')
            p = self.run_cli(".", "-c", 2)
            self.assertEqual(p.returncode, status, p.stderr)
            self.assertEqual(p.report["counts"]["tests"], 0)
            key, value = summary.split("=")
            self.assertEqual(p.report["counts"][key], int(value))

    def test_process_crash_is_failure_and_other_tasks_finish(self):
        self.write("test_crash.py", "import os\nos._exit(7)")
        self.write("test_ok.py", '''
            from pathlib import Path
            from xat import BaseCase
            class Case(BaseCase):
                def test_run(self): Path("FINISHED").touch()
        ''')
        p = self.run_cli(".", "-c", 2)
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertIn("退出码 7", p.stderr)
        self.assertEqual(p.report["counts"]["worker_errors"], 1)
        self.assertTrue((self.folder/"FINISHED").exists())

    def test_empty_and_plain_unittest_files_have_no_cases_exit(self):
        for source in ("", "import unittest\nclass Plain(unittest.TestCase):\n def test_a(self): pass"):
            self.write("test_empty.py", source)
            p = self.run_cli(".", "-c", 2)
            self.assertEqual(p.returncode, 3, p.stderr)
            self.assertIn("未发现测试用例", p.stderr)

    def test_output_is_grouped_and_log_options_apply_before_import(self):
        for n in range(2):
            self.write(f"test_{n}.py", f'''
                import sys
                from xat import BaseCase, get_logger
                get_logger("import{n}").debug("IMPORT_{n}")
                class Case(BaseCase):
                    def test_logging(self):
                        print("STDOUT_{n}")
                        print("STDERR_{n}", file=sys.stderr)
                        self.log.info("BODY_{n}")
            ''')
        for color in ("auto", "always", "never"):
            p = self.run_cli(".", "-c", 2, "--log-level", "DEBUG", "--log-style", "simple", "--color", color)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual("\033[" in p.stderr, color == "always")
            chunks = p.stderr.split("[运行汇总]")[0].split("\n=== ")[1:]
            self.assertEqual(len(chunks), 2)
            for chunk in chunks:
                n = 0 if "test_0.py ===" in chunk else 1
                for marker in (f"[import{n}] [DEBUG] IMPORT_{n}", f"STDOUT_{n}", f"STDERR_{n}", f"BODY_{n}"):
                    self.assertIn(marker, chunk)
                self.assertNotIn(f"BODY_{1-n}", chunk)

    @unittest.skipUnless(os.name == "posix", "信号回收验证需要 POSIX")
    def test_interrupt_stops_active_and_queued_tasks(self):
        for n in range(4):
            self.write(f"test_{n}.py", f'''
                import os, time
                from pathlib import Path
                from xat import BaseCase
                class Case(BaseCase):
                    def test_wait(self):
                        Path("pid-{n}").write_text(str(os.getpid()))
                        time.sleep(30)
            ''')
        p = subprocess.Popen([sys.executable, "-m", "xat", ".", "-c", "2"],
                             cwd=self.folder, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, encoding="utf-8")
        try:
            deadline = time.monotonic() + 10
            while len(list(self.folder.glob("pid-*"))) < 2:
                if time.monotonic() > deadline: self.fail("workers did not start")
                time.sleep(0.02)
            p.send_signal(signal.SIGINT)
            _, stderr = p.communicate(timeout=10)
            self.assertEqual(p.returncode, 130, stderr)
            self.assertIn("运行已中断", stderr)
            pid_files = list(self.folder.glob("pid-*"))
            self.assertEqual(len(pid_files), 2)
            for file in pid_files:
                with self.assertRaises(ProcessLookupError): os.kill(int(file.read_text()), 0)
        finally:
            if p.poll() is None:
                p.kill(); p.communicate(timeout=10)
            for file in self.folder.glob("pid-*"):
                try: os.kill(int(file.read_text()), signal.SIGKILL)
                except ProcessLookupError: pass
