"""结构化结果与原生 unittest 判定在真实 CLI/子进程中保持一致。"""
import copy
import io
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

from xat import CaseRunState, RunRequest, RunResult, run


class ResultTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def write(self, name, source):
        path = self.folder / name
        path.write_text(textwrap.dedent(source), encoding="utf-8")
        return path

    def execute(self, concurrent=1, paths=None, report=None):
        target = report or self.folder / f"report-{concurrent}.json"
        proc = subprocess.run([sys.executable, "-m", "xat", *(str(p) for p in (paths or [self.folder])),
                               "-c", str(concurrent), "--json-report", str(target)],
                              capture_output=True, text=True, timeout=20)
        self.assertTrue(target.exists(), proc.stderr)
        data = json.loads(target.read_text())
        result = RunResult.from_dict(data)
        self.assertEqual(proc.returncode, result.exit_code, proc.stderr)
        return result, proc

    def test_failure_and_cleanup_errors_survive_in_both_modes(self):
        self.write("test_one.py", '''
            from xat import BaseCase
            class Case(BaseCase):
                def test_one(self):
                    self.addCleanup(lambda: 1 / 0)
                    self.assertEqual(1, 2, 'business defect')
        ''')
        for concurrent in (1, 2):
            with self.subTest(concurrent=concurrent):
                report, _ = self.execute(concurrent)
                self.assertEqual(report.exit_code, 1)
                self.assertTrue(report.complete)
                self.assertEqual(report.counts["tests"], 1)
                self.assertEqual(report.counts["failures"], 1)
                self.assertEqual(report.counts["errors"], 1)
                case, = report.cases
                self.assertEqual(case.state, CaseRunState.SCRIPT_ERROR)
                self.assertEqual([i.code for i in case.issues], ["assertion_failed", "script_error"])
                self.assertIn("business defect", case.issues[0].traceback)
                self.assertIn("ZeroDivisionError", case.issues[1].traceback)
                self.assertGreaterEqual(case.duration, 0)

    def test_subtest_skip_xfail_and_unexpected_success(self):
        self.write("test_states.py", '''
            import unittest
            from xat import BaseCase
            class Case(BaseCase):
                def test_pass(self): pass
                @unittest.skip('not configured')
                def test_skip(self): pass
                @unittest.expectedFailure
                def test_expected(self): self.fail('known')
                @unittest.expectedFailure
                def test_unexpected(self): pass
                def test_sub(self):
                    with self.subTest(n=1): self.fail('first failure')
                    with self.subTest(n=2): self.skipTest('later skip')
        ''')
        snapshots = []
        for concurrent in (1, 2):
            report, _ = self.execute(concurrent)
            states = {c.case_id.rsplit('.', 1)[-1]: (c.state.name if c.state is not None else c.execution) for c in report.cases}
            self.assertEqual(states, dict(test_pass='SUCCESS', test_skip='skipped',
                                         test_expected='expected_failure', test_unexpected='ASSERT_ERROR',
                                         test_sub='ASSERT_ERROR'))
            sub = next(c for c in report.cases if c.case_id.endswith('test_sub'))
            self.assertEqual([i.scope for i in sub.issues], ['subtest', 'subtest'])
            self.assertEqual(report.counts['skipped'], 2)
            snapshots.append(report.counts)
        self.assertEqual(*snapshots)

    def test_fixture_and_import_errors_are_not_method_results(self):
        self.write('test_import.py', 'raise RuntimeError("import broken")')
        self.write('test_fixture.py', '''
            from xat import BaseCase
            class Case(BaseCase):
                @classmethod
                def setUpClass(cls): raise RuntimeError('fixture broken')
                def test_unused(self): pass
        ''')
        for concurrent in (1, 2):
            report, _ = self.execute(concurrent)
            self.assertEqual(report.cases, [])
            self.assertEqual({i.scope for i in report.issues}, {'fixture', 'import'})
            self.assertEqual(report.counts['errors'], 2)
            self.assertEqual(report.exit_code, 1)

    def test_all_skips_and_empty_suite_keep_exit_codes(self):
        for concurrent in (1, 2):
            empty, _ = self.execute(concurrent)
            self.assertEqual(empty.exit_code, 3)
        self.write('test_skip.py', '''
            import unittest
            from xat import BaseCase
            @unittest.skip('no environment')
            class Case(BaseCase):
                def test_one(self): pass
        ''')
        for concurrent in (1, 2):
            report, _ = self.execute(concurrent)
            self.assertEqual(report.exit_code, 0)
            self.assertFalse(any(c.state == CaseRunState.SUCCESS for c in report.cases))

    def test_worker_crash_preserves_other_results_and_marks_incomplete(self):
        self.write('test_bad.py', 'import os; os._exit(7)')
        self.write('test_good.py', 'from xat import BaseCase\nclass Case(BaseCase):\n def test_ok(self): pass\n')
        report, _ = self.execute(2)
        self.assertFalse(report.complete)
        self.assertEqual(report.counts['worker_errors'], 1)
        self.assertEqual(len(report.cases), 1)
        self.assertEqual(report.cases[0].state, CaseRunState.SUCCESS)

    def test_corrupt_worker_report_is_failure(self):
        self.write('test_corrupt.py', '''
            import atexit, json, sys
            from pathlib import Path
            from xat import BaseCase
            def corrupt():
                path = Path(sys.argv[2])
                data = json.loads(path.read_text())
                data['schema_version'] = 999
                path.write_text(json.dumps(data))
            atexit.register(corrupt)
            class Case(BaseCase):
                def test_ok(self): pass
        ''')
        report, _ = self.execute(2)
        self.assertEqual(report.exit_code, 1)
        self.assertEqual(report.counts['worker_errors'], 1)
        self.assertEqual(report.cases, [])

    def test_python_api_validation_and_unique_runs(self):
        self.write('test_ok.py', 'from xat import BaseCase\nclass Case(BaseCase):\n def test_ok(self): pass\n')
        options = RunRequest(self.folder)
        first, second = [run(options, stream=io.StringIO()) for _ in range(2)]
        self.assertEqual(first.exit_code, 0)
        self.assertNotEqual(first.run_id, second.run_id)
        self.assertNotEqual(first.cases[0].case_run_id, second.cases[0].case_run_id)
        invalid = run(RunRequest(self.folder, concurrent=0), stream=io.StringIO())
        self.assertEqual(invalid.exit_code, 2)
        self.assertEqual(invalid.cases, [])

    def test_report_path_cannot_overwrite_test_source(self):
        path = self.write('test_ok.py', 'from xat import BaseCase\nclass Case(BaseCase):\n def test_ok(self): pass\n')
        before = path.read_bytes()
        report = run(RunRequest([path], json_report=path), stream=io.StringIO())
        self.assertEqual(report.exit_code, 2)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(report.cases, [])

    def test_report_write_failure_does_not_hide_test_result(self):
        self.write('test_ok.py', 'from xat import BaseCase\nclass Case(BaseCase):\n def test_ok(self): pass\n')
        report = run(RunRequest(self.folder, json_report=self.folder / 'missing' / 'result.json'), stream=io.StringIO())
        self.assertEqual(report.exit_code, 1)
        self.assertEqual(report.cases[0].state, CaseRunState.SUCCESS)
        self.assertEqual(report.issues[-1].code, 'report_write_error')

    def test_invalid_path_replaces_previous_report_with_error(self):
        target = self.folder / 'invalid.json'
        target.write_text('{"old_success": true}')
        report, _ = self.execute(paths=[self.folder / 'missing.py'], report=target)
        self.assertEqual(report.exit_code, 2)
        self.assertEqual(report.cases, [])

    def test_strict_report_roundtrip(self):
        self.write('test_ok.py', 'from xat import BaseCase\nclass Case(BaseCase):\n def test_ok(self): pass\n')
        result, _ = self.execute()
        data = result.to_dict()
        self.assertEqual(RunResult.from_dict(data).to_dict(), data)
        mutations = [lambda d: d.update(schema_version=1), lambda d: d.update(complete='yes'),
                     lambda d: d['counts'].update(tests=True), lambda d: d.update(duration=float('nan')),
                     lambda d: d.update(exit_code=1), lambda d: d['cases'][0].update(state='bad')]
        for mutate in mutations:
            bad = copy.deepcopy(data)
            mutate(bad)
            with self.assertRaises(ValueError): RunResult.from_dict(bad)

    @unittest.skipUnless(os.name == 'posix', 'SIGINT process check requires POSIX')
    def test_interrupt_writes_partial_report_in_both_modes(self):
        self.write('test_wait.py', '''
            import time
            from pathlib import Path
            from xat import BaseCase
            class Case(BaseCase):
                def test_wait(self):
                    Path(__file__).with_suffix('.started').write_text('started')
                    time.sleep(20)
        ''')
        for concurrent in (1, 2):
            marker = self.folder / 'test_wait.started'
            marker.unlink(missing_ok=True)
            output = self.folder / f'interrupt-{concurrent}.json'
            process = subprocess.Popen([sys.executable, '-m', 'xat', str(self.folder), '-c', str(concurrent),
                                        '--json-report', str(output)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                deadline = time.monotonic() + 5
                while not marker.exists() and process.poll() is None and time.monotonic() < deadline:
                    time.sleep(.02)
                self.assertTrue(marker.exists())
                process.send_signal(signal.SIGINT)
                _, stderr = process.communicate(timeout=5)
                self.assertEqual(process.returncode, 130, stderr)
                report = RunResult.from_dict(json.loads(output.read_text()))
                self.assertFalse(report.complete)
                self.assertEqual(report.exit_code, 130)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.communicate()

    def test_json_report_directory_and_junit_collision_are_rejected_upfront(self):
        path = self.write('test_ok.py', "from pathlib import Path\nfrom xat import BaseCase\nclass Case(BaseCase):\n    def test_ok(self): Path('RAN').touch()\n")
        target_dir = self.folder / 'existing_dir'
        target_dir.mkdir()
        r1 = run(RunRequest([path], json_report=target_dir), stream=io.StringIO())
        self.assertEqual(r1.exit_code, 2)
        self.assertFalse((self.folder / 'RAN').exists())

        same = self.folder / 'shared.out'
        r2 = run(RunRequest([path], json_report=same, junit_xml=same), stream=io.StringIO())
        self.assertEqual(r2.exit_code, 2)
        self.assertFalse(same.exists())
        self.assertFalse((self.folder / 'RAN').exists())

    def test_junit_write_failure_is_reflected_in_json_report(self):
        path = self.write('test_ok.py', 'from xat import BaseCase\nclass Case(BaseCase):\n    def test_ok(self): pass\n')
        json_out = self.folder / 'result.json'
        missing_junit = self.folder / 'no_such_dir' / 'junit.xml'
        report = run(RunRequest([path], json_report=json_out, junit_xml=missing_junit), stream=io.StringIO())
        self.assertEqual(report.exit_code, 1)
        written = RunResult.from_dict(json.loads(json_out.read_text(encoding='utf-8')))
        self.assertEqual(written.exit_code, 1)
        self.assertTrue(any(i.code == 'junit_write_error' for i in written.issues))

    def test_run_respects_custom_stream_tty_and_restores_global_logging(self):
        import logging
        from unittest.mock import patch
        import xat.log as log_mod
        import xat._http_log as http_log_mod

        path = self.write('test_ok.py', 'from xat import BaseCase\nclass Case(BaseCase):\n    def test_ok(self): pass\n')
        xat_logger = logging.getLogger('xat')
        before_handlers = xat_logger.handlers[:]
        before_level = xat_logger.level
        before_console = log_mod._console_handler
        before_http_mode = http_log_mod._mode
        before_redactor = http_log_mod._redactor

        out = io.StringIO()
        with patch.object(sys.stderr, 'isatty', return_value=True):
            result = run(RunRequest([path], color='auto', http_log='summary'), stream=out)
        self.assertEqual(result.exit_code, 0)
        # 即使 sys.stderr 是 TTY，传给 run() 的非 TTY stream 也不得混入 ANSI 转义码
        self.assertNotIn('\x1b[', out.getvalue())
        self.assertEqual(xat_logger.handlers, before_handlers)
        self.assertEqual(xat_logger.level, before_level)
        self.assertIs(log_mod._console_handler, before_console)
        self.assertEqual(http_log_mod._mode, before_http_mode)
        self.assertIs(http_log_mod._redactor, before_redactor)
