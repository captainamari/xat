"""可选 HTTP 对象接口：真实请求、扩展和资源所有权。"""
import io
import unittest
from unittest.mock import Mock, patch

import requests
import test_core
from xat import HttpClient, HttpRequest, HttpResponse, RequestsTransport, request


class HttpClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        test_core.HttpTests.setUpClass.__func__(cls)

    @classmethod
    def tearDownClass(cls):
        test_core.HttpTests.tearDownClass.__func__(cls)

    def test_native_entry_and_explicit_wrapper(self):
        self.assertIsInstance(request('GET', self.url + '/echo'), requests.Response)
        with HttpClient() as client:
            response = client.request('GET', self.url + '/echo?old=1', params={'id': [1, 2]}, metadata={'step': '查询'})
            self.assertIsInstance(response, HttpResponse)
            self.assertIsInstance(response.native_response, requests.Response)
            self.assertEqual(response.json()['path'], '/echo?old=1&id=1&id=2')
            self.assertEqual(response.metadata, {'step': '查询'})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.content.decode(), response.text)
            self.assertGreaterEqual(response.elapsed.total_seconds(), 0)

    def test_business_extension_without_mutating_caller_headers(self):
        class Client(HttpClient):
            def prepare_request(self, spec):
                spec.headers = {**(spec.headers or {}), 'X-Key': 'business'}
                spec.metadata['service'] = 'orders'
                return spec
            def wrap_response(self, response):
                response.metadata['received'] = True
                return response
        spec = HttpRequest('POST', self.url + '/echo', json={'qty': 2}, headers={}, metadata={})
        with Client() as client:
            response = client.send(spec)
        self.assertEqual(response.json()['key'], 'business')
        self.assertEqual(response.metadata, {'service': 'orders', 'received': True})
        self.assertEqual(spec.headers, {})
        self.assertEqual(spec.metadata, {})

    def test_negative_http_and_timeout_are_not_hidden(self):
        with HttpClient() as client:
            response = client.request('GET', self.url + '/bad')
            self.assertEqual(response.status_code, 400)
            self.assertFalse(response)
            self.assertEqual(response.json()['path'], '/bad')
            with self.assertRaises(requests.HTTPError): response.raise_for_status()
            with self.assertRaises(requests.Timeout): client.request('GET', self.url + '/slow', timeout=.02)
            before = self.server.hits.count('/drop')
            with self.assertRaises(requests.ConnectionError): client.request('POST', self.url + '/drop', data=b'create')
            self.assertEqual(self.server.hits.count('/drop') - before, 1)

    def test_form_files_and_redirect_passthrough(self):
        with HttpClient() as client:
            self.assertEqual(client.request('POST', self.url + '/echo', data={'a': 'b'}).json()['body'], 'a=b')
            response = client.request('POST', self.url + '/echo', files={'upload': ('a.txt', io.BytesIO(b'file contents'))})
            self.assertIn('file contents', response.json()['body'])
            self.assertEqual(client.request('GET', self.url + '/redirect').status_code, 302)
            self.assertEqual(client.request('GET', self.url + '/redirect', allow_redirects=True).json()['path'], '/target')
            with self.assertRaises(ValueError): client.request('POST', self.url, json={}, data=b'')

    def test_stream_is_lazy_and_closed_explicitly(self):
        with HttpClient() as client:
            with client.request('GET', self.url + '/echo', stream=True) as response:
                self.assertFalse(response.native_response._content_consumed)
                body = b''.join(response.iter_content(8))
                self.assertIn(b'/echo', body)
            self.assertTrue(response.native_response.raw.closed)

    def test_response_hook_failure_closes_stream(self):
        captured = []
        class BrokenClient(HttpClient):
            def wrap_response(self, response):
                captured.append(response)
                raise RuntimeError('hook failure')
        with BrokenClient() as client:
            with self.assertRaisesRegex(RuntimeError, 'hook failure'):
                client.request('GET', self.url + '/echo', stream=True)
        self.assertTrue(captured[0].native_response.raw.closed)

    def test_session_ownership_and_closed_client(self):
        session = requests.Session()
        self.addCleanup(session.close)
        with patch.object(session, 'close', wraps=session.close) as close:
            with HttpClient(session=session) as client:
                client.request('GET', self.url + '/cookie')
                self.assertEqual(client.request('GET', self.url + '/echo').json()['cookie'], 'sid=demo')
            close.assert_not_called()
            with self.assertRaises(RuntimeError): client.request('GET', self.url)
        with HttpClient() as client:
            owned = client.transport.session
            with patch.object(owned, 'close', wraps=owned.close) as close:
                client.close()
                client.close()
                close.assert_called_once()

    def test_external_transport_and_request_options(self):
        transport = Mock()
        with HttpClient(transport=transport) as client:
            client.send(HttpRequest('GET', self.url, options={'verify': '/ca.pem', 'cert': ('cert', 'key')}))
        transport.close.assert_not_called()
        spec = transport.send.call_args.args[0]
        self.assertEqual(spec.options['cert'], ('cert', 'key'))
        session = Mock()
        adapter = RequestsTransport(session=session)
        adapter.send(spec)
        self.assertEqual(session.request.call_args.kwargs['verify'], '/ca.pem')
        with self.assertRaises(ValueError): adapter.send(HttpRequest('GET', self.url, options={'session': session}))

    def test_non_json_empty_and_encoding_keep_native_behavior(self):
        native = requests.Response()
        native.status_code = 204
        native._content = b''
        response = HttpResponse(native, HttpRequest('GET', self.url))
        self.assertEqual(response.content, b'')
        with self.assertRaises(requests.exceptions.JSONDecodeError): response.json()
        native._content = '中文'.encode('gbk')
        response.encoding = 'gbk'
        self.assertEqual(response.text, '中文')
        with self.assertRaises(requests.exceptions.JSONDecodeError): response.json()
