"""虚构的订单服务（被测对象，仅用于原型验证）。

信封：{"code": 0, "msg": "ok", "data": {...}}；业务错误用 HTTP 200 加非 0 code。
可注入缺陷（defect）：
  wrong_total   总价算错（业务状态错误）
  drop_field    响应缺少 total 字段（结构错误）
  no_auth_check 不校验 token（鉴权错误）
"""
import json
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PRICES = {"A-1": 100, "B-2": 250}
PAID_AFTER_SECONDS = 0.3   # 创建后经过这段时间状态才变为 PAID，用于演示 wait_until


def make_server(defect=None, token="t0k3n", port=0):
    orders, lock = {}, threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, http, code, msg="ok", data=None):
            body = json.dumps({"code": code, "msg": msg, "data": data}).encode()
            self.send_response(http)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _authed(self):
            if defect == "no_auth_check":
                return True
            return self.headers.get("Authorization") == "Bearer " + token

        def _view(self, o):
            status = "PAID" if time.time() - o["created"] >= PAID_AFTER_SECONDS else "CREATED"
            v = {"id": o["id"], "sku": o["sku"], "qty": o["qty"], "total": o["total"], "status": status}
            if defect == "drop_field":
                v.pop("total")
            return v

        def do_POST(self):
            if not self._authed():
                return self._send(401, 40100, "unauthorized")
            if self.path != "/orders":
                return self._send(404, 40400, "no such path")
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            sku, qty = body.get("sku"), body.get("qty", 0)
            if sku not in PRICES or not isinstance(qty, int) or qty <= 0:
                return self._send(200, 40001, "invalid sku or qty")
            total = PRICES[sku] * qty if defect != "wrong_total" else PRICES[sku]
            o = {"id": uuid.uuid4().hex[:8], "sku": sku, "qty": qty, "total": total, "created": time.time()}
            with lock:
                orders[o["id"]] = o
            self._send(200, 0, "ok", self._view(o))

        def do_GET(self):
            if not self._authed():
                return self._send(401, 40100, "unauthorized")
            oid = self.path.rsplit("/", 1)[-1].split("?")[0]
            o = orders.get(oid)
            if o is None:
                return self._send(404, 40004, "order not found")
            self._send(200, 0, "ok", self._view(o))

        def do_DELETE(self):
            if not self._authed():
                return self._send(401, 40100, "unauthorized")
            oid = self.path.rsplit("/", 1)[-1]
            with lock:
                o = orders.pop(oid, None)
            if o is None:
                return self._send(404, 40004, "order not found")
            self._send(200, 0, "ok", {"id": oid})

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.orders = orders
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, "http://127.0.0.1:%d" % server.server_address[1]


if __name__ == "__main__":
    # 手动启动示例服务：python examples/order_service.py [--port 8080] [--token demo-token] [--defect wrong_total]
    import argparse

    ap = argparse.ArgumentParser(description="虚构的订单服务（xat 示例的被测对象）")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--token", default="demo-token", help="合法的 Bearer token，测试侧用环境变量 ORDER_TOKEN 提供同一个值")
    ap.add_argument("--defect", choices=["wrong_total", "drop_field", "no_auth_check"],
                    help="注入一个缺陷，用来观察 xat 如何报告失败")
    a = ap.parse_args()
    _server, _url = make_server(defect=a.defect, token=a.token, port=a.port)
    print("订单服务已启动：%s（token=%s，缺陷=%s）；Ctrl+C 退出" % (_url, a.token, a.defect or "无"), flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        _server.shutdown()
