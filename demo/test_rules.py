"""参数化业务规则测试：使用 pytest.mark.parametrize 替代重复样板方法。"""
import pytest
from xat import case_meta


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({"sku": "A-1"}, id="missing_qty"),
        pytest.param({"qty": None}, id="null_qty"),
        pytest.param({"qty": -1}, id="negative_qty"),
        pytest.param({"qty": "2"}, id="string_qty"),
    ],
)
@case_meta(tags=("orders", "negative"))
def test_invalid_qty_rejected(order_api, payload):
    resp = order_api.create(**payload)
    assert resp.status_code == 400, resp.text
    assert "qty" in resp.json()["error"]


@pytest.mark.parametrize("qty", [4, 5], ids=["below_limit", "at_limit"])
@case_meta(tags=("orders", "boundary"))
def test_order_within_limit(order_api, cleanup, qty):
    resp = order_api.create(qty=qty)
    assert resp.status_code == 201, resp.text
    order = resp.json()
    cleanup.add(order_api.delete, order["id"])
    assert order["qty"] == qty
    assert order["total"] == qty * 100


@case_meta(tags=("orders", "boundary", "negative"))
def test_order_above_limit_rejected(order_api):
    resp = order_api.create(qty=6)
    assert resp.status_code == 400, resp.text
    assert "must not exceed 5" in resp.json()["error"]
