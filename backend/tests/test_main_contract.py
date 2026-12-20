"""Characterize the main API without connecting to external services."""

from contextlib import contextmanager
from unittest.mock import MagicMock
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.api import inventory as inventory_api, orders as orders_api
from backend.core.auth import get_auth_context
from backend.main import app


@pytest.fixture(autouse=True)
def admin_context():
    app.dependency_overrides[get_auth_context] = lambda: SimpleNamespace(is_admin=True, partner_ids=frozenset())
    yield
    app.dependency_overrides.clear()


@contextmanager
def fake_connection():
    yield MagicMock()


def test_removed_order_endpoints():
    client = TestClient(app)
    assert client.post("/service-orders", json={}).status_code == 405
    assert client.post("/service-orders/batch", json={}).status_code in (404, 405)
    assert client.get("/drift-demos").status_code == 404
    assert client.get("/assurance/api/assurance/health").status_code == 404
    assert client.get("/ntn-inventory/resources").status_code == 404


def test_order_listing_cursor_and_inventory_filters(monkeypatch):
    order_id = uuid4()
    payload = {
        "category": "NTN_ACTIVATION", "priority": "1",
        "serviceOrderItem": [{"service": {
            "serviceSpecification": {"id": "spec", "name": "Example"},
            "serviceCharacteristic": [{"name": "imsi", "value": "999990123456789"}],
        }}],
    }
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value = [
        {"order_id": str(order_id), "created_at": "2026-01-01T00:00:00Z", "ntn_payload": payload},
        {"order_id": str(uuid4()), "created_at": "2025-01-01T00:00:00Z", "ntn_payload": None},
    ]

    @contextmanager
    def connection():
        yield conn

    monkeypatch.setattr(orders_api, "connect", connection)
    monkeypatch.setattr(inventory_api, "connect", connection)
    client = TestClient(app)
    response = client.get("/service-orders", params={"limit": 1})
    assert response.status_code == 200
    assert response.json()["next_cursor"] == {
        "order_id": str(order_id), "created_at": "2026-01-01T00:00:00Z",
    }
    assert response.json()["orders"][0]["ntn_payload"] == payload
    assert "ntn_payload" in conn.execute.call_args.args[0].selected_columns
    response = client.get("/service-orders", params={"limit": 2})
    assert response.json()["orders"][1]["ntn_payload"] is None

    response = client.get("/services", params={"device": "device", "state": "configured"})
    assert response.status_code == 200
    assert response.json()["count"] == 2
