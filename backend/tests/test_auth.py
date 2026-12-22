"""Authentication and partner isolation against the real API and database."""

import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import jwt
import pytest
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.core.auth import AUDIENCE, ISSUER, signing_key
from backend.core.session import api_session
from backend.main import app


@pytest.fixture
def accounts():
    ids = [uuid4(), uuid4(), uuid4()]
    partners = [uuid4(), uuid4(), uuid4()]
    orders = [uuid4(), uuid4(), uuid4()]
    services = [uuid4(), uuid4(), uuid4()]
    password = uuid4().hex
    with api_session() as db:
        for i in range(3):
            db.execute(text("""
                INSERT INTO oss.user_account (user_id, username, password_hash, is_admin)
                VALUES (:id, :username, :password_hash, :is_admin)
            """), {"id": ids[i], "username": f"jwt-test-{ids[i]}",
                   "password_hash": PasswordHasher().hash(password), "is_admin": i == 2})
            db.execute(text("""
                INSERT INTO oss.partner (partner_id, external_partner_id, status)
                VALUES (:id, :external, 'active')
            """), {"id": partners[i], "external": f"jwt-test-{partners[i]}"})
            db.execute(text("""
                INSERT INTO oss.service_instance
                    (service_id, partner_id, product_ref, protected_device_ref,
                     configuration_state, connection_verification_state)
                VALUES (:id, :partner, 'test', :device, 'configured', 'unknown')
            """), {"id": services[i], "partner": partners[i], "device": f"test-{services[i]}"})
            db.execute(text("""
                INSERT INTO oss.service_order
                    (order_id, partner_id, service_id, partner_order_ref, idempotency_key, request_digest, status)
                VALUES (:id, :partner, :service, 'test', 'test', 'test', 'completed')
            """), {"id": orders[i], "partner": partners[i], "service": services[i]})
            db.execute(text("""
                INSERT INTO oss.order_request (order_id, product_ref, device_ref, ntn_payload)
                VALUES (:id, 'test', 'test', CAST(:payload AS jsonb))
            """), {"id": orders[i], "payload": json.dumps({"category": "NTN_ACTIVATION", "serviceOrderItem": []})})
        for partner in partners[:2]:
            db.execute(text("INSERT INTO oss.user_partner_membership (user_id, partner_id) VALUES (:user, :partner)"),
                       {"user": ids[0], "partner": partner})
    try:
        client = TestClient(app)
        tokens = []
        for user_id in ids:
            result = client.post("/auth/login", json={"username": f"jwt-test-{user_id}", "password": password})
            assert result.status_code == 200
            tokens.append(result.json()["token"])
        yield client, ids, partners, orders, services, tokens
    finally:
        with api_session() as db:
            for user_id in ids:
                db.execute(text("DELETE FROM oss.user_account WHERE user_id = :id"), {"id": user_id})
            for order in orders:
                db.execute(text("DELETE FROM oss.order_request WHERE order_id = :id"), {"id": order})
                db.execute(text("DELETE FROM oss.service_order WHERE order_id = :id"), {"id": order})
            for service in services:
                db.execute(text("DELETE FROM oss.service_instance WHERE service_id = :id"), {"id": service})
            for partner in partners:
                db.execute(text("DELETE FROM oss.partner WHERE partner_id = :id"), {"id": partner})


def headers(token):
    return {"Authorization": f"Bearer {token}"}


def test_missing_or_short_signing_key_fails_closed(monkeypatch, tmp_path):
    monkeypatch.delenv("OSS_JWT_SECRET_FILE", raising=False)
    monkeypatch.setenv("OSS_JWT_SECRET", "too-short")
    with pytest.raises(RuntimeError):
        signing_key()

    monkeypatch.setenv("OSS_JWT_SECRET_FILE", str(tmp_path))
    with pytest.raises(RuntimeError):
        signing_key()

    monkeypatch.setenv("OSS_JWT_SECRET_FILE", str(tmp_path / "missing-key"))
    with pytest.raises(RuntimeError):
        signing_key()


def test_jwt_validation_and_revocation(accounts):
    client, ids, _, _, _, tokens = accounts
    token = tokens[0]
    assert len(token.split(".")) == 3
    assert client.get("/partners").status_code == 401
    assert client.get("/partners", headers=headers(token + "x")).status_code == 401
    now = datetime.now(timezone.utc)
    claims = {"sub": str(ids[0]), "jti": uuid4().hex, "iss": ISSUER, "aud": AUDIENCE,
              "iat": now - timedelta(hours=2), "nbf": now - timedelta(hours=2),
              "exp": now - timedelta(hours=1)}
    assert client.get("/partners", headers=headers(jwt.encode(claims, signing_key(), algorithm="HS256"))).status_code == 401
    claims["exp"] = now + timedelta(hours=1)
    claims["aud"] = "wrong-audience"
    assert client.get("/partners", headers=headers(jwt.encode(claims, signing_key(), algorithm="HS256"))).status_code == 401
    claims["aud"] = AUDIENCE
    claims["iss"] = "wrong-issuer"
    assert client.get("/partners", headers=headers(jwt.encode(claims, signing_key(), algorithm="HS256"))).status_code == 401
    claims["iss"] = ISSUER
    assert client.get("/partners", headers=headers(jwt.encode(claims, key="", algorithm="none"))).status_code == 401
    assert client.get("/partners", headers=headers(jwt.encode(claims, signing_key(), algorithm="HS256"))).status_code == 401
    assert client.get("/partners", headers=headers(tokens[2])).status_code == 200
    assert client.post("/auth/logout", headers=headers(token)).status_code == 204
    assert client.get("/partners", headers=headers(token)).status_code == 401


