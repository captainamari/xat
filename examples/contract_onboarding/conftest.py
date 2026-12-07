"""契约接入示例共享 Fixtures：session 级加载契约模板，function 级隔离 HTTP 客户端。"""
from __future__ import annotations

import os
from pathlib import Path
import pytest

from xat import JsonTemplateProvider


@pytest.fixture(scope="session")
def contracts() -> JsonTemplateProvider:
    return JsonTemplateProvider.from_directory(Path(__file__).resolve().parent / "contracts")


@pytest.fixture
def order_contract_api(xat_client, contracts):
    base_url = os.environ.get("XAT_DEMO_URL", "http://127.0.0.1:8080").rstrip("/")
    auth_headers = {"Authorization": "Bearer demo-internal-token"}

    class OrderContractApi:
        def create_order(self, patch=None, *, strict: bool = True):
            spec = contracts.get_spec("orders", "create_order")
            payload = contracts.build_request("orders", "create_order", patch, strict=strict)
            return xat_client.request(
                spec["method"],
                base_url + spec["path"],
                json=payload,
                headers=auth_headers,
            )

        def get_order(self, order_id: str):
            return xat_client.get(f"{base_url}/orders/{order_id}", headers=auth_headers)

        def delete_order(self, order_id: str):
            resp = xat_client.delete(f"{base_url}/orders/{order_id}", headers=auth_headers)
            assert resp.status_code == 204, resp.text

    return OrderContractApi()
