"""用例上下文、日志和可修改的请求模板缓存。"""
from xat import BaseCase, JsonView, request, memoize


@memoize(maxsize=16)
def order_template(sku):
    """缓存稳定模板；实际 HTTP 请求每次都发送。"""
    return {"sku": sku, "qty": 1}


class CaseToolsTests(BaseCase):
    name = "订单模板"
    desc = "缓存模板副本，发送业务请求并清理资源"

    def setup(self, context):
        context["base_url"] = context.get_global("XAT_DEMO_URL", "http://127.0.0.1:8080").rstrip("/")
        order_template.cache_clear()
        self.addCleanup(order_template.cache_clear)
        self.log.info("准备订单模板场景")

    def test_cached_template_and_http_request(self):
        body = JsonView(order_template("A-1"))
        body.qty = 2
        self.assertEqual(order_template("A-1")["qty"], 1)
        self.assertEqual(order_template.cache_info().hits, 1)
        self.log.debug(body)
        response = request("POST", self.context["base_url"] + "/orders", json=body.to_raw())
        self.assertEqual(response.status_code, 201, response.text)
        order = JsonView(response.json())
        self.addCleanup(self.delete_order, order.id)
        self.assertEqual(order.total, 200)
        self.log.info("订单创建成功：%s", order.id, extra={"color": "green"})

    def delete_order(self, order_id):
        response = request("DELETE", self.context["base_url"] + "/orders/" + order_id)
        self.assertEqual(response.status_code, 204, response.text)
        self.log.info("订单已清理：%s", order_id)
