"""用例基类。

基于 unittest.TestCase（ADR-001）。在 run() 外层包裹：创建用例上下文、触发钩子，
因此用户覆盖 setUp/tearDown 时不需要调用 super。
目前只面向 unittest 实现与验证；pytest 暂不考虑（2026-10-09 决定）。
"""
import sys
import time
import unittest

from . import hooks
from .context import Ctx, reset_current, set_current
from .errors import CleanupError, ExpectationError

# 运行器按 case_id 取回上下文（用于结果工件）；一次取走。
_registry = {}


def pop_ctx(case_id):
    return _registry.pop(case_id, None)


class TestCase(unittest.TestCase):
    @property
    def ctx(self):
        return self._xat_ctx

    def run(self, result=None):
        ctx = Ctx(self.id())
        self._xat_ctx = ctx
        _registry[self.id()] = ctx
        token = set_current(ctx)
        try:
            try:
                hooks.emit("case_start", ctx)
            except Exception:  # noqa: BLE001 - 关键钩子失败：该用例记为 error，不能让异常逃出 run()
                return self._abort_start(result, ctx)
            # 清理栈后进先出：最先登记的最后执行，所以 case_end 总在所有用户清理之后、
            # 且在 unittest 调用 result.stopTest 之前触发（运行器在 stopTest 里取结果，不能更晚）。
            self.addCleanup(self._finish, ctx)
            return super().run(result)   # setUp -> test -> tearDown -> 清理（LIFO）
        finally:
            reset_current(token)

    def _abort_start(self, result, ctx):
        result = result if result is not None else self.defaultTestResult()
        result.startTest(self)
        try:
            result.addError(self, sys.exc_info())
        finally:
            self._finish(ctx)           # 与正常路径一致：先 case_end 并关闭范围对象，再 stopTest
            result.stopTest(self)
        return result

    @staticmethod
    def _finish(ctx):
        """最后一个清理动作：先触发 case_end，再关闭本用例范围内的对象（HTTP 会话等）。"""
        try:
            hooks.emit("case_end", ctx)
        finally:
            ctx.close()

    # ---- 清理 ----
    def defer(self, fn, *args, **kwargs):
        """登记清理动作，用例结束后按后进先出执行。
        清理失败记为 cleanup 类错误，与主失败分开保留；若 fn 返回响应且不成功，也视为清理失败（防止数据泄漏）。
        在资源创建成功之后立刻登记，部分初始化失败时已创建的资源也会被清理。
        """
        self.addCleanup(self._wrap_cleanup, fn, args, kwargs, True)

    def defer_quiet(self, fn, *args, **kwargs):
        """尽力清理：fn 返回不成功的响应时忽略（如资源可能已被删除），但抛出的异常仍然记录。"""
        self.addCleanup(self._wrap_cleanup, fn, args, kwargs, False)

    @staticmethod
    def _wrap_cleanup(fn, args, kwargs, strict):
        name = getattr(fn, "__name__", repr(fn))
        try:
            r = fn(*args, **kwargs)
        except Exception as e:  # noqa: BLE001
            raise CleanupError("清理 %s 失败：%r" % (name, e)) from e
        if strict and hasattr(r, "ok") and not r.ok:
            raise CleanupError("清理 %s 未成功：code=%s message=%s" % (name, r.code, r.message))

    # ---- 等待异步结果（替代 XAsyncTestBaseCase 的固定延迟二次检查）----
    # 两种写法语义不同，分成两个方法，避免“断言成功返回 None”与“条件为假”混淆：
    #   wait_until   条件式：predicate 返回真值才算满足
    #   wait_assert  断言式：check 不抛 AssertionError 就算满足，返回值原样返回
    # 两者中非 AssertionError 的异常（脚本错误、传输错误）立即抛出，不会被当作“还没满足”。
    def wait_until(self, predicate, timeout=10.0, interval=0.3, desc=""):
        """反复调用 predicate，直到返回真值；其中的断言失败（AssertionError）视为“还没满足”。超时则失败并带上最后一次原因。
        predicate 里写 self.assertXxx(...) 这类断言式检查请用 wait_assert（断言成功返回 None，在这里会被当作条件为假）。"""
        deadline = time.monotonic() + timeout
        last = None
        while True:
            try:
                v = predicate()
                if v:
                    return v
                last = "条件为假" if v is not None else (
                    "条件返回 None（如果检查是 self.assertXxx 这样的断言式写法，请改用 wait_assert）")
            except AssertionError as e:
                last = str(e)
            self._wait_or_fail(deadline, timeout, interval, desc, last)

    def wait_assert(self, check, timeout=10.0, interval=0.3, desc=""):
        """反复调用 check，直到它不抛 AssertionError；返回 check 的返回值。超时则失败并带上最后一次断言信息。"""
        deadline = time.monotonic() + timeout
        while True:
            try:
                return check()
            except AssertionError as e:
                last = str(e)
            self._wait_or_fail(deadline, timeout, interval, desc, last)

    @staticmethod
    def _wait_or_fail(deadline, timeout, interval, desc, last):
        if time.monotonic() >= deadline:
            raise ExpectationError("等待超时（%ss）%s；最后一次：%s" % (timeout, "：" + desc if desc else "", last))
        time.sleep(interval)
