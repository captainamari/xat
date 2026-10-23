"""示例业务自己的公共代码，不属于 xat 内核。"""
import os

from xat import XBaseCase, api_call


def create_order(base_url, **fields):
    return api_call("POST", base_url + "/orders", json=fields)


class OrderCase(XBaseCase):
    def setup(self, context):
        context["base_url"] = os.environ.get("XAT_DEMO_URL", "http://127.0.0.1:8080").rstrip("/")

    def delete_order(self, order_id):
        response = api_call("DELETE", self.context["base_url"] + "/orders/" + order_id)
        self.assertEqual(response.status_code, 204, response.text)
