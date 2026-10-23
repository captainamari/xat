"""HTTP 错误状态也是可断言的业务结果，不由框架自动转成异常。"""
import os
import unittest

from xat import XBaseCase, api_call


class InvalidOrderTests(XBaseCase):
    def setup(self, context):
        context["base_url"] = os.environ.get("XAT_DEMO_URL", "http://127.0.0.1:8080").rstrip("/")

    def test_invalid_quantity(self):
        response = api_call("POST", self.context["base_url"] + "/orders", json={"qty": 0})
        self.assertEqual(response.status_code, 400, response.text)
        self.assertIn("qty", response.json()["error"])


if __name__ == "__main__":
    unittest.main()
