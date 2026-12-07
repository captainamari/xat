"""xat 内置 pytest Fixtures：资源清理登记、隔离/复用 HTTP 客户端。"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from xat.http import HttpClient


class CleanupRegistry:
    """用例级清理回调登记表（LIFO 逆序执行，单项失败不阻断其余清理）。"""

    def __init__(self) -> None:
        self._callbacks: list[tuple[Callable[..., Any], tuple[Any, ...], dict[str, Any]]] = []

    def add(self, func: Callable[..., Any], /, *args: Any, **kwargs: Any) -> None:
        if not callable(func):
            raise TypeError("cleanup.add 需要可调用对象")
        self._callbacks.append((func, args, kwargs))

    def run_all(self) -> None:
        errors: list[BaseException] = []
        while self._callbacks:
            func, args, kwargs = self._callbacks.pop()
            try:
                func(*args, **kwargs)
            except BaseException as exc:
                errors.append(exc)
        if len(errors) == 1:
            raise errors[0]
        if len(errors) > 1:
            raise BaseExceptionGroup("清理阶段发生多个异常", errors)


@pytest.fixture
def cleanup():
    """用例级逆序资源清理器：无论测试成功或失败，均在 teardown 阶段逆序执行所有已登记回调。"""
    registry = CleanupRegistry()
    yield registry
    registry.run_all()


@pytest.fixture
def xat_client():
    """函数级独立 HttpClient：每条用例拥有隔离 Session 与 Cookie，用例结束自动关闭。"""
    with HttpClient() as client:
        yield client


@pytest.fixture(scope="session")
def xat_session_client():
    """会话级共享 HttpClient：跨用例复用连接池与 Cookie，会话结束自动关闭。"""
    with HttpClient() as client:
        yield client
