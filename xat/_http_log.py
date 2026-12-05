"""HTTP 诊断日志只观察调用参数与已缓存响应，不消费流或改写报文。"""
from collections import deque
from collections.abc import Mapping
from contextvars import ContextVar
import importlib
import json
import logging
import math
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import uuid4

from xat._console import case_context
from xat.log import get_logger

_mode = 'full'
_redactor = None
_log = get_logger('http')
_MAX_EXCHANGES_PER_CASE = 20
_MAX_EXCHANGE_TEXT = 4096

case_exchanges = ContextVar('xat_case_exchanges', default=None)
case_exchange_hook = ContextVar('xat_case_exchange_hook', default=None)

DEFAULT_SENSITIVE_KEYS = frozenset({
    'authorization',
    'proxy-authorization',
    'cookie',
    'set-cookie',
    'x-api-key',
    'x-auth-token',
    'x-access-token',
    'api-key',
    'api_key',
    'apikey',
    'token',
    'auth_token',
    'access_token',
    'refresh_token',
    'id_token',
    'session_id',
    'sessionid',
    'password',
    'passwd',
    'pwd',
    'secret',
    'secret_key',
    'client_secret',
    'private_key',
})

_URL_RE = re.compile(r'https?://[^\s\'"<>)\]}]+')


def _redact_url(url, *, sensitive_keys=DEFAULT_SENSITIVE_KEYS, mask='***'):
    if not isinstance(url, str) or ('?' not in url and '@' not in url):
        return url
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    netloc = parts.netloc
    changed = False
    if parts.username is not None or parts.password is not None:
        host = parts.hostname or ''
        if ':' in host and not host.startswith('['):
            host = f'[{host}]'
        try:
            port = parts.port
        except ValueError:
            port = None
        if port is not None:
            host = f'{host}:{port}'
        userinfo = f'{parts.username}:{mask}' if parts.password is not None else mask
        netloc = f'{userinfo}@{host}'
        changed = True
    query = parts.query
    if query:
        pairs = parse_qsl(query, keep_blank_values=True)
        redacted_pairs = []
        query_changed = False
        for key, value in pairs:
            if key.lower() in sensitive_keys:
                redacted_pairs.append((key, mask))
                query_changed = True
            else:
                redacted_pairs.append((key, value))
        if query_changed:
            query = urlencode(redacted_pairs, doseq=True, safe='*')
            changed = True
    if not changed:
        return url
    return urlunsplit((parts.scheme, netloc, parts.path, query, parts.fragment))


def _redact_urls_in_text(text, *, sensitive_keys=DEFAULT_SENSITIVE_KEYS, mask='***'):
    if not isinstance(text, str) or '://' not in text:
        return text
    return _URL_RE.sub(
        lambda m: _redact_url(m.group(0), sensitive_keys=sensitive_keys, mask=mask),
        text,
    )


def default_redactor(value, *, sensitive_keys=DEFAULT_SENSITIVE_KEYS, mask='***', _depth=0):
    """递归脱敏常见凭证字段与 URL 敏感参数（键名大小写不敏感），返回新副本，不改写原始报文。"""
    if _depth > 20:
        return '<嵌套过深，未展开>'
    if isinstance(value, dict):
        result = {}
        for k, v in value.items():
            key_str = str(k)
            lower = key_str.lower()
            if lower in sensitive_keys:
                result[key_str] = mask
            elif lower in ('url', 'response_url') and isinstance(v, str):
                result[key_str] = _redact_url(v, sensitive_keys=sensitive_keys, mask=mask)
            elif lower == 'error' and isinstance(v, str):
                result[key_str] = _redact_urls_in_text(v, sensitive_keys=sensitive_keys, mask=mask)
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


def _export_redactor_spec(fn):
    if fn is None or fn is default_redactor:
        return None
    module_name = getattr(fn, '__module__', None)
    qualname = getattr(fn, '__qualname__', None)
    if not module_name or module_name == '__main__' or not qualname or '<locals>' in qualname:
        return None
    try:
        obj = importlib.import_module(module_name)
        for attr in qualname.split('.'):
            obj = getattr(obj, attr)
    except Exception:
        return None
    return f'{module_name}:{qualname}' if obj is fn else None


def _load_redactor_spec(spec):
    module_name, qualname = spec.split(':', 1)
    obj = importlib.import_module(module_name)
    for attr in qualname.split('.'):
        obj = getattr(obj, attr)
    if not callable(obj):
        raise TypeError(f'HTTP 脱敏器不可调用：{spec}')
    return obj


def _compose_redactor(custom):
    def combined(value):
        return custom(default_redactor(value))
    return combined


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
    if value is None:
        return None
    if isinstance(value, bool):
        return bool(value)
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return float(value) if math.isfinite(value) else str(value)
    if isinstance(value, str):
        return str(value)
    if isinstance(value, (bytes, bytearray)):
        try:
            return bytes(value).decode('utf-8')
        except UnicodeDecodeError:
            return f'<二进制 {len(value)} bytes>'
    if isinstance(value, (list, tuple)):
        return [_value(v, depth + 1) for v in value]
    if isinstance(value, Mapping):
        return {str(k) if isinstance(k, (str, int, float, bool)) else '<非文本键>':
                _value(v, depth + 1) for k, v in value.items()}
    return f'<{type(value).__name__}：未读取/展开>'


