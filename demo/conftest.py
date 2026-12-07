"""demo 业务共享 Fixtures：基于 pytest 依赖注入提供基础地址与订单接口客户端。"""
from __future__ import annotations

import os
import pytest


@pytest.fixture(scope="session")
def demo_base_url() -> str:
    return os.environ.get("XAT_DEMO_URL", "http://127.0.0.1:8080").rstrip("/")


@pytest.fixture
def order_api(xat_client, demo_base_url):
    class OrderApi:
        def create(self, **fields):
            return xat_client.post(f"{demo_base_url}/orders", json=fields)

        def get(self, order_id: str):
            return xat_client.get(f"{demo_base_url}/orders/{order_id}")

        def delete(self, order_id: str):
            resp = xat_client.delete(f"{demo_base_url}/orders/{order_id}")
            assert resp.status_code == 204, resp.text

    return OrderApi()
