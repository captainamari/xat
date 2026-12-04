"""HTTP 诊断日志只观察调用参数与已缓存响应，不消费流或改写报文。"""
from contextvars import ContextVar
import json
import logging
from uuid import uuid4

from xat._console import case_context
from xat.log import get_logger

_mode = 'full'
_redactor = None
_log = get_logger('http')
_MAX_EXCHANGES_PER_CASE = 20
_MAX_EXCHANGE_TEXT = 4096

case_exchanges = ContextVar('xat_case_exchanges', default=None)

DEFAULT_SENSITIVE_KEYS = frozenset({
    'authorization',
    'proxy-authorization',
    'cookie',
    'set-cookie',
    'x-api-key',
    'api-key',
    'apikey',
    'token',
    'access_token',
    'refresh_token',
    'password',
    'passwd',
    'secret',
    'client_secret',
    'private_key',
})


def default_redactor(value, *, sensitive_keys=DEFAULT_SENSITIVE_KEYS, mask='***', _depth=0):
    """递归脱敏常见凭证字段（键名大小写不敏感），返回新副本，不改写原始报文。"""
    if _depth > 20:
        return '<嵌套过深，未展开>'
    if isinstance(value, dict):
        result = {}
        for k, v in value.items():
            key_str = str(k)
            if key_str.lower() in sensitive_keys:
                result[key_str] = mask
            else:
                result[key_str] = default_redactor(v, sensitive_keys=sensitive_keys, mask=mask, _depth=_depth + 1)
        return result
    if isinstance(value, list):
        return [default_redactor(item, sensitive_keys=sensitive_keys, mask=mask, _depth=_depth + 1) for item in value]
    return value


def configure_http_redactor(redactor=None):
    """设置 HTTP 日志脱敏函数；传 None 恢复原始输出（报告内 HTTP 摘要始终脱敏）。"""
    global _redactor
    if redactor is not None and not callable(redactor):
        raise TypeError('redactor 必须是可调用对象或 None')
    _redactor = redactor


def configure_http_logging(mode='full'):
    """设置 full/summary/off；日志仍受 configure_logging 的级别控制。"""
    global _mode
    if mode not in ('full', 'summary', 'off'):
        raise ValueError('http_log 必须是 full、summary 或 off')
    _mode = mode


def _truncate(value, limit=_MAX_EXCHANGE_TEXT):
    if isinstance(value, str) and len(value) > limit:
        return value[:limit] + f'...<截断，共 {len(value)} 字符>'
    if isinstance(value, list):
        return [_truncate(item, limit) for item in value[:50]]
    if isinstance(value, dict):
        return {k: _truncate(v, limit) for k, v in value.items()}
    return value


def _value(value, depth=0):
    if depth > 20:
        return '<嵌套过深，未展开>'
    if value is None or type(value) in (str, int, float, bool):
        return value
    if type(value) is bytes:
        try:
            return value.decode('utf-8')
        except UnicodeDecodeError:
            return f'<二进制 {len(value)} bytes>'
    if type(value) in (list, tuple):
        return [_value(v, depth+1) for v in value]
    if type(value) is dict:
        return {str(k) if type(k) in (str, int, float, bool) else '<非文本键>':
                _value(v, depth+1) for k, v in value.items()}
    return f'<{type(value).__name__}：未读取/展开>'


def _emit(level, message, payload=None, end=None):
    # 诊断格式化或日志 handler 失败不能把成功 HTTP 调用变成失败。
    try:
        if payload is not None:
            safe_payload = _value(payload)
            if _redactor is not None:
                safe_payload = _redactor(safe_payload)
            message += '\n' + json.dumps(safe_payload, ensure_ascii=False, indent=2)
        if end is not None:
            message += '\n' + end
        _log.log(level, message)
    except Exception:
        pass


def _record_exchange(entry):
    bucket = case_exchanges.get()
    if bucket is not None and len(bucket) < _MAX_EXCHANGES_PER_CASE:
        redactor = _redactor or default_redactor
        bucket.append(_truncate(redactor(_value(entry))))


class HttpExchange:
    def __init__(self, method, url, *, params, headers, json_body, data, files):
        self.mode = _mode
        self.request_id = uuid4().hex[:12]
        self._req_snapshot = {
            'http_id': self.request_id,
            'method': method,
            'url': url,
            'params': params,
            'headers': headers if headers is not None else {},
            'request_body': json_body if json_body is not None else data,
        }
        context = case_context.get()
        self.label = f'http_id={self.request_id}'
        if context:
            self.label += f' | case={context[0]} | run_id={context[1]}'
        else:
            self.label += ' | case=<outside-case>'
        if self.mode == 'off' or not _log.isEnabledFor(logging.INFO):
            return
        payload = None
        if self.mode == 'full':
            payload = {'method': method, 'url': url, 'params': params,
                       'headers': headers if headers is not None else {},
                       'body': json_body if json_body is not None else data}
            if files is not None:
                payload['files'] = _value(files)
        marker = 'REQUEST BEGIN' if self.mode == 'full' else 'REQUEST'
        _emit(logging.INFO, f'[{marker}] {method} {url} | {self.label}', payload,
              f'[REQUEST END] http_id={self.request_id}' if self.mode == 'full' else None)

    def _extract_response_body(self, response, stream):
        if stream:
            return '<stream=True：响应体未读取，请由业务消费并关闭>'
        raw = response.content
        try:
            return json.loads(raw)
        except (ValueError, UnicodeError):
            try:
                return raw.decode(response.encoding or 'utf-8')
            except (UnicodeError, LookupError):
                return f'<二进制 {len(raw)} bytes>'

    def response(self, response, duration, stream=False):
        try:
            body = self._extract_response_body(response, stream) if (self.mode == 'full' or case_exchanges.get() is not None) else None
            if case_exchanges.get() is not None:
                _record_exchange({
                    **self._req_snapshot,
                    'status_code': response.status_code,
                    'response_url': response.url,
                    'response_headers': dict(response.headers),
                    'response_body': body,
                    'duration': round(duration, 6),
                })
        except Exception:
            pass
        if self.mode == 'off' or not _log.isEnabledFor(logging.INFO):
            return
        try:
            payload = None
            if self.mode == 'full':
                body = self._extract_response_body(response, stream)
                payload = {'status_code': response.status_code, 'url': response.url,
                           'headers': dict(response.headers), 'body': body}
            marker = 'RESPONSE BEGIN' if self.mode == 'full' else 'RESPONSE'
            _emit(logging.INFO, f'[{marker}] HTTP {response.status_code} | {duration:.3f}s | {self.label}', payload,
                  f'[RESPONSE END] http_id={self.request_id}' if self.mode == 'full' else None)
        except Exception:
            _emit(logging.INFO, f'[RESPONSE] 无法展示响应详情 | {self.label}')

    def error(self, error, duration):
        try:
            if case_exchanges.get() is not None:
                _record_exchange({
                    **self._req_snapshot,
                    'error': f'{type(error).__name__}: {error}',
                    'duration': round(duration, 6),
                })
        except Exception:
            pass
        if self.mode != 'off':
            _emit(logging.ERROR, f'[RESPONSE ERROR] {type(error).__name__}: {error} | '
                                f'{duration:.3f}s | {self.label} | 调用未正常返回')

