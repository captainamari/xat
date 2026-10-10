import functools
import logging
import time

from .errors import ConfigError, TransportError
from .redact import redact_text

_log = logging.getLogger("xat")
_sleep = time.sleep          # 测试里替换，避免真等待


def retry(tries=3, delay=1.0, backoff=2.0, max_delay=30.0, on_status=(), on_error=None):
    """
    tries      总尝试次数（含第一次），默认 3；1 表示不重试。
    delay      第一次重试前的等待秒数；之后每次乘以 backoff，不超过 max_delay。
    on_status  返回这些状态码的响应时重试；默认空，即不按状态码重试（5xx 不保证“请求未被处理”，
               由知道自己网关语义的使用者显式列出）。次数用尽时返回最后一次的响应，不抛异常。
    on_error   要重试的异常类型（类或元组）。默认 None：只重试确认“请求未送达”的 TransportError（kind 为 connect：
               DNS、建立连接失败或连接超时）。超时、连接中断（aborted）、TLS 失败等无法证明服务端没有处理，默认不重试。
               显式给出后，匹配的异常一律重试，包括超时和连接中断——这些请求可能已被处理，
               使用者必须确认被装饰的请求是幂等的，或能接受重复执行。次数用尽时抛出最后一次的异常。
    """
    if not isinstance(tries, int) or tries < 1:
        raise ConfigError("retry: tries 必须是 >= 1 的整数，实际 %r" % (tries,))
    if delay < 0 or backoff < 1 or max_delay < 0:
        raise ConfigError("retry: 需要 delay >= 0、backoff >= 1、max_delay >= 0")
    statuses = tuple(on_status)

    def should_retry_error(e):
        if on_error is None:
            return isinstance(e, TransportError) and e.kind in TransportError.NOT_DELIVERED
        return isinstance(e, on_error)

    def decorate(fn):
        if getattr(fn, "__name__", "").startswith("test"):
            raise ConfigError(
                "retry 不能装饰用例方法 %s：用例体里的有副作用请求会被重复执行。"
                "请把它装饰在只发一次请求的小函数上。" % fn.__name__)

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            wait = delay
            for attempt in range(1, tries + 1):
                last = attempt == tries
                try:
                    result = fn(*args, **kwargs)
                except Exception as e:
                    if last or not should_retry_error(e):
                        raise
                    reason = redact_text("%s: %s" % (type(e).__name__, e))
                else:
                    code = getattr(result, "status_code", None)
                    if last or code is None or code not in statuses:
                        return result
                    reason = "status_code=%s" % code
                _log.warning("%s 第 %d/%d 次失败（%s），%.2fs 后重试", fn.__name__, attempt, tries, reason, wait)
                _sleep(wait)
                wait = min(wait * backoff, max_delay)

        return wrapper

    return decorate
