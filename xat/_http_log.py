"""HTTP 诊断日志只观察调用参数与已缓存响应，不消费流或改写报文。"""
import json
import logging
from uuid import uuid4

from xat._console import case_context
from xat.log import get_logger

_mode = 'full'
_log = get_logger('http')


def configure_http_logging(mode='full'):
    """设置 full/summary/off；日志仍受 configure_logging 的级别控制。"""
    global _mode
    if mode not in ('full', 'summary', 'off'):
        raise ValueError('http_log 必须是 full、summary 或 off')
    _mode = mode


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
            message += '\n' + json.dumps(_value(payload), ensure_ascii=False, indent=2)
        if end is not None:
            message += '\n' + end
        _log.log(level, message)
    except Exception:
        pass


class HttpExchange:
    def __init__(self, method, url, *, params, headers, json_body, data, files):
        self.mode = _mode
        self.request_id = uuid4().hex[:12]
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

    def response(self, response, duration, stream=False):
        if self.mode == 'off' or not _log.isEnabledFor(logging.INFO):
            return
        try:
            payload = None
            if self.mode == 'full':
                if stream:
                    body = '<stream=True：响应体未读取，请由业务消费并关闭>'
                else:
                    # requests 非流式调用返回前已缓存 content；不触发流读取。
                    raw = response.content
                    try:
                        body = json.loads(raw)
                    except (ValueError, UnicodeError):
                        try:
                            body = raw.decode(response.encoding or 'utf-8')
                        except (UnicodeError, LookupError):
                            body = f'<二进制 {len(raw)} bytes>'
                payload = {'status_code': response.status_code, 'url': response.url,
                           'headers': dict(response.headers), 'body': body}
            marker = 'RESPONSE BEGIN' if self.mode == 'full' else 'RESPONSE'
            _emit(logging.INFO, f'[{marker}] HTTP {response.status_code} | {duration:.3f}s | {self.label}', payload,
                  f'[RESPONSE END] http_id={self.request_id}' if self.mode == 'full' else None)
        except Exception:
            _emit(logging.INFO, f'[RESPONSE] 无法展示响应详情 | {self.label}')

    def error(self, error, duration):
        if self.mode != 'off':
            _emit(logging.ERROR, f'[RESPONSE ERROR] {type(error).__name__}: {error} | '
                                f'{duration:.3f}s | {self.label} | 调用未正常返回')
