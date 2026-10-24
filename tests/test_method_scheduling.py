"""方法调度的真实隔离、并发上限和五种执行结果。"""
import copy
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest

from xat import CaseRunState, RunRequest, RunResult, run


class MethodSchedulingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def write(self, name, source):
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(source), encoding='utf-8')
        return path

    def execute(self, *paths, concurrent=2, scope='case'):
        target = self.folder / 'result.json'
        env = dict(os.environ, PYTHONIOENCODING='utf-8')
        env.pop('PYTHONPATH', None)
        proc = subprocess.run([sys.executable, '-m', 'xat', *(str(p) for p in (paths or [self.folder])),
                               '-c', str(concurrent), '--parallel-scope', scope,
                               '--color', 'never', '--json-report', str(target)],
                              cwd=self.folder, env=env, capture_output=True, text=True, timeout=30)
        result = RunResult.from_dict(json.loads(target.read_text()))
        self.assertEqual(proc.returncode, result.exit_code, proc.stderr)
        return result, proc

    def test_single_file_methods_overlap_and_concurrency_can_exceed_four(self):
        source = '''
import json, os, time
from pathlib import Path
from xat import BaseCase
state = []
events = []
def setUpModule(): events.append('module setup')
def tearDownModule():
    events.append('module teardown')
    Path('fixture-'+str(os.getpid())+'.json').write_text(json.dumps(events))
class Case(BaseCase):
    @classmethod
    def setUpClass(cls): events.append('class setup')
    @classmethod
    def tearDownClass(cls): events.append('class teardown')
    def setup(self, context):
        self.assertEqual(state, [])
        state.append(self.id())
        events.append('setup')
        self.addCleanup(events.append, 'cleanup')
    def teardown(self, context): events.append('teardown')
    def scene(self, n):
        start = time.monotonic_ns()
        Path('start-'+str(n)).touch()
        expected = int(os.environ.get('EXPECTED_CONCURRENCY', '2'))
        deadline = time.monotonic()+5
        while len(list(Path('.').glob('start-*'))) < expected:
            if time.monotonic()>deadline: self.fail('methods did not overlap')
            time.sleep(.01)
        time.sleep(.15)
        Path('event-'+str(n)+'.json').write_text(json.dumps([start,time.monotonic_ns(),os.getpid()]))
'''
        source += ''.join(f'    def test_{n}(self): self.scene({n})\n' for n in range(6))
        file = self.write('test_scenes.py', source)
        from unittest.mock import patch
        for concurrent in (2, 6):
            with self.subTest(concurrent=concurrent):
                for pattern in ('start-*', 'event-*', 'fixture-*'):
                    for p in self.folder.glob(pattern): p.unlink()
                with patch.dict(os.environ, {'EXPECTED_CONCURRENCY': str(concurrent)}):
                    result, proc = self.execute(file, concurrent=concurrent)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(len(result.successful_cases), 6)
                intervals = [json.loads(p.read_text()) for p in self.folder.glob('event-*.json')]
                self.assertEqual(len(intervals), 6)
                self.assertEqual(len({i[2] for i in intervals}), 6)
                peak = max(sum(a <= start < b for a, b, _ in intervals) for start, _, _ in intervals)
                self.assertEqual(peak, concurrent)
                fixtures = list(self.folder.glob('fixture-*.json'))
                self.assertEqual(len(fixtures), 6)
                for p in fixtures:
                    self.assertEqual(json.loads(p.read_text()), ['module setup', 'class setup', 'setup',
                                                               'teardown', 'cleanup', 'class teardown', 'module teardown'])

    def test_default_scope_is_case_and_file_mode_preserves_shared_fixture(self):
        self.assertEqual(RunRequest(self.folder).parallel_scope, 'case')
        file = self.write('test_shared.py', '''
            from xat import BaseCase
            state = []
            class Case(BaseCase):
                def test_a(self): state.append(1)
                def test_b(self): self.assertEqual(state, [1])
        ''')
        for scope, exit_code in [('file', 0), ('case', 1)]:
            result, proc = self.execute(file, scope=scope)
            self.assertEqual(result.exit_code, exit_code, proc.stderr)
            self.assertEqual(len(result.cases), 2)
        invalid = run(RunRequest(self.folder, parallel_scope='thread'), stream=io.StringIO())
        self.assertEqual(invalid.exit_code, 2)
        self.assertEqual(invalid.cases, [])

    def test_five_states_and_business_handled_exceptions(self):
        file = self.write('test_states.py', '''
            import requests
            from xat import BaseCase
            class Case(BaseCase):
                def test_success(self): pass
                def test_expected_exception(self):
                    with self.assertRaises(requests.Timeout): raise requests.Timeout('expected')
                def test_assert(self): self.fail('business expectation mismatch')
                def test_script(self): raise ValueError('broken script')
                def test_timeout(self): raise requests.Timeout('request timeout')
                def test_builtin_timeout(self): raise TimeoutError('business timeout')
        ''')
        for concurrent in (1, 3):
            result, proc = self.execute(file, concurrent=concurrent)
            self.assertEqual(result.exit_code, 1, proc.stderr)
            states = {c.case_id.rsplit('.', 1)[-1]: c.state for c in result.cases}
            self.assertEqual(states, dict(test_success=CaseRunState.SUCCESS, test_expected_exception=CaseRunState.SUCCESS,
                                         test_assert=CaseRunState.ASSERT_ERROR, test_script=CaseRunState.SCRIPT_ERROR,
                                         test_timeout=CaseRunState.TIMEOUT_ERROR, test_builtin_timeout=CaseRunState.TIMEOUT_ERROR))
            self.assertEqual(len(result.successful_cases), 2)
            self.assertEqual(len(result.failed_cases), 4)
        self.assertEqual({s.name: s.value for s in CaseRunState},
                         dict(SUCCESS=0, ASSERT_ERROR=1, SCRIPT_ERROR=2, SYSTEM_ERROR=3, TIMEOUT_ERROR=4))

    def test_worker_crash_has_method_identity_and_other_methods_continue(self):
        file = self.write('test_crash.py', '''
            import os
            from xat import BaseCase
            class Case(BaseCase):
                def test_bad(self): os._exit(7)
                def test_good(self): pass
        ''')
        report, proc = self.execute(file)
        self.assertEqual(report.exit_code, 1, proc.stderr)
        self.assertFalse(report.complete)
        self.assertEqual(len(report.successful_cases), 1)
        bad, = report.failed_cases
        self.assertTrue(bad.case_id.endswith('.test_bad'))
        self.assertEqual(bad.state, CaseRunState.SYSTEM_ERROR)
        self.assertEqual(bad.execution, 'interrupted')
        self.assertEqual(report.issues[0].target, bad.case_id)
        self.assertIn('退出码 7', report.issues[0].message)
        self.assertIn('失败用例（1）', proc.stderr)

    def test_discovery_import_error_and_empty_file_are_not_successful_cases(self):
        self.write('test_bad.py', 'raise RuntimeError("import defect")')
        self.write('test_empty.py', '')
        self.write('test_good.py', 'from xat import BaseCase\nclass Case(BaseCase):\n def test_ok(self): pass\n')
        report, proc = self.execute()
        self.assertEqual(report.exit_code, 1, proc.stderr)
        self.assertEqual(report.counts['tests'], 1)
        self.assertEqual(len(report.successful_cases), 1)
        self.assertEqual(report.issues[0].scope, 'import')
        self.assertEqual(report.issues[0].state, CaseRunState.SCRIPT_ERROR)

    def test_inheritance_aliases_and_overlapping_paths_preserve_method_identity(self):
        self.write('business/__init__.py', '')
        self.write('business/base.py', '''
            from xat import BaseCase
            class Parent(BaseCase):
                def test_inherited(self): pass
        ''')
        file = self.write('business/test_scenes.py', '''
            from .base import Parent
            class Child(Parent):
                def test_local(self): pass
            Alias = Child
        ''')
        report, proc = self.execute(file, file.parent, file)
        self.assertEqual(report.exit_code, 0, proc.stderr)
        self.assertEqual({c.case_id for c in report.cases},
                         {'business.test_scenes.Child.test_inherited', 'business.test_scenes.Child.test_local'})
        self.assertEqual(report.files, [str(file)])

    def test_discovery_runs_outside_parent_and_does_not_execute_fixtures(self):
        file = self.write('test_import.py', '''
            import os
            from pathlib import Path
            from xat import BaseCase
            os.environ['XAT_CHILD_ONLY'] = 'child'
            class Case(BaseCase):
                @classmethod
                def setUpClass(cls):
                    with Path(__file__).with_suffix('.fixtures').open('a') as f: f.write('one\\n')
                def test_a(self): pass
                def test_b(self): pass
        ''')
        report = run(RunRequest(file, concurrent=2), stream=io.StringIO())
        self.assertEqual(report.exit_code, 0)
        self.assertNotIn('XAT_CHILD_ONLY', os.environ)
        count = file.with_suffix('.fixtures')
        self.assertEqual(count.read_text().splitlines(), ['one', 'one'])

    def test_method_identity_mismatch_and_disappearing_methods_are_system_errors(self):
        for mutation in ('identity', 'removed'):
            source = '''
import atexit,json,sys
from pathlib import Path
from xat import BaseCase
class Case(BaseCase):
    def test_one(self): pass
'''
            if mutation == 'identity':
                source += '''
def change():
    if sys.argv[-2] == 'case':
        p=Path(sys.argv[2]); data=json.loads(p.read_text())
        data['cases'][0]['case_id']='other.Class.test_fake'
        p.write_text(json.dumps(data))
atexit.register(change)
'''
            else:
                source += "\nif sys.argv[-2] == 'case': delattr(Case,'test_one')\n"
            file = self.write('test_mutation.py', source)
            report, proc = self.execute(file)
            self.assertEqual(report.exit_code, 1, proc.stderr)
            self.assertFalse(report.complete)
            self.assertEqual(report.failed_cases[0].state, CaseRunState.SYSTEM_ERROR)
            self.assertTrue(report.failed_cases[0].case_id.endswith('.test_one'))

    def test_report_v2_uses_only_named_states_and_rejects_missing_or_duplicate_results(self):
        file = self.write('test_one.py', 'from xat import BaseCase\nclass Case(BaseCase):\n def test_one(self): pass\n')
        result, _ = self.execute(file)
        data = result.to_dict()
        self.assertEqual(data['schema_version'], 2)
        self.assertNotIn('status', data)
        self.assertEqual(data['cases'][0]['state'], 'SUCCESS')
        for modify in [lambda d: d.update(schema_version=1),
                       lambda d: d['cases'][0].update(state=0),
                       lambda d: d['cases'][0].update(state=None, execution='skipped'),
                       lambda d: d['cases'][0].update(state='SCRIPT_ERROR'),
                       lambda d: d['cases'].clear(),
                       lambda d: d['cases'].append(copy.deepcopy(d['cases'][0]))]:
            bad = copy.deepcopy(data); modify(bad)
            with self.assertRaises(ValueError): RunResult.from_dict(bad)

    def test_collection_error_never_executes_a_partially_collected_file(self):
        file = self.write('test_partial.py', '''
            from pathlib import Path
            from xat import BaseCase
            class AGood(BaseCase):
                def test_good(self): Path('SHOULD_NOT_RUN').touch()
            class ZBad(BaseCase):
                def __init__(self, *args, **kwargs): raise ValueError('constructor broken')
                def test_bad(self): pass
        ''')
        report, proc = self.execute(file)
        self.assertEqual(report.exit_code, 1, proc.stderr)
        self.assertFalse((self.folder/'SHOULD_NOT_RUN').exists())
        self.assertEqual(report.cases, [])
        self.assertEqual(report.file_states[str(file)], CaseRunState.SCRIPT_ERROR)

    def test_file_success_requires_methods_and_module_cleanup_to_pass(self):
        good = self.write('test_good.py', '''
            from xat import BaseCase
            class Case(BaseCase):
                def test_good(self): pass
        ''')
        bad = self.write('test_bad.py', '''
            from xat import BaseCase
            def tearDownModule(): raise ValueError('module cleanup broken')
            class Case(BaseCase):
                def test_good(self): pass
        ''')
        skipped = self.write('test_skip.py', '''
            import unittest
            from xat import BaseCase
            class Case(BaseCase):
                @unittest.skip('not configured')
                def test_skip(self): pass
        ''')
        empty = self.write('test_empty.py', '')
        for concurrent, scope in [(1, 'case'), (2, 'case'), (2, 'file')]:
            report, proc = self.execute(concurrent=concurrent, scope=scope)
            self.assertEqual(report.exit_code, 1, proc.stderr)
            self.assertEqual(report.file_states, {str(good): CaseRunState.SUCCESS,
                             str(bad): CaseRunState.SCRIPT_ERROR, str(skipped): None, str(empty): None})
            self.assertEqual(len(report.successful_cases), 2)
            self.assertEqual(report.counts['tests'], 3)
            self.assertEqual(report.issues[0].source_file, str(bad))

    def test_failure_followed_by_keyboard_interrupt_remains_incomplete(self):
        file = self.write('test_interrupt.py', '''
            from xat import BaseCase
            class Case(BaseCase):
                def test_interrupt(self):
                    with self.subTest(step=1): self.fail('first defect')
                    raise KeyboardInterrupt()
        ''')
        report, proc = self.execute(file, concurrent=1)
        self.assertEqual(report.exit_code, 130, proc.stderr)
        self.assertFalse(report.complete)
        self.assertEqual(report.cases[0].state, CaseRunState.SYSTEM_ERROR)
        self.assertEqual(report.cases[0].execution, 'interrupted')
        self.assertIn('first defect', report.cases[0].issues[0].traceback)
