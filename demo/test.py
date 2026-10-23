"""准备条件 → 创建并查询订单 → 业务断言 → 删除订单。"""
import os
import unittest

from xat import XBaseCase, api_call


class OrderTests(XBaseCase):
    def setup(self, context):
        context["base_url"] = os.environ.get("XAT_DEMO_URL", "http://127.0.0.1:8080").rstrip("/")
        context["order_id"] = None

    def test_create_and_get(self):
        ctx = self.context
        response = api_call("POST", ctx["base_url"] + "/orders", json={"sku": "A-1", "qty": 2})
        self.assertEqual(response.status_code, 201, response.text)
        order = response.json()
        ctx["order_id"] = order["id"]  # 尽早保存资源 ID，后续断言失败仍可清理
        self.assertEqual(order["total"], 200, "两件商品的总价")
        response = api_call("GET", ctx["base_url"] + "/orders/" + order["id"])
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["qty"], 2)

    def teardown(self, context):
        if context["order_id"] is not None:
            response = api_call("DELETE", context["base_url"] + "/orders/" + context["order_id"])
            self.assertEqual(response.status_code, 204, response.text)


if __name__ == "__main__":
    unittest.main()
