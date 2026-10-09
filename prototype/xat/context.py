"""用例上下文：一个用例一个 Ctx，通过 contextvars 让全局 Service 实例也能把请求记到当前用例上。

身份（一次执行的唯一标识 = case_id + param_id + attempt，同属一个 run_id）：
  run_id    一次运行（可含多个用例、多个进程），由调用方指定，缺省随机
  attempt   同一用例的第几次执行，缺省 1（重试／重投由调用方递增）
  case_id   用例方法的稳定标识（模块.类.方法），不含参数
  param_id  预留给数据驱动；当前恒为 None
"""
import contextvars
import logging
import uuid
from dataclasses import dataclass, field, asdict
from typing import Optional

_log = logging.getLogger("xat")
_run = {"run_id": uuid.uuid4().hex[:8], "attempt": 1}
_current = contextvars.ContextVar("xat_ctx", default=None)
_standalone = None


def configure_run(run_id=None, attempt=1):
    """由运行器在启动时调用一次。"""
    if run_id:
        _run["run_id"] = str(run_id)
    _run["attempt"] = int(attempt)


def run_info():
    return dict(_run)


@dataclass
class Call:
    """一次请求的记录（已脱敏）。"""
    seq: int
    span_id: str
    method: str
    url: str
    status_code: Optional[int]
    elapsed_ms: float
    request: dict
    response: Optional[dict]
    error: Optional[str] = None

    def to_dict(self):
        return asdict(self)

    def line(self):
        st = self.status_code if self.status_code is not None else "ERR"
        return "#%d %s %s -> %s (%.0fms)%s" % (
            self.seq, self.method, self.url, st, self.elapsed_ms,
            " " + self.error if self.error else "")


class Ctx:
    def __init__(self, case_id, trace_id=None):
        self.run_id = _run["run_id"]
        self.attempt = _run["attempt"]
        self.case_id = case_id
        self.param_id = None
        self.trace_id = trace_id or uuid.uuid4().hex
        self.calls = []
        self.extra = {}        # 扩展钩子写入的内容，会进入结果工件
        self.hook_errors = []
        self._seq = 0
        self._uid = 0
        self._scoped = {}

    def scoped(self, key, factory):
        """用例范围内的共享对象（如 HTTP 会话）：第一次访问时用 factory() 创建，之后复用；
        用例结束时若对象有 close() 则调用。不同用例各有一份，互不可见。
        """
        if key not in self._scoped:
            self._scoped[key] = factory()
        return self._scoped[key]

    def close(self):
        """关闭本用例范围内创建的对象（后创建的先关闭）。关闭失败只记警告：它不影响用例结论，但不能静默。"""
        for key, obj in reversed(list(self._scoped.items())):
            closer = getattr(obj, "close", None)
            if closer is None:
                continue
            try:
                closer()
            except Exception as e:  # noqa: BLE001
                _log.warning("关闭用例范围对象 %r 失败：%r", key, e)
        self._scoped.clear()

    def next_seq(self):
        self._seq += 1
        return self._seq

    def uid(self, prefix="x"):
        """生成 run／case 范围内唯一的名字，并发运行时数据不串用。"""
        self._uid += 1
        return "%s-%s-%s-%d" % (prefix, self.run_id, self.trace_id[:6], self._uid)


def current():
    global _standalone
    ctx = _current.get()
    if ctx is not None:
        return ctx
    if _standalone is None:  # 在测试之外（脚本、交互式）使用 Service 时
        _standalone = Ctx("standalone")
    return _standalone


def set_current(ctx):
    return _current.set(ctx)


def reset_current(token):
    _current.reset(token)
