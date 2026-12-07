"""轻量有界轮询辅助：用于异步最终一致性观察，不重试有副作用的写请求。"""
from __future__ import annotations

import asyncio
import inspect
import math
import time
from typing import Awaitable, Callable, TypeVar

T = TypeVar("T")


class WaitTimeoutError(AssertionError):
    """异步状态在有界轮询时间内未收敛（继承 AssertionError，归类为 ASSERT_ERROR）。"""


def _validate_wait_args(predicate, timeout: float, interval: float) -> None:
    if not callable(predicate):
        raise TypeError("predicate 必须是可调用对象")
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout 必须是有限的正数（秒）")
    if type(interval) not in (int, float) or not math.isfinite(interval) or interval <= 0:
        raise ValueError("interval 必须是有限的正数（秒）")


def wait_until(
    predicate: Callable[[], T],
    *,
    timeout: float = 10.0,
    interval: float = 0.2,
    description: str = "条件满足",
) -> T:
    """在 timeout 秒内按 interval 轮询只读断言条件，满足返回真值，超时抛 WaitTimeoutError。"""
    _validate_wait_args(predicate, timeout, interval)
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
            raise WaitTimeoutError(
                f"等待超时（{timeout:g}s，已轮询 {attempts} 次）：{description}；最后结果={last_value!r}"
            )
        time.sleep(min(interval, remaining))


async def async_wait_until(
    predicate: Callable[[], T | Awaitable[T]],
    *,
    timeout: float = 10.0,
    interval: float = 0.2,
    description: str = "条件满足",
) -> T:
    """异步版有界轮询，支持同步或协程 predicate。"""
    _validate_wait_args(predicate, timeout, interval)
    deadline = time.monotonic() + timeout
    last_value = None
    attempts = 0
    while True:
        attempts += 1
        result = predicate()
        last_value = await result if inspect.isawaitable(result) else result
        if last_value:
            return last_value
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise WaitTimeoutError(
                f"等待超时（{timeout:g}s，已轮询 {attempts} 次）：{description}；最后结果={last_value!r}"
            )
        await asyncio.sleep(min(interval, remaining))
