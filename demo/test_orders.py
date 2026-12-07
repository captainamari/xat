"""正向场景示例：创建订单 → 业务断言 → 查询验证 → cleanup 自动删除恢复。"""
from xat import case_meta


@case_meta(playbook_id="PB-DEMO-001", tags=("orders", "smoke"))
def test_create_and_get_order(order_api, cleanup):
    resp = order_api.create(sku="A-1", qty=2)
    assert resp.status_code == 201, resp.text
    order = resp.json()
    cleanup.add(order_api.delete, order["id"])

    assert order["total"] == 200
    fetched = order_api.get(order["id"])
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["qty"] == 2


@case_meta(playbook_id="PB-DEMO-002", tags=("orders", "negative"))
def test_zero_quantity_rejected(order_api):
    resp = order_api.create(sku="A-1", qty=0)
    assert resp.status_code == 400, resp.text
    assert "qty" in resp.json()["error"]
