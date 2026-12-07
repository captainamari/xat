"""HTTP 客户端、原样抓包与可选自定义脱敏钩子测试。"""
from __future__ import annotations

import threading
import pytest

from demo.server import make_server
from xat import (
    HttpClient,
    HttpRequest,
    HttpResponse,
    configure_http_logging,
    configure_http_redactor,
    get_current_exchanges,
    request,
)


@pytest.fixture
def demo_server_url():
    server = make_server(0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def test_request_and_raw_capture_without_default_redaction(demo_server_url):
    resp = request(
        "POST",
        f"{demo_server_url}/orders",
        json={"sku": "A-1", "qty": 2},
        headers={"Authorization": "Bearer raw-internal-token"},
    )
    assert resp.status_code == 201
    order_id = resp.json()["id"]
    request("DELETE", f"{demo_server_url}/orders/{order_id}")

    exchanges = get_current_exchanges()
    assert len(exchanges) == 2
    first = exchanges[0]
    # 默认不脱敏，原样记录便于内部排障
    assert first["headers"]["Authorization"] == "Bearer raw-internal-token"
    assert first["status_code"] == 201
    assert first["response_body"]["total"] == 200
    assert "pending" not in first


def test_optional_redactor_hook_can_transform_captured_exchanges(demo_server_url, cleanup):
    def mask_auth(entry: dict) -> dict:
        copied = dict(entry)
        headers = dict(copied.get("headers") or {})
        if "Authorization" in headers:
            headers["Authorization"] = "***"
        copied["headers"] = headers
        return copied

    configure_http_redactor(mask_auth)
    cleanup.add(configure_http_redactor, None)

    resp = request("GET", f"{demo_server_url}/health", headers={"Authorization": "Bearer secret"})
    assert resp.status_code == 200
    exchanges = get_current_exchanges()
    assert exchanges[-1]["headers"]["Authorization"] == "***"


def test_http_client_base_url_hooks_and_lifecycle(demo_server_url):
    class CustomClient(HttpClient):
        def prepare_request(self, spec: HttpRequest) -> HttpRequest:
            spec.headers = {**(spec.headers or {}), "X-Custom": "1"}
            spec.metadata["tag"] = "orders"
            return spec

        def wrap_response(self, response: HttpResponse) -> HttpResponse:
            response.metadata["wrapped"] = True
            return response

    with CustomClient(base_url=demo_server_url) as client:
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json()["ok"] is True
        assert resp.metadata == {"tag": "orders", "wrapped": True}

    with pytest.raises(RuntimeError, match="已关闭"):
        client.get("/health")


def test_request_rejects_both_json_and_data():
    with pytest.raises(ValueError, match="二选一"):
        request("POST", "http://127.0.0.1:1/x", json={"a": 1}, data="raw")


def test_configure_http_logging_validation(cleanup):
    cleanup.add(configure_http_logging, "brief")
    configure_http_logging("full")
    configure_http_logging("off")
    with pytest.raises(ValueError):
        configure_http_logging("invalid")