def test_business_and_operational_routes_require_authentication(accounts):
    client, _, _, orders, services, _ = accounts
    routes = [
        ("GET", "/partners"), ("GET", "/activation-metadata"), ("GET", "/service-orders"),
        ("GET", f"/service-orders/{orders[0]}"), ("GET", f"/service-orders/{orders[0]}/events"),
        ("GET", "/services"), ("POST", "/tmf-api/serviceOrdering/v4/serviceOrder"),
        ("GET", f"/tmf-api/serviceOrdering/v4/serviceOrder/{orders[0]}"),
        ("GET", "/tmf-api/serviceInventory/v4/service"),
        ("GET", "/tmf-api/serviceInventory/v4/service/" + str(services[0])),
        ("GET", "/reconciliation/history"),
        ("GET", "/tracing/config"),
        ("POST", "/assurance-demo/events"),
    ]
    for method, path in routes:
        assert client.request(method, path).status_code == 401, path
    assert client.get("/health/live").status_code == 200
    assert client.get("/metrics").status_code == 200
    schema = client.get("/openapi.json").json()
    assert schema["components"]["securitySchemes"]["HTTPBearer"]["scheme"] == "bearer"
    assert schema["paths"]["/partners"]["get"]["security"] == [{"HTTPBearer": []}]


def test_partner_isolation_for_lists_details_and_writes(accounts):
    client, ids, partners, orders, services, tokens = accounts
    auth = headers(tokens[0])
    assert {row["partner_id"] for row in client.get("/partners", headers=auth).json()} == {
        str(partners[0]), str(partners[1])
    }
    results = client.get("/service-orders", headers=auth).json()["orders"]
    assert {row["order_id"] for row in results} == {str(orders[0]), str(orders[1])}
    assert client.get("/service-orders", params={"partner_id": str(partners[2])}, headers=auth).status_code == 403
    for index in (0, 1):
        assert client.get(f"/service-orders/{orders[index]}", headers=auth).status_code == 200
        assert client.get(f"/service-orders/{orders[index]}/events", headers=auth).status_code == 200
        assert client.get(f"/tmf-api/serviceOrdering/v4/serviceOrder/{orders[index]}", headers=auth).status_code == 200
    assert client.get(f"/service-orders/{orders[2]}", headers=auth).status_code == 404
    assert client.get(f"/service-orders/{orders[2]}/events", headers=auth).status_code == 404
    assert client.get(f"/tmf-api/serviceOrdering/v4/serviceOrder/{orders[2]}", headers=auth).status_code == 404
    assert {row["service_id"] for row in client.get("/services", headers=auth).json()["services"]} == {
        str(services[0]), str(services[1])
    }
    assert {row["id"] for row in client.get("/tmf-api/serviceInventory/v4/service", headers=auth).json()} == {
        str(services[0]), str(services[1])
    }
    assert client.get(f"/tmf-api/serviceInventory/v4/service/{services[2]}", headers=auth).status_code == 404
    assert client.get("/services", params={"partner_id": str(partners[2])}, headers=auth).status_code == 403
    assert client.get("/tmf-api/serviceInventory/v4/service", params={"partnerId": str(partners[2])},
                      headers=auth).status_code == 403
    order = {
        "externalId": "forbidden", "partnerId": str(partners[2]), "category": "NTN_ACTIVATION",
        "serviceOrderItem": [{"id": "1", "action": "add", "service": {
            "serviceSpecification": {"id": "test"},
            "serviceCharacteristic": [
                {"name": "imsi", "value": "999990123456789"}, {"name": "msisdn", "value": "15551234567"},
                {"name": "imsiType", "value": "OSS_LOCAL"}, {"name": "dataMode", "value": "NIDD"},
                {"name": "apnName", "value": "oss.iot.nidd"}, {"name": "allowedRegions", "value": ["US"]},
                {"name": "qosTier", "value": "STANDARD"}, {"name": "subscriberState", "value": "ACTIVE"},
            ],
        }}],
    }
    assert client.post("/tmf-api/serviceOrdering/v4/serviceOrder", json=order,
                       headers={**auth, "X-Partner-ID": str(partners[2])}).status_code == 403
    assert client.get("/service-orders", headers=headers(tokens[1])).json()["orders"] == []
    assert client.get("/reconciliation/history", headers=auth).status_code == 200
    assert client.post("/reconciliation/run", headers=auth).status_code == 403
    assert client.get("/tracing/config", headers=auth).status_code == 200
    assert client.put("/tracing/config", json={"enabled": False}, headers=auth).status_code == 403
    assert client.get(f"/service-orders/{orders[2]}", headers=headers(tokens[2])).status_code == 200
    with api_session() as db:
        db.execute(text("DELETE FROM oss.user_partner_membership WHERE user_id = :user AND partner_id = :partner"),
                   {"user": ids[0], "partner": partners[0]})
    assert client.get(f"/service-orders/{orders[0]}", headers=auth).status_code == 404
