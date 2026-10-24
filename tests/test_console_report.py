"""新报告的可读性与方法执行日志顺序，实际启动 worker 验证。"""
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest

from xat import CaseRunState, RunResult
from xat.result import CaseResult, ErrorInfo
from xat._console import print_summary, short_ids
from xat._table import table, cell_width


class ReportLayoutTests(unittest.TestCase):
    def report(self):
        root = str(Path.cwd()/'tests/test_订单.py')
        report = RunResult(files=[root])
        report.cases = [CaseResult('pkg.Order.test_成功', CaseRunState.SUCCESS, root,
                                  case_run_id='abcdefgh-1111'),
                        CaseResult('pkg.Order.test_失败', CaseRunState.ASSERT_ERROR, root,
                                  case_run_id='abcdefgh-2222', issues=[ErrorInfo('assertion_failed', 'UNIQUE_REASON')])]
        report.refresh_result()
        return report

    def test_summary_contains_only_outcomes_and_disambiguated_ids(self):
        report = self.report()
        before = report.to_dict()
        out = io.StringIO()
        print_summary(report, out, width=120)
        text = out.getvalue()
        self.assertIn('成功用例（1）', text)
        self.assertIn('失败用例（1）', text)
        self.assertIn('ASSERT_ERROR', text)
        self.assertNotIn('UNIQUE_REASON', text)
        self.assertNotIn('Traceback', text)
        self.assertNotIn('原因', text)
        self.assertEqual(report.to_dict(), before)
        ids = short_ids(report.cases)
        self.assertEqual(len(set(ids.values())), 2)
        for value in ids.values(): self.assertIn(value, text)

    def test_chinese_combining_characters_and_long_names_align_without_loss(self):
        name = '订单类.test_' + '中文很长的方法名称'*10 + 'e\u0301'
        out = io.StringIO()
        table(['编号', '测试方法', '耗时'], [['S1', name, '0.001s']], out, width=72)
        lines = out.getvalue().splitlines()
        self.assertEqual(len({cell_width(line) for line in lines}), 1)
        self.assertLessEqual(cell_width(lines[0]), 72)
        reconstructed = ''.join(line.split('│')[2].strip() for line in lines if line.startswith('│') and '编号' not in line)
        self.assertEqual(reconstructed, name)

    def test_narrow_screen_and_control_characters(self):
        report = self.report()
        out = io.StringIO()
        print_summary(report, out, width=40)
        self.assertNotIn('┌', out.getvalue())
        self.assertIn('运行 ID：', out.getvalue())
        out = io.StringIO()
        table(['编号', '方法'], [['S1', 'test_\x1b[31m\t名称']], out, width=90)
        self.assertNotIn('\x1b', out.getvalue())
        self.assertNotIn('\t', out.getvalue())
        self.assertIn(r'\x1b', out.getvalue())

    def test_stable_order_empty_groups_and_run_errors_do_not_look_successful(self):
        report = self.report()
        report.cases.reverse()
        report.cases.append(CaseResult('pkg.Order.test_A', CaseRunState.SUCCESS, report.files[0]))
        out = io.StringIO()
        print_summary(report, out, width=200)
        self.assertLess(out.getvalue().index('Order.test_A'), out.getvalue().index('Order.test_成功'))
        report.cases.clear()
        report.issues = [ErrorInfo('import_error', 'IMPORT_DETAIL', source_file=report.files[0])]
        report.refresh_result()
        out = io.StringIO()
        print_summary(report, out)
        self.assertIn('执行结果：失败', out.getvalue())
        self.assertIn('成功用例（0）', out.getvalue())
        self.assertIn('import_error', out.getvalue())
        self.assertNotIn('IMPORT_DETAIL', out.getvalue())


class CaseLogTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def execute(self, source, concurrent=1, scope='case', timeout=3, color='never'):
        path = self.root/'test_cases.py'
        path.write_text(textwrap.dedent(source))
        target = self.root/'report.json'
        p = subprocess.run([sys.executable, '-m', 'xat', str(path), '-c', str(concurrent),
                            '--parallel-scope', scope, '--case-timeout', str(timeout),
                            '--color', color, '--json-report', str(target)], capture_output=True,
                           text=True, cwd=self.root, timeout=15)
        return p, RunResult.from_dict(json.loads(target.read_text()))

    def test_failures_print_once_in_correct_phase_before_cleanup_and_end(self):
        source = '''
            from xat import BaseCase
            class Case(BaseCase):
                def test_a(self):
                    self.addCleanup(lambda: self.log.info('LAST_CLEANUP'))
                    self.addCleanup(lambda: 1/0)
                    self.fail('PRIMARY_MARKER')
                def test_b(self): pass
        '''
        for concurrent in (1, 2):
            p, report = self.execute(source, concurrent)
            body, summary = p.stderr.split('[运行汇总]')
            self.assertEqual(p.returncode, 1, p.stderr)
            self.assertEqual(body.count('Traceback (most recent call last)'), 2)
            self.assertEqual(body.count('AssertionError: PRIMARY_MARKER'), 1)
            self.assertRegex(body, r'File "[^"\n]*test_cases.py", line \d+, in test_a')
            self.assertIn('[TEST] ASSERT_ERROR', body)
            self.assertIn('[CLEANUP] SCRIPT_ERROR', body)
            start = body.rfind('\n=== ', 0, body.index('AssertionError: PRIMARY_MARKER'))
            case_log = body[start:body.index('[CASE END] SCRIPT_ERROR')]
            self.assertLess(case_log.index('AssertionError: PRIMARY_MARKER'), case_log.index('[TEARDOWN] 开始'))
            self.assertLess(body.index('LAST_CLEANUP'), body.index('[CASE END] SCRIPT_ERROR'))
            self.assertNotIn('PRIMARY_MARKER', summary)
            self.assertNotIn('Traceback', summary)
            self.assertNotIn('Ran ', p.stderr)
            self.assertEqual(len(report.cases), 2)
            self.assertEqual(len(report.failed_cases), 1)
            if concurrent == 1:
                self.assertLess(body.index('[CASE END] SCRIPT_ERROR'), body.rindex('[CASE START]'))

    def test_setup_failure_runs_cleanup_but_not_test_or_teardown(self):
        p, report = self.execute('''
            from xat import BaseCase
            class Case(BaseCase):
                def setUp(self):
                    self.addCleanup(lambda: self.log.info('CLEANED'))
                    raise ValueError('SETUP_BROKEN')
                def test_one(self): pass
        ''')
        self.assertEqual(report.failed_cases[0].state, CaseRunState.SCRIPT_ERROR)
        self.assertIn('[SETUP] SCRIPT_ERROR', p.stderr)
        self.assertNotIn('[TEST] 开始', p.stderr)
        self.assertNotIn('[TEARDOWN] 开始', p.stderr)
        self.assertLess(p.stderr.index('CLEANED'), p.stderr.index('[CASE END]'))

    def test_timeout_has_one_final_end_and_matching_id(self):
        for scope in ('case', 'file'):
            p, report = self.execute('''
                import time
                from xat import BaseCase
                class Case(BaseCase):
                    def test_one(self): time.sleep(5)
            ''', scope=scope, timeout=.1)
            self.assertEqual(report.failed_cases[0].state, CaseRunState.TIMEOUT_ERROR)
            self.assertEqual(p.stderr.count('[CASE END]'), 1)
            self.assertIn('执行时限：0.1s', p.stderr)
            self.assertIn('run_id='+report.cases[0].case_run_id, p.stderr)
            self.assertNotIn('[TEST] 完成', p.stderr)
            self.assertLess(p.stderr.index('[TIMEOUT]'), p.stderr.index('[CASE END]'))

    def test_class_teardown_timeout_never_prints_premature_success(self):
        p, report = self.execute('''
            import time
            from xat import BaseCase
            class Case(BaseCase):
                def test_one(self): pass
                @classmethod
                def tearDownClass(cls): time.sleep(5)
        ''', timeout=.1)
        self.assertEqual(p.stderr.count('[CASE END]'), 1)
        self.assertNotIn('[CASE END] SUCCESS', p.stderr)
        self.assertEqual(report.cases[0].state, CaseRunState.TIMEOUT_ERROR)

    def test_prefix_colors_and_business_correlation(self):
        source = '''
            from xat import BaseCase
            class Case(BaseCase):
                def test_one(self): self.log.info('BUSINESS_MESSAGE')
        '''
        for color in ('never', 'always'):
            p, report = self.execute(source, color=color)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual('\x1b[' in p.stderr, color == 'always')
            self.assertRegex(p.stderr, r'\[case\].*\[test_cases.py:\d+\] \[\d+\] \[INFO\] BUSINESS_MESSAGE')
            line = next(line for line in p.stderr.splitlines() if 'BUSINESS_MESSAGE' in line)
            self.assertIn('run_id='+report.cases[0].case_run_id, line)

    def test_fixture_import_details_survive_without_summary_duplication(self):
        for source, marker in [("raise RuntimeError('IMPORT_MARKER')", 'IMPORT_MARKER'), ('''
            from xat import BaseCase
            class Case(BaseCase):
                @classmethod
                def setUpClass(cls): raise RuntimeError('FIXTURE_MARKER')
                def test_one(self): pass
        ''', 'FIXTURE_MARKER')]:
            p, report = self.execute(source)
            before, summary = p.stderr.split('[运行汇总]')
            self.assertIn('RuntimeError: '+marker, before)
            self.assertNotIn(marker, summary)
            self.assertEqual(report.cases, [])
            self.assertIn('执行结果：失败', summary)

    def test_crashed_worker_retains_run_id_for_final_result(self):
        p, report = self.execute("import os\nfrom xat import BaseCase\nclass Case(BaseCase):\n def test_one(self): os._exit(7)\n")
        case, = report.cases
        self.assertEqual(case.state, CaseRunState.SYSTEM_ERROR)
        self.assertEqual(p.stderr.count('[CASE END]'), 1)
        start = p.stderr.split('[CASE START]')[1].split('[WORKER]')[0]
        self.assertIn('run_id='+case.case_run_id, start)
        self.assertIn('[CASE END] SYSTEM_ERROR', p.stderr)

    def test_file_mode_completed_over_budget_has_one_timeout_end(self):
        p, report = self.execute("from xat import BaseCase\nclass Case(BaseCase):\n def test_one(self): pass\n", scope='file', timeout=.000001)
        self.assertEqual(report.cases[0].state, CaseRunState.TIMEOUT_ERROR)
        self.assertEqual(p.stderr.count('[CASE END]'), 1)
        self.assertNotIn('[CASE END] SUCCESS', p.stderr)