def _apply_report_redactor(value):
    result = default_redactor(value)
    if _redactor is not None and _redactor is not default_redactor:
        result = _redactor(result)
    return _value(result)


def _emit(level, message, payload=None, end=None):
    # 诊断格式化或日志 handler 失败不能把成功 HTTP 调用变成失败。
    try:
        if payload is not None:
            safe_payload = _value(payload)
            if _redactor is not None:
                safe_payload = _value(_redactor(safe_payload))
            message += '\n' + json.dumps(safe_payload, ensure_ascii=False, indent=2, allow_nan=False)
        if end is not None:
            message += '\n' + end
        _log.log(level, message)
    except Exception:
        pass


def _record_exchange(entry, *, target=None):
    bucket = case_exchanges.get()
    if bucket is None:
        return None
    sanitized = _truncate(_apply_report_redactor(_value(entry)))
    if target is not None:
        target.clear()
        target.update(sanitized)
        slot = target
    else:
        slot = sanitized
        if isinstance(bucket, deque):
            bucket.append(slot)
        else:
            if len(bucket) >= _MAX_EXCHANGES_PER_CASE:
                del bucket[:len(bucket) - _MAX_EXCHANGES_PER_CASE + 1]
            bucket.append(slot)
    hook = case_exchange_hook.get()
    if hook is not None:
        hook()
    return slot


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
        self._entry = None
        if case_exchanges.get() is not None:
            try:
                self._entry = _record_exchange({**self._req_snapshot, 'pending': True})
            except Exception:
                self._entry = None
        context = case_context.get()
        self.label = f'http_id={self.request_id}'
        if context:
            self.label += f' | case={context[0]} | run_id={context[1]}'
        else:
            self.label += ' | case=<outside-case>'
        if self.mode == 'off' or not _log.isEnabledFor(logging.INFO):
            return
        display_url = url
        if _redactor is not None and isinstance(url, str):
            try:
                redacted = _redactor({'url': url})
                if isinstance(redacted, Mapping) and isinstance(redacted.get('url'), str):
                    display_url = redacted['url']
            except Exception:
                display_url = _redact_url(url)
        payload = None
        if self.mode == 'full':
            payload = {'method': method, 'url': url, 'params': params,
                       'headers': headers if headers is not None else {},
                       'body': json_body if json_body is not None else data}
            if files is not None:
                payload['files'] = _value(files)
        marker = 'REQUEST BEGIN' if self.mode == 'full' else 'REQUEST'
        _emit(logging.INFO, f'[{marker}] {method} {display_url} | {self.label}', payload,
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
        need_body = self.mode == 'full' or case_exchanges.get() is not None
        body = None
        body_failed = False
        if need_body:
            try:
                body = self._extract_response_body(response, stream)
            except Exception:
                body_failed = True
        try:
            if case_exchanges.get() is not None:
                _record_exchange({
                    **self._req_snapshot,
                    'status_code': response.status_code,
                    'response_url': response.url,
                    'response_headers': dict(response.headers),
                    'response_body': '<无法读取响应体>' if body_failed else body,
                    'duration': round(duration, 6),
                }, target=self._entry)
        except Exception:
            pass
        if self.mode == 'off' or not _log.isEnabledFor(logging.INFO):
            return
        try:
            if self.mode == 'full' and body_failed:
                raise RuntimeError('response body extraction failed')
            payload = None
            if self.mode == 'full':
                payload = {'status_code': response.status_code, 'url': response.url,
                           'headers': dict(response.headers), 'body': body}
            marker = 'RESPONSE BEGIN' if self.mode == 'full' else 'RESPONSE'
            _emit(logging.INFO, f'[{marker}] HTTP {response.status_code} | {duration:.3f}s | {self.label}', payload,
                  f'[RESPONSE END] http_id={self.request_id}' if self.mode == 'full' else None)
        except Exception:
            _emit(logging.INFO, f'[RESPONSE] 无法展示响应详情 | {self.label}')

    def error(self, error, duration):
        error_text = f'{type(error).__name__}: {error}'
        try:
            if case_exchanges.get() is not None:
                _record_exchange({
                    **self._req_snapshot,
                    'error': error_text,
                    'duration': round(duration, 6),
                }, target=self._entry)
        except Exception:
            pass
        if self.mode != 'off':
            display_error = error_text
            if _redactor is not None:
                try:
                    redacted = _redactor({'error': error_text})
                    if isinstance(redacted, Mapping) and isinstance(redacted.get('error'), str):
                        display_error = redacted['error']
                except Exception:
                    display_error = _redact_urls_in_text(error_text)
            _emit(logging.ERROR, f'[RESPONSE ERROR] {display_error} | '
                                f'{duration:.3f}s | {self.label} | 调用未正常返回')
