"""扩展钩子（ADR-004 的 CallChainProvider、结果上报等都通过它接入）。

事件：
  case_start(ctx)                    用例开始
  request_before(ctx, request)       请求发出前（可修改 request）
  call_done(ctx, call)               一次请求结束（含失败）；call 为已脱敏的记录
  case_end(ctx)                      用例结束（清理已执行完）
钩子抛出的异常不会中断用例，而是记入 ctx.hook_errors，由运行器写入结果，保证“可见”。
"""
import logging

EVENTS = ("case_start", "request_before", "call_done", "case_end")
_log = logging.getLogger("xat")
_handlers = {e: [] for e in EVENTS}


def on(event, fn=None):
    """注册钩子，可作装饰器：@hooks.on("case_end")。"""
    if event not in _handlers:
        raise ValueError("未知事件 %r，可用：%s" % (event, ", ".join(EVENTS)))

    def register(f):
        _handlers[event].append(f)
        return f

    return register(fn) if fn is not None else register


def clear():
    for lst in _handlers.values():
        del lst[:]


def emit(event, ctx, *args):
    for fn in list(_handlers[event]):
        try:
            fn(ctx, *args)
        except Exception as e:  # noqa: BLE001 - 钩子错误必须可见但不能中断用例
            msg = "钩子 %s 在事件 %s 中失败：%r" % (getattr(fn, "__name__", fn), event, e)
            _log.warning(msg)
            ctx.hook_errors.append(msg)
