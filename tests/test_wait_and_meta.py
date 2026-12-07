"""有界轮询 wait_until / async_wait_until 与 @case_meta 单元测试。"""
from __future__ import annotations

import asyncio
import pytest

from xat import WaitTimeoutError, async_wait_until, case_meta, extract_case_meta, wait_until


def test_wait_until_success_and_timeout():
    ticks = iter([False, 0, {"status": "PAID"}])
    assert wait_until(lambda: next(ticks), timeout=1.0, interval=0.01) == {"status": "PAID"}

    with pytest.raises(WaitTimeoutError, match="订单支付完成") as exc_info:
        wait_until(lambda: False, timeout=0.04, interval=0.01, description="订单支付完成")
    assert isinstance(exc_info.value, AssertionError)

    with pytest.raises(ValueError):
        wait_until(lambda: True, timeout=0)


def test_async_wait_until_works_for_coroutines():
    ticks = iter([None, "READY"])

    async def probe():
        await asyncio.sleep(0.005)
        return next(ticks)

    result = asyncio.run(async_wait_until(probe, timeout=1.0, interval=0.01))
    assert result == "READY"

    async def always_false():
        return False

    with pytest.raises(WaitTimeoutError, match="异步收敛"):
        asyncio.run(async_wait_until(always_false, timeout=0.04, interval=0.01, description="异步收敛"))


@case_meta(playbook_id="PB-META-01", kb_refs=("KB-1",), tags=("meta_suite", "smoke"), owner="qa")
def test_case_meta_attached_to_pytest_item(request):
    meta = extract_case_meta(request.node)
    assert meta["playbook_id"] == "PB-META-01"
    assert meta["kb_refs"] == ["KB-1"]
    assert meta["tags"] == ["meta_suite", "smoke"]
    assert meta["owner"] == "qa"


def test_case_meta_validation_errors():
    with pytest.raises(ValueError):
        case_meta(playbook_id="   ")
    with pytest.raises(ValueError):
        case_meta(tags=("",))
    with pytest.raises(ValueError):
        case_meta(bad=float("nan"))
