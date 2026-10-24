"""真实阻塞进程验证每方法时限；不用业务可捕获的异常冒充强制终止。"""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest

from xat import CaseRunState, RunRequest, RunResult, run


class DeadlineTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def write(self, name, source):
        path = self.folder / name
        path.write_text(textwrap.dedent(source), encoding='utf-8')
        return path

    def execute(self, *paths, concurrent=1, scope='case', limit=.2):
        target = self.folder/'result.json'
        started = time.monotonic()
        proc = subprocess.run([sys.executable, '-m', 'xat', *map(str, paths or [self.folder]),
                               '-c', str(concurrent), '--parallel-scope', scope,
                               '--case-timeout', str(limit), '--color', 'never', '--json-report', str(target)],
                              cwd=self.folder, capture_output=True, text=True, timeout=15)
        result = RunResult.from_dict(json.loads(target.read_text()))
        self.assertEqual(result.exit_code, proc.returncode, proc.stderr)
        self.assertLess(time.monotonic()-started, 10, proc.stderr)
        return result, proc

    def test_default_300_and_invalid_limits_do_not_execute_sources(self):
        self.assertEqual(RunRequest(self.folder).case_timeout, 300)
        file = self.write('test_bad.py', "raise RuntimeError('should not import')")
        for value in (0, -1, True, '300', float('nan'), float('inf')):
            result = run(RunRequest(file, case_timeout=value), stream=io.StringIO())
            self.assertEqual(result.exit_code, 2)
            self.assertEqual(result.cases, [])
            self.assertEqual(result.issues[0].code, 'invalid_input')
        result, _ = self.execute(file, limit=0)
        self.assertEqual(result.exit_code, 2)

    def test_cpu_block_is_killed_and_next_method_runs_serial_and_parallel(self):
        file = self.write('test_cases.py', '''
            import os
            from pathlib import Path
            from xat import BaseCase
            class Case(BaseCase):
                def test_a_timeout(self):
                    Path('hung-pid').write_text(str(os.getpid()))
                    self.addCleanup(Path('cleanup').touch)
                    while True:
                        try: pass
                        except BaseException: pass
                def test_b_next(self): Path('next').touch()
        ''')
        for concurrent in (1, 2):
            (self.folder/'next').unlink(missing_ok=True)
            report, proc = self.execute(file, concurrent=concurrent)
            self.assertEqual(report.exit_code, 1, proc.stderr)
            self.assertFalse(report.complete)
            self.assertTrue((self.folder/'next').exists())
            self.assertFalse((self.folder/'cleanup').exists())
            self.assertEqual(len(report.successful_cases), 1)
            failed, = report.failed_cases
            self.assertEqual(failed.state, CaseRunState.TIMEOUT_ERROR)
            self.assertEqual(failed.execution, 'timed_out')
            self.assertEqual(failed.issues[-1].code, 'case_timeout')
            self.assertIn(failed.case_run_id, proc.stderr)
            self.assertIn('[CASE END] TIMEOUT_ERROR', proc.stderr)
            self.assertEqual(report.counts['worker_errors'], 0)
            if os.name == 'posix':
                with self.assertRaises(ProcessLookupError):
                    os.kill(int((self.folder/'hung-pid').read_text()), 0)

    def test_timeout_covers_setup_body_teardown_and_cleanup(self):
        for phase in ('setup', 'body', 'teardown', 'cleanup'):
            file = self.write('test_phase.py', f'''
                import time
                from xat import BaseCase
                class Case(BaseCase):
                    def setup(self, context):
                        if {phase!r} == 'setup': time.sleep(5)
                    def test_one(self):
                        if {phase!r} == 'body': time.sleep(5)
                        if {phase!r} == 'cleanup': self.addCleanup(time.sleep, 5)
                    def teardown(self, context):
                        if {phase!r} == 'teardown': time.sleep(5)
            ''')
            report, proc = self.execute(file)
            self.assertEqual(report.failed_cases[0].state, CaseRunState.TIMEOUT_ERROR, proc.stderr)
            self.assertEqual(report.file_states[str(file)], CaseRunState.TIMEOUT_ERROR)

    def test_case_mode_includes_class_and_module_fixture_time(self):
        for fixture in ('setUpModule', 'tearDownModule', 'setUpClass', 'tearDownClass'):
            source = 'import time\nfrom xat import BaseCase\n'
            if fixture.endswith('Module'):
                source += f'def {fixture}(): time.sleep(5)\n'
            source += 'class Case(BaseCase):\n'
            if fixture.endswith('Class'):
                source += f'    @classmethod\n    def {fixture}(cls): time.sleep(5)\n'
            source += '    def test_one(self): pass\n'
            file = self.write('test_fixture.py', source)
            report, proc = self.execute(file)
            self.assertEqual(report.failed_cases[0].state, CaseRunState.TIMEOUT_ERROR, proc.stderr)
            self.assertTrue(report.failed_cases[0].case_id.endswith('.test_one'))

    def test_file_mode_preserves_finished_results_and_does_not_replay_remaining_methods(self):
        first = self.write('test_file.py', '''
            import time
            from pathlib import Path
            from xat import BaseCase
            class Case(BaseCase):
                def test_a_good(self): pass
                def test_b_timeout(self): time.sleep(5)
                def test_c_not_run(self): Path('not-run').touch()
        ''')
        self.write('test_other.py', 'from xat import BaseCase\nclass Case(BaseCase):\n def test_ok(self): pass\n')
        for concurrent in (1, 2):
            report, proc = self.execute(scope='file', concurrent=concurrent)
            self.assertEqual(len(report.successful_cases), 2, proc.stderr)
            self.assertEqual(report.failed_cases[0].state, CaseRunState.TIMEOUT_ERROR)
            self.assertFalse(report.complete)
            self.assertEqual(report.counts['tests'], 3)
            self.assertFalse((self.folder/'not-run').exists())
            self.assertEqual(report.file_states[str(first)], CaseRunState.TIMEOUT_ERROR)
            self.assertTrue(any(i.code == 'file_stopped_after_timeout' for i in report.issues))

    def test_script_timeout_exceptions_are_not_case_deadlines(self):
        file = self.write('test_requests.py', '''
            import requests
            from xat import BaseCase
            class Case(BaseCase):
                def test_caught(self):
                    with self.assertRaises(requests.Timeout): raise requests.Timeout('expected network timeout')
                def test_request(self): raise requests.ReadTimeout('network timeout')
                def test_python(self): raise TimeoutError('business timeout')
        ''')
        report, proc = self.execute(file, concurrent=2, limit=1)
        self.assertTrue(report.complete, proc.stderr)
        self.assertEqual(len(report.successful_cases), 1)
        self.assertEqual({c.state for c in report.failed_cases}, {CaseRunState.SCRIPT_ERROR})
        self.assertTrue(all(c.issues[-1].code == 'script_error' for c in report.failed_cases))

    def test_framework_failure_is_system_error_and_business_failure_is_script_error(self):
        bad = self.write('test_framework.py', '''
            import xat._result as result
            from xat import BaseCase
            def broken(*args, **kwargs): raise RuntimeError('framework fault')
            result.case_start = broken
            class Case(BaseCase):
                def test_one(self): pass
        ''')
        good = self.write('test_script.py', 'from xat import BaseCase\nclass Case(BaseCase):\n def test_one(self): raise ValueError("script fault")\n')
        report, proc = self.execute(bad, good)
        states = {c.source_file: c.state for c in report.cases}
        self.assertEqual(states, {str(bad): CaseRunState.SYSTEM_ERROR, str(good): CaseRunState.SCRIPT_ERROR}, proc.stderr)

    def test_prior_assertion_failure_survives_later_deadline(self):
        file = self.write('test_sub.py', '''
            import time
            from xat import BaseCase
            class Case(BaseCase):
                def test_one(self):
                    with self.subTest(step=1): self.fail('initial assertion')
                    time.sleep(5)
        ''')
        report, proc = self.execute(file)
        case, = report.cases
        self.assertEqual(case.state, CaseRunState.TIMEOUT_ERROR, proc.stderr)
        self.assertEqual([i.code for i in case.issues], ['assertion_failed', 'case_timeout'])
        self.assertIn('initial assertion', case.issues[0].traceback)
        self.assertEqual(report.counts['failures'], 1)
        self.assertEqual(report.counts['errors'], 1)

    def test_queue_wait_and_import_are_not_charged_to_method(self):
        file = self.write('test_fast.py', '''
            import time
            time.sleep(.3)
            from xat import BaseCase
            class Case(BaseCase):
                def test_one(self): time.sleep(.05)
                def test_two(self): time.sleep(.05)
        ''')
        report, proc = self.execute(file, concurrent=1, limit=.2)
        self.assertEqual(report.exit_code, 0, proc.stderr)
        self.assertEqual(len(report.successful_cases), 2)

    def test_configured_limit_changes_outcome_and_api_enforces_it(self):
        file = self.write('test_slow.py', 'import time\nfrom xat import BaseCase\nclass Case(BaseCase):\n def test_one(self): time.sleep(.3)\n')
        report, proc = self.execute(file, limit=1)
        self.assertEqual(report.exit_code, 0, proc.stderr)
        output = io.StringIO()
        report = run(RunRequest(file, case_timeout=.1), stream=output)
        self.assertEqual(report.failed_cases[0].state, CaseRunState.TIMEOUT_ERROR)
        self.assertIn('0.1 秒', report.failed_cases[0].issues[-1].message)

    def test_blocking_regex_cannot_disable_parent_watchdog(self):
        file = self.write('test_regex.py', '''
            import re
            from xat import BaseCase
            class Case(BaseCase):
                def test_one(self): re.fullmatch('(a+)+$', 'a' * 35 + '!')
        ''')
        report, proc = self.execute(file)
        self.assertEqual(report.failed_cases[0].state, CaseRunState.TIMEOUT_ERROR, proc.stderr)

    def test_completion_between_polls_still_checks_actual_duration(self):
        file = self.write('test_fast.py', 'from xat import BaseCase\nclass Case(BaseCase):\n def test_one(self): pass\n')
        report, proc = self.execute(file, limit=.000001)
        self.assertEqual(report.failed_cases[0].state, CaseRunState.TIMEOUT_ERROR, proc.stderr)
