"""团队接入参考：契约模板 + 强类型校验 + @case_meta + 异步轮询 + cleanup 自动恢复。

运行方式（先启动 python -m demo.server）：
    xatrun examples/contract_onboarding -n 2 -o report.json --junitxml report.xml -v
    xatrun examples/contract_onboarding -m "orders and smoke" -v
    xatrun examples/contract_onboarding -m "negative" -v
"""
from __future__ import annotations

import pytest
from xat import OMIT, RequestContractError, case_meta, wait_until


@case_meta(playbook_id="PB-ORD-001", kb_refs=("KB-ORD-CREATE-01",), tags=("orders", "smoke"))
def test_create_order_from_contract_template(order_contract_api, contracts, cleanup):
    """正向场景：仅填差异字段 qty，按契约校验响应必填路径与字段类型。"""
    resp = order_contract_api.create_order({"qty": 3})
    assert resp.status_code == 201, resp.text
    order = resp.json()
    contracts.validate_response("orders", "create_order", order)

    cleanup.add(order_contract_api.delete_order, order["id"])
    assert order["qty"] == 3
    assert order["total"] == 300

    fetched = wait_until(
        lambda: (r := order_contract_api.get_order(order["id"])).status_code == 200 and r.json(),
        timeout=2.0,
        interval=0.05,
        description="新创建的订单可查询到",
    )
    assert fetched["total"] == 300


@case_meta(playbook_id="PB-ORD-002", kb_refs=("KB-ORD-QTY-01",), tags=("orders", "negative"))
def test_omit_required_qty_rejected(order_contract_api):
    """负向场景：使用 OMIT 显式移除必填字段 qty，验证服务端拒绝。"""
    resp = order_contract_api.create_order({"qty": OMIT})
    assert resp.status_code == 400, resp.text
    assert "qty" in resp.json()["error"]


@case_meta(playbook_id="PB-ORD-003", kb_refs=("KB-ORD-QTY-02",), tags=("orders", "negative"))
def test_string_qty_strict_guard_and_negative_passthrough(order_contract_api, contracts):
    """负向场景：strict=True 会在客户端拦截非法标量类型；strict=False 透传给服务端校验。"""
    with pytest.raises(RequestContractError):
        contracts.build_request("orders", "create_order", {"qty": "2"}, strict=True)

    resp = order_contract_api.create_order({"qty": "2"}, strict=False)
    assert resp.status_code == 400, resp.text
    assert "qty" in resp.json()["error"]
