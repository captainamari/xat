"""轻量有界轮询辅助；用于异步最终一致性观察，不自动重试有副作用的写请求。"""
from __future__ import annotations

import math
import time
from typing import Callable, TypeVar

T = TypeVar("T")


def wait_until(
    predicate: Callable[[], T],
    *,
    timeout: float = 10.0,
    interval: float = 0.2,
    description: str = "条件满足",
) -> T:
    """在 timeout 秒内按 interval 轮询只读断言条件，满足即返回真值，超时抛 AssertionError。

    抛出 AssertionError 以便 xat 将异步状态未收敛归类为 ASSERT_ERROR，
    与方法进程卡死的 TIMEOUT_ERROR 清晰区分。
    """
    if not callable(predicate):
        raise TypeError("predicate 必须是可调用对象")
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout 必须是有限的正数（秒）")
    if type(interval) not in (int, float) or not math.isfinite(interval) or interval <= 0:
        raise ValueError("interval 必须是有限的正数（秒）")

    deadline = time.monotonic() + timeout
    last_value = None
    attempts = 0
    while True:
        attempts += 1
        last_value = predicate()
        if last_value:
            return last_value
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AssertionError(
                f"等待超时（{timeout:g}s，已轮询 {attempts} 次）：{description}；最后结果={last_value!r}"
            )
        time.sleep(min(interval, remaining))
