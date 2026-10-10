"""扩展钩子（ADR-004 的 CallChainProvider、结果上报等都通过它接入）。

事件：
  case_start(ctx)                    用例开始
  request_before(ctx, request)       请求发出前（可修改 request）
  call_done(ctx, call)               一次请求结束（含失败）；call 为已脱敏的记录
  case_end(ctx)                      用例结束（清理已执行完）

失败策略（区分“观察执行”与“改变执行”）：
  观察型（默认：case_start、call_done、case_end）：异常记入 ctx.hook_errors 并继续，由运行器写入结果，保证“可见”。
  改变执行型（默认：request_before）：异常同样先记入 hook_errors，然后抛出 HookError，当前请求不会发出——
  钩子负责改写路由、参数或前置状态，失败后继续执行可能测到错误的对象。
  可在注册时用 critical=True/False 覆盖默认策略：@hooks.on("call_done", critical=True)。
"""
import logging

from .errors import HookError
from .redact import redact_text

EVENTS = ("case_start", "request_before", "call_done", "case_end")
CRITICAL_BY_DEFAULT = frozenset({"request_before"})
_log = logging.getLogger("xat")
_handlers = {e: [] for e in EVENTS}      # 元素：(处理函数, 是否关键)


def on(event, fn=None, *, critical=None):
    """注册钩子，可作装饰器：@hooks.on("case_end")。critical 缺省按事件类型决定（见模块说明）。"""
    if event not in _handlers:
        raise ValueError("未知事件 %r，可用：%s" % (event, ", ".join(EVENTS)))
    is_critical = (event in CRITICAL_BY_DEFAULT) if critical is None else bool(critical)

    def register(f):
        _handlers[event].append((f, is_critical))
        return f

    return register(fn) if fn is not None else register


def clear():
    for lst in _handlers.values():
        del lst[:]


def emit(event, ctx, *args):
    for fn, critical in list(_handlers[event]):
        try:
            fn(ctx, *args)
        except Exception as e:  # noqa: BLE001 - 钩子错误必须可见
            msg = redact_text("钩子 %s 在事件 %s 中失败：%r" % (getattr(fn, "__name__", fn), event, e))
            _log.warning(msg)
            ctx.hook_errors.append(msg)
            if critical:
                raise HookError(msg) from e
