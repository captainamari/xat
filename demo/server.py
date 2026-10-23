"""仅供本地演示的 HTTP 订单服务：python -m demo.server。"""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import uuid


def make_server(port=8080, wrong_total=False):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, body=None):
            data = b"" if body is None else json.dumps(body).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            if self.path != "/orders":
                return self.reply(404, {"error": "not found"})
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                if not isinstance(body, dict):
                    raise ValueError("object required")
                qty = body.get("qty")
                if type(qty) is not int or qty <= 0:
                    raise ValueError("qty must be a positive integer")
                if qty > 5:
                    raise ValueError("qty must not exceed 5 per order")
            except (ValueError, TypeError) as exc:
                return self.reply(400, {"error": str(exc)})
            order = {"id": uuid.uuid4().hex, "sku": body.get("sku", "A-1"),
                     "qty": qty, "total": 100 if wrong_total else qty * 100}
            self.server.orders[order["id"]] = order
            self.reply(201, order)

        def do_GET(self):
            if self.path == "/health":
                return self.reply(200, {"ok": True})
            if self.path == "/orders":
                return self.reply(200, list(self.server.orders.values()))
            order = self.server.orders.get(self.path.removeprefix("/orders/"))
            self.reply(200 if order else 404, order or {"error": "not found"})

        def do_DELETE(self):
            order = self.server.orders.pop(self.path.removeprefix("/orders/"), None)
            self.reply(204 if order else 404, None if order else {"error": "not found"})

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.orders = {}
    return server


def main():
    parser = argparse.ArgumentParser(description="本地演示服务")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--wrong-total", action="store_true", help="注入总价错误，验证用例能检出")
    args = parser.parse_args()
    server = make_server(args.port, args.wrong_total)
    print("Demo server: http://127.0.0.1:%d" % server.server_address[1], flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
