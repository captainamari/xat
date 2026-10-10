import xat

from .api import orders


class OrderTests(xat.TestCase):
    def test_create_then_query(self):
        order = orders.create(sku="A-1", qty=2).data
        self.defer(orders.cancel, id=order.id)           # 创建成功后立刻登记清理

        self.assertEqual(order.status, "CREATED")
        self.assertEqual(order.total, 2 * 100, "2 件 A-1 的订单总价")   # 业务预期写在断言里，不由 API 层计算；第三个参数是失败时的说明

        self.wait_until(lambda: orders.get(id=order.id).data.status == "PAID", timeout=5, desc="订单变为 PAID")
        self.assertEqual(orders.get(id=order.id).data.total, 200)

    def test_invalid_quantity_is_rejected(self):
        r = orders.create(sku="A-1", qty=0)
        self.assertEqual(r.code, 40001)                   # 业务错误：HTTP 200 + 非 0 code
        self.assertFalse(r.ok)

    def test_requires_authentication(self):
        r = orders.using(auth=None).create(sku="A-1", qty=1)
        r.expect_status(401)

    def test_unknown_order_returns_not_found(self):
        r = orders.get(id=self.ctx.uid("missing"))
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.code, 40004)
