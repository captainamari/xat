"""业务包：订单服务的可测试性封装。接入一个新服务通常只需要写这样一个文件。"""
import xat


class OrderApi(xat.Service):
    name = "orders"                       # base_url 取配置 orders.base_url（或环境变量 XAT_ORDERS_BASE_URL）
    auth = xat.Bearer(env="ORDER_TOKEN")  # token 来自环境变量

    def parse(self, resp):
        """订单服务的信封：{"code", "msg", "data"}，code==0 才算成功。"""
        body = resp.json(strict=False)
        if body is None:
            return xat.Parsed(False, resp.status_code, "响应不是 JSON", None)
        ok = 200 <= resp.status_code < 300 and body.get("code") == 0
        return xat.Parsed(ok, body.get("code", resp.status_code), body.get("msg"), body.get("data"))

    create = xat.Endpoint("POST", "/orders")
    get = xat.Endpoint("GET", "/orders/{id}")
    cancel = xat.Endpoint("DELETE", "/orders/{id}")


orders = OrderApi()
