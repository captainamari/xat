"""终端日志的顺序、归类与 HTTP 行为回归。"""
import io
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import textwrap
import threading
import unittest
from unittest.mock import patch

import requests
from xat import HttpClient, configure_http_logging, configure_logging, request
import xat.log as log_module
from xat._console import case_context
from demo.server import make_server


class ExecutionLoggingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.server = make_server(0)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        def close():
            self.server.shutdown()
            thread.join()
            self.server.server_close()
        self.addCleanup(close)
        self.url = f'http://127.0.0.1:{self.server.server_port}'

    def write(self, name, source):
        path = self.folder / name
        path.write_text(textwrap.dedent(source), encoding='utf-8')
        return path

    def execute(self, *args, concurrent=1):
        report_path = self.folder / 'report.json'
        proc = subprocess.run([sys.executable, '-m', 'xat', str(self.folder), '-c', str(concurrent),
                               '--color', 'never', '--log-style', 'simple',
                               '--json-report', str(report_path), *args],
                              env={**os.environ, 'DEMO_URL': self.url}, capture_output=True,
                              text=True, timeout=20)
        return proc, json.loads(report_path.read_text())

    def test_lifecycle_http_and_cleanup_share_ids_in_both_modes(self):
        self.write('test_order.py', '''
            import os
            from xat import BaseCase, request
            class Case(BaseCase):
                def setup(self, context): self.log.info('SETUP')
                def teardown(self, context): self.log.info('TEARDOWN')
                def test_negative(self):
                    self.addCleanup(lambda: request('GET', os.environ['DEMO_URL']+'/health'))
                    response = request('POST', os.environ['DEMO_URL']+'/orders', json={'qty': 0})
                    self.assertEqual(response.status_code, 400)
        ''')
        for concurrent in (1, 2):
            proc, report = self.execute(concurrent=concurrent)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            log = proc.stderr
            case, = report['cases']
            self.assertEqual(case['state'], 'SUCCESS')
            self.assertEqual(log.count('[CASE START]'), 1)
            self.assertEqual(log.count('[CASE END] SUCCESS'), 1)
            self.assertEqual(log.count('[运行汇总]'), 1)
            self.assertIn('成功用例（1）', log)
            self.assertIn('失败用例（0）', log)
            self.assertIn('HTTP 400', log)
            self.assertIn('"qty": 0', log)
            self.assertIn('"error": "qty must be a positive integer"', log)
            self.assertNotIn('[RESPONSE ERROR]', log)
            self.assertLess(log.index('[CASE START]'), log.index('SETUP'))
            self.assertLess(log.index('TEARDOWN'), log.index('[REQUEST BEGIN] GET'))
            self.assertLess(log.index('[RESPONSE BEGIN] HTTP 200'), log.index('[CASE END]'))
            request_ids = re.findall(r'\[REQUEST BEGIN\].*http_id=(\w+)', log)
            response_ids = re.findall(r'\[RESPONSE BEGIN\].*http_id=(\w+)', log)
            self.assertEqual(request_ids, response_ids)
            self.assertEqual(len(set(request_ids)), 2)
            for line in log.splitlines():
                if '[REQUEST BEGIN]' in line or '[RESPONSE BEGIN]' in line:
                    self.assertIn('run_id='+case['case_run_id'], line)

    def test_all_status_groups_and_run_errors_match_json(self):
        self.write('test_states.py', '''
            import unittest
            from xat import BaseCase
            class Case(BaseCase):
                def test_pass(self): pass
                def test_fail(self): self.fail('business defect')
                def test_cleanup_error(self): self.addCleanup(lambda: 1/0)
                @unittest.skip('not ready')
                def test_skip(self): pass
                @unittest.expectedFailure
                def test_xfail(self): self.fail('known')
                @unittest.expectedFailure
                def test_xpass(self): pass
        ''')
        self.write('test_import.py', "raise RuntimeError('import broken')")
        self.write('test_fixture.py', '''
            from xat import BaseCase
            class Case(BaseCase):
                @classmethod
                def setUpClass(cls): raise RuntimeError('fixture broken')
                def test_unused(self): pass
        ''')
        for concurrent in (1, 3):
            proc, report = self.execute(concurrent=concurrent)
            self.assertEqual(proc.returncode, 1)
            summary = proc.stderr.split('[运行汇总]')[1]
            for title in ('成功用例（1）', '失败用例（3）', '执行备注（跳过/expectedFailure，不计成功）（2）'):
                self.assertIn(title, summary)
            self.assertIn('import_error', summary)
            self.assertIn('fixture_error', summary)
            self.assertEqual(proc.stderr.count('[CASE START]'), 6)
            self.assertEqual(proc.stderr.count('[CASE END]'), 6)
            for case in report['cases']:
                self.assertEqual(summary.count(case['case_run_id'][:8]+'…'), 1)
            self.assertIn('[CASE END] SCRIPT_ERROR', proc.stderr)
            self.assertNotIn('business defect', summary)
            self.assertIn('business defect', proc.stderr.split('[运行汇总]')[0])

    def test_cli_http_modes_and_level_propagate_to_workers(self):
        self.write('test_request.py', '''
            import os
            from xat import BaseCase, request
            class Case(BaseCase):
                def test_health(self): request('GET', os.environ['DEMO_URL']+'/health')
        ''')
        for concurrent in (1, 2):
            for mode in ('full', 'summary', 'off'):
                proc, _ = self.execute('--http-log', mode, concurrent=concurrent)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual('"ok": true' in proc.stderr, mode == 'full')
                self.assertEqual('[http]' in proc.stderr, mode != 'off')
                self.assertIn('[CASE END] SUCCESS', proc.stderr)
            proc, _ = self.execute('--log-level', 'ERROR', concurrent=concurrent)
            self.assertNotIn('[http]', proc.stderr)
            self.assertIn('成功用例（1）', proc.stderr)


