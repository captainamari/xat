"""一个测试方法对应一个场景；每次独立准备并回收资源。"""
from .helpers import OrderCase, create_order


class RequiredAndTypeTests(OrderCase):
    def assert_rejected(self, **fields):
        response = create_order(self.context["base_url"], **fields)
        self.assertEqual(response.status_code, 400, response.text)
        self.assertIn("qty", response.json()["error"])

    def test_missing_quantity(self):
        """数量是必填字段。"""
        self.assert_rejected(sku="A-1")

    def test_null_quantity(self):
        """数量不能为 null。"""
        self.assert_rejected(qty=None)

    def test_negative_quantity(self):
        """负数不能创建订单。"""
        self.assert_rejected(qty=-1)

    def test_string_quantity(self):
        """字符串不能代替整数。"""
        self.assert_rejected(qty="2")


class OrderLimitTests(OrderCase):
    def assert_accepted(self, quantity):
        response = create_order(self.context["base_url"], qty=quantity)
        self.assertEqual(response.status_code, 201, response.text)
        order = response.json()
        self.addCleanup(self.delete_order, order["id"])
        self.assertEqual(order["qty"], quantity)
        self.assertEqual(order["total"], quantity * 100)

    def test_below_order_limit(self):
        """单笔限购 5 件，购买 4 件允许。"""
        self.assert_accepted(4)

    def test_at_order_limit(self):
        """单笔限购 5 件，购买 5 件允许。"""
        self.assert_accepted(5)

    def test_above_order_limit(self):
        """购买 6 件返回业务错误。"""
        response = create_order(self.context["base_url"], qty=6)
        self.assertEqual(response.status_code, 400, response.text)
        self.assertIn("must not exceed 5", response.json()["error"])
