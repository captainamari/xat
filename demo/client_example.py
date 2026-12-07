"""可选 HttpClient 扩展；先启动 python -m demo.server，再运行 python -m demo.client_example。"""
import os

from xat import HttpClient, HttpResponse


class OrderResponse(HttpResponse):
    def error_message(self) -> str:
        return self.json().get("error", "")


class OrderClient(HttpClient):
    def prepare_request(self, spec):
        spec.headers = {**(spec.headers or {}), "X-Test-Client": "xat-demo"}
        spec.metadata["service"] = "orders"
        return spec

    def wrap_response(self, response):
        return OrderResponse(response.native_response, response.request)


def main():
    base_url = os.environ.get("XAT_DEMO_URL", "http://127.0.0.1:8080").rstrip("/")
    with OrderClient(base_url=base_url) as client:
        response = client.post("/orders", json={"qty": 0})
        assert response.status_code == 400, response.text
        assert "qty" in response.error_message()
        assert response.metadata["service"] == "orders"
        print("负向场景通过：HTTP 400 是预期响应，未创建订单。")


if __name__ == "__main__":
    main()