class HttpLoggingBehaviorTests(unittest.TestCase):
    def setUp(self):
        logger = logging.getLogger('xat')
        import xat._http_log as http_log
        old = (logger.handlers[:], logger.level, logger.propagate,
               log_module._console_handler, http_log._mode)
        def restore():
            logger.handlers, level, logger.propagate, log_module._console_handler, mode = old
            logger.setLevel(level)
            configure_http_logging(mode)
        self.addCleanup(restore)
        self.output = io.StringIO()
        configure_logging(stream=self.output, style='simple', color='never')
        configure_http_logging('full')

    def response(self):
        result = requests.Response()
        result.status_code = 403
        result.url = 'http://example.test/orders'
        result._content = '{"code":"NO_AUTH","message":"没有权限"}'.encode()
        return result

    def test_native_response_identity_and_readable_negative_body(self):
        response = self.response()
        with patch('xat.http.requests.request', return_value=response) as send:
            actual = request('POST', response.url, json={'qty': 0})
        self.assertIs(actual, response)
        send.assert_called_once()
        self.assertIn('"message": "没有权限"', self.output.getvalue())
        self.assertIn('HTTP 403', self.output.getvalue())
        self.assertNotIn('[ERROR]', self.output.getvalue())
        self.assertIn('case=<outside-case>', self.output.getvalue())
        self.assertIsNone(case_context.get())

    def test_stream_and_upload_are_not_consumed(self):
        class Unreadable:
            def read(self, *args): raise AssertionError('must not read')
            def __iter__(self): raise AssertionError('must not iterate')
        class StreamResponse:
            status_code = 200
            url = 'http://example.test/stream'
            headers = {}
            @property
            def content(self): raise AssertionError('must not buffer')
        stream = Unreadable()
        response = StreamResponse()
        with patch('xat.http.requests.request', return_value=response) as send:
            self.assertIs(request('POST', response.url, data=stream,
                                  files={'file': stream}, stream=True), response)
        self.assertIs(send.call_args.kwargs['data'], stream)
        self.assertIs(send.call_args.kwargs['files']['file'], stream)
        self.assertIn('响应体未读取', self.output.getvalue())
        self.assertIn('Unreadable', self.output.getvalue())

    def test_timeout_is_logged_and_same_exception_is_raised_once(self):
        error = requests.Timeout('demo timeout')
        with patch('xat.http.requests.request', side_effect=error) as send:
            with self.assertRaises(requests.Timeout) as raised:
                request('GET', 'http://example.test')
        self.assertIs(raised.exception, error)
        send.assert_called_once()
        self.assertIn('[RESPONSE ERROR] Timeout: demo timeout', self.output.getvalue())

    def test_diagnostic_failure_cannot_change_response_or_exception(self):
        response = self.response()
        with patch('xat._http_log._log.log', side_effect=RuntimeError('handler broken')):
            with patch('xat.http.requests.request', return_value=response):
                self.assertIs(request('GET', response.url), response)
        class Unprintable(requests.Timeout):
            def __str__(self): raise RuntimeError('cannot stringify')
        error = Unprintable()
        with patch('xat.http.requests.request', side_effect=error):
            with self.assertRaises(Unprintable) as raised:
                request('GET', response.url)
        self.assertIs(raised.exception, error)

    def test_empty_and_binary_response_bodies(self):
        for body, expected in ((b'', '"body": ""'), (b'\xff\xfe', '<二进制 2 bytes>')):
            response = self.response()
            response._content = body
            with patch('xat.http.requests.request', return_value=response):
                self.assertIs(request('GET', response.url), response)
            self.assertIn(expected, self.output.getvalue())

    def test_invalid_logging_mode(self):
        with self.assertRaises(ValueError): configure_http_logging('invalid')

    def test_default_http_client_logs_once_without_changing_native_response(self):
        response = self.response()
        with patch('requests.Session.request', return_value=response) as send:
            with HttpClient() as client:
                actual = client.request('GET', response.url)
        self.assertIs(actual.native_response, response)
        send.assert_called_once()
        self.assertEqual(self.output.getvalue().count('[REQUEST BEGIN]'), 1)
        self.assertEqual(self.output.getvalue().count('[RESPONSE BEGIN]'), 1)

    def test_value_expands_mapping_subclasses_sanitizes_nan_and_parses_response_once(self):
        from enum import IntEnum
        from requests.structures import CaseInsensitiveDict
        from xat import CaseContext
        import xat._http_log as http_log

        class Code(IntEnum):
            OK = 200

        converted = http_log._value({
            'ctx': CaseContext(user='alice'),
            'hdr': CaseInsensitiveDict({'X-Id': '1'}),
            'code': Code.OK,
            'nan': float('nan'),
            'inf': float('inf'),
        })
        self.assertEqual(converted['ctx'], {'user': 'alice'})
        self.assertEqual(converted['hdr'], {'X-Id': '1'})
        self.assertEqual(converted['code'], 200)
        self.assertEqual(converted['nan'], 'nan')
        self.assertEqual(converted['inf'], 'inf')
        # 序列化不允许 NaN 时不抛异常
        json.dumps(converted, allow_nan=False)

        response = self.response()
        with patch.object(http_log.HttpExchange, '_extract_response_body',
                          wraps=http_log.HttpExchange._extract_response_body, autospec=True) as extract:
            with patch('xat.http.requests.request', return_value=response):
                token = http_log.case_exchanges.set([])
                try:
                    request('GET', response.url)
                finally:
                    http_log.case_exchanges.reset(token)
        self.assertEqual(extract.call_count, 1)

    def test_redacted_console_error_masks_embedded_url_secrets(self):
        from xat import configure_http_redactor, default_redactor
        import xat._http_log as http_log

        prev = http_log._redactor
        self.addCleanup(lambda: configure_http_redactor(prev))
        configure_http_redactor(default_redactor)
        error = requests.ConnectionError('failed https://u:pw123@example.test/api?token=err-tok&ok=1')
        with patch('xat.http.requests.request', side_effect=error):
            with self.assertRaises(requests.ConnectionError):
                request('GET', 'https://u:pw123@example.test/api?token=err-tok&ok=1')
        logged = self.output.getvalue()
        self.assertNotIn('pw123', logged)
        self.assertNotIn('err-tok', logged)
        self.assertIn('ok=1', logged)
