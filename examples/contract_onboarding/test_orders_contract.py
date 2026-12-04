"""团队接入参考：契约模板 + @case_meta + 脱敏日志 + 轮询断言 + 每日回归标签。

运行方式（先启动 python -m demo.server）：
    xatrun examples/contract_onboarding/test_orders_contract.py -v --redact-http --junit-xml report.xml --json-report report.json
    xatrun examples/contract_onboarding/test_orders_contract.py --tag smoke -v
"""
from __future__ import annotations

import os
from pathlib import Path

from xat import BaseCase, JsonTemplateProvider, JsonView, OMIT, case_meta, request, wait_until

CONTRACTS = JsonTemplateProvider.from_directory(Path(__file__).resolve().parent / "contracts")


class OrderContractCase(BaseCase):
    """团队自定义业务基类：封装 Python 可测试性 API 与统一资源清理。"""

    def setup(self, context):
        context["base_url"] = os.environ.get("XAT_DEMO_URL", "http://127.0.0.1:8080").rstrip("/")
        context["auth_headers"] = {"Authorization": "Bearer demo-secret-token"}

    def api_create_order(self, patch=None, *, strict=True):
        spec = CONTRACTS.get_spec("orders", "create_order")
        payload = CONTRACTS.build_request("orders", "create_order", patch, strict=strict)
        return request(
            spec["method"],
            self.context["base_url"] + spec["path"],
            json=payload,
            headers=self.context["auth_headers"],
        )

    def api_get_order(self, order_id):
        return request("GET", f"{self.context['base_url']}/orders/{order_id}")

    def api_delete_order(self, order_id):
        response = request("DELETE", f"{self.context['base_url']}/orders/{order_id}")
        self.assertEqual(response.status_code, 204, response.text)


@case_meta(tags=("orders", "regression"))
class OrderContractTests(OrderContractCase):
    @case_meta(playbook_id="PB-ORD-001", kb_refs=("KB-ORD-CREATE-01",), tags=("smoke",))
    def test_create_order_from_contract_template(self):
        """正向场景：只覆盖业务差异字段 qty，并按契约校验响应必填字段与最终查询状态。"""
        response = self.api_create_order({"qty": 3})
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        CONTRACTS.validate_response("orders", "create_order", body)

        order = JsonView(body)
        self.addCleanup(self.api_delete_order, order.id)
        self.assertEqual(order.qty, 3)
        self.assertEqual(order.total, 300)

        # 演示有界轮询：同步服务第 1 次即通过，异步服务可在 timeout 内等待收敛。
        fetched = wait_until(
            lambda: (r := self.api_get_order(order.id)).status_code == 200 and r.json(),
            timeout=2.0,
            interval=0.05,
            description="新创建的订单可查询到",
        )
        self.assertEqual(fetched["total"], 300)

    @case_meta(playbook_id="PB-ORD-002", kb_refs=("KB-ORD-QTY-01",), tags=("negative",))
    def test_omit_required_qty_rejected(self):
        """负向场景：使用 OMIT 显式移除必填字段 qty，验证服务端拒绝。"""
        response = self.api_create_order({"qty": OMIT})
        self.assertEqual(response.status_code, 400, response.text)
        self.assertIn("qty", response.json()["error"])

    @case_meta(playbook_id="PB-ORD-003", kb_refs=("KB-ORD-QTY-02",), tags=("negative",))
    def test_string_qty_bypasses_client_conversion(self):
        """负向场景：传 strict=False 保留原始字符串类型，验证服务端参数校验。"""
        response = self.api_create_order({"qty": "2"}, strict=False)
        self.assertEqual(response.status_code, 400, response.text)
        self.assertIn("qty", response.json()["error"])
