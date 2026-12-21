import copy
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import func, insert, select, update

from backend.api import orders, tmf_orders_inventory as tmf
from backend.core.auth import get_auth_context
from backend.core.orm import ActivationMetadataValue, OutboxEvent, Partner, ServiceOrder
from backend.core.session import workflow_session
from backend.main import app
from backend.orders.service import _compute_request_digest


class TMFContractTest(unittest.TestCase):
    def setUp(self):
        app.dependency_overrides[get_auth_context] = lambda: SimpleNamespace(
            is_admin=True,
            partner_ids=frozenset(),
            permissions=frozenset({
                "orders:read", "orders:write", "bulk_orders:write",
                "inventory:read", "reconciliation:read", "reconciliation:run", "tracing:manage",
            }),
        )
        self.addCleanup(app.dependency_overrides.clear)

    def test_activation_metadata_returns_only_active_reference_values(self):
        with workflow_session() as session:
            session.execute(insert(ActivationMetadataValue).values(
                type_key="region", code="ZZ", label="Custom region",
                sort_order=100, is_active=True, is_illustrative=False,
            ))
            session.execute(insert(ActivationMetadataValue).values(
                type_key="region", code="XX", label="Inactive region",
                sort_order=101, is_active=False, is_illustrative=False,
            ))
            with patch.object(orders, "connect", side_effect=lambda: nullcontext(session)):
                response = TestClient(app).get("/activation-metadata")
            self.assertEqual(response.status_code, 200)
            values = response.json()
            self.assertEqual({value["type_key"] for value in values}, {
                "category", "action", "state", "priority", "serviceSpecification",
                "imsiType", "dataMode", "apnName", "region", "qosTier", "subscriberState", "roamingRoute",
            })
            self.assertIn({"type_key": "region", "code": "ZZ", "label": "Custom region",
                           "is_illustrative": False, "description": None}, values)
            self.assertNotIn("XX", [value["code"] for value in values if value["type_key"] == "region"])
            self.assertTrue(next(value["is_illustrative"] for value in values
                                 if value["type_key"] == "region" and value["code"] == "US"))
            specification = next(value for value in values if value["type_key"] == "serviceSpecification"
                                 and value["code"] == "NTN_IoT_Connectivity_CFS")
            self.assertIn("NTN connectivity profile", specification["description"])
            self.assertEqual(specification["defaults"], {
                "qosTier": "STANDARD", "apnName": "oss.iot.nidd", "dataMode": "NIDD", "priority": "2",
            })
            session.execute(update(ActivationMetadataValue).where(
                ActivationMetadataValue.type_key == "apnName",
                ActivationMetadataValue.code == "oss.iot.nidd",
            ).values(is_active=False))
            with patch.object(orders, "connect", side_effect=lambda: nullcontext(session)):
                response = TestClient(app).get("/activation-metadata")
            specification = next(value for value in response.json()
                                 if value["type_key"] == "serviceSpecification"
                                 and value["code"] == "NTN_IoT_Connectivity_CFS")
            self.assertNotIn("apnName", specification["defaults"])
            session.rollback()

    def test_ntn_payload_is_preserved_and_included_in_idempotency_digest(self):
        partner_id, order_id = uuid4(), uuid4()
        payload = {
            "externalId": "ntn-ref", "partnerId": str(partner_id), "category": "NTN_ACTIVATION",
            "priority": "1", "serviceOrderItem": [{
                "id": "1", "action": "add", "service": {
                    "serviceSpecification": {"id": "NTN_IoT_Connectivity_CFS", "name": "NTN IoT Connectivity"},
                    "serviceCharacteristic": [
                        {"name": "imsi", "value": "999990123456789"},
                        {"name": "msisdn", "value": "15551234567"},
                        {"name": "imsiType", "value": "OSS_LOCAL"},
                        {"name": "dataMode", "value": "NIDD"},
                        {"name": "apnName", "value": "oss.iot.nidd"},
                        {"name": "allowedRegions", "value": ["US", "CA", "IN"]},
                        {"name": "qosTier", "value": "STANDARD"},
                        {"name": "subscriberState", "value": "ACTIVE"},
                    ],
                },
            }],
        }
        saved = []

        def fake_submit(conn, partner, reference, key, product, device, **kwargs):
            context = kwargs["ntn_payload"]
            saved.append(_compute_request_digest(product, device, ntn_payload=context))
            return {"order_id": order_id}, len(saved) == 1

        def fake_find(conn, value):
            return {
                "order_id": order_id, "partner_order_ref": "ntn-ref", "partner_id": partner_id,
                "status": "accepted", "correlation_id": "test", "created_at": None, "updated_at": None,
                "device_ref": "356938035643809", "iccid": None, "product_ref": "NTN_IoT_Connectivity_CFS",
                "ntn_payload": tmf.TMFOrder.model_validate(payload).model_dump(mode="json", exclude_none=True),
            }

        with patch.object(tmf, "connect", return_value=nullcontext(None)), \
                patch.object(tmf, "submit", side_effect=fake_submit), \
                patch.object(tmf, "find_order", side_effect=fake_find):
            client = TestClient(app)
            path = "/tmf-api/serviceOrdering/v4/serviceOrder"
            hdr = {"X-Correlation-ID": "test-corr-1"}
            first = client.post(path, json=payload, headers=hdr)
            reordered = copy.deepcopy(payload)
            reordered["serviceOrderItem"][0]["service"]["serviceCharacteristic"].reverse()
            replay = client.post(path, json=reordered, headers=hdr)
            changed = copy.deepcopy(payload)
            changed["serviceOrderItem"][0]["service"]["serviceCharacteristic"][-2]["value"] = "PREMIUM"
            self.assertEqual(client.post(path, json=changed, headers=hdr).status_code, 202)
        self.assertEqual((first.status_code, replay.status_code), (202, 202))
        self.assertEqual(first.json()["state"], "acknowledged")
        self.assertTrue(first.json()["simulation"])
        self.assertEqual(first.json()["serviceOrderItem"], payload["serviceOrderItem"])
        self.assertEqual(saved[0], saved[1])
        self.assertNotEqual(saved[0], saved[2])

    def test_ntn_rejects_malformed_or_duplicate_characteristics(self):
        payload = {
            "externalId": "ntn-ref", "partnerId": str(uuid4()), "category": "NTN_ACTIVATION",
            "serviceOrderItem": [{"id": "1", "action": "add", "service": {
                "serviceSpecification": {"id": "spec"},
                "serviceCharacteristic": [
                    {"name": "imsi", "value": "not-an-imsi"}, {"name": "msisdn", "value": "15551234567"},
                    {"name": "imsiType", "value": "OSS_LOCAL"}, {"name": "dataMode", "value": "NIDD"},
                    {"name": "apnName", "value": "apn"}, {"name": "allowedRegions", "value": ["US"]},
                    {"name": "qosTier", "value": "STANDARD"}, {"name": "subscriberState", "value": "ACTIVE"},
                ],
            }}],
        }
        client = TestClient(app)
        path = "/tmf-api/serviceOrdering/v4/serviceOrder"
        self.assertEqual(client.post(path, json=payload).status_code, 400)
        payload["serviceOrderItem"][0]["service"]["serviceCharacteristic"][0]["value"] = "999990123456789"
        payload["serviceOrderItem"][0]["service"]["serviceCharacteristic"].append(
            {"name": "imsi", "value": "999990123456789"},
        )
        self.assertEqual(client.post(path, json=payload).status_code, 400)

    def test_ntn_route_and_required_state_validation(self):
        payload = {
            "externalId": "ntn-ref", "partnerId": str(uuid4()), "category": "NTN_ACTIVATION",
            "priority": "1", "serviceOrderItem": [{"id": "1", "action": "add", "service": {
                "serviceSpecification": {"id": "spec"},
                "serviceCharacteristic": [
                    {"name": "imsi", "value": "999990123456789"}, {"name": "msisdn", "value": "15551234567"},
                    {"name": "imsiType", "value": "MNO_ROAMING"}, {"name": "dataMode", "value": "NIDD"},
                    {"name": "apnName", "value": "apn"}, {"name": "allowedRegions", "value": ["US"]},
                    {"name": "qosTier", "value": "STANDARD"}, {"name": "subscriberState", "value": "PARKED"},
                    {"name": "roamingRoutes", "value": ["S6a", "SGd"]},
                ],
            }}],
        }
        client = TestClient(app)
        path = "/tmf-api/serviceOrdering/v4/serviceOrder"
        values = payload["serviceOrderItem"][0]["service"]["serviceCharacteristic"]
        for routes in ([], ["S6a", "S6a"], ["S6a", "invalid"]):
            values[-1]["value"] = routes
            self.assertEqual(client.post(path, json=payload).status_code, 400)
        values.pop()
        self.assertEqual(client.post(path, json=payload).status_code, 400)
        values.append({"name": "roamingRoutes", "value": ["S8"]})
        values[2]["value"] = "OSS_LOCAL"
        self.assertEqual(client.post(path, json=payload).status_code, 400)
        values.pop()
        values.pop()
        self.assertEqual(client.post(path, json=payload).status_code, 400)

    def test_ntn_database_replay_and_conflict(self):
        partner_id = uuid4()
        payload = {
            "externalId": "ntn-db", "partnerId": str(partner_id), "category": "NTN_ACTIVATION",
            "serviceOrderItem": [{"id": "1", "action": "add", "service": {
                "serviceSpecification": {"id": "spec"},
                "serviceCharacteristic": [
                    {"name": "imsi", "value": "999990123456789"}, {"name": "msisdn", "value": "15551234567"},
                    {"name": "imsiType", "value": "MNO_ROAMING"}, {"name": "dataMode", "value": "NIDD"},
                    {"name": "apnName", "value": "apn"}, {"name": "allowedRegions", "value": ["US"]},
                    {"name": "subscriberState", "value": "ACTIVE"},
                    {"name": "roamingRoutes", "value": ["S6a"]},
                    {"name": "qosTier", "value": "STANDARD"},
                ],
            }}],
        }
        with workflow_session() as session:
            session.execute(insert(Partner).values(
                partner_id=partner_id, external_partner_id=str(partner_id), status="active",
            ))
            with patch.object(tmf, "connect", side_effect=lambda: nullcontext(session)):
                client = TestClient(app)
                path = "/tmf-api/serviceOrdering/v4/serviceOrder"
                hdr = {"X-Correlation-ID": "test-corr-replay"}
                first = client.post(path, json=payload, headers=hdr)
                replay = client.post(path, json=payload, headers=hdr)
                self.assertEqual((first.status_code, replay.status_code), (202, 202))
                self.assertEqual(first.json()["id"], replay.json()["id"])
                self.assertEqual(client.get(path + "/" + first.json()["id"]).json(), first.json())
                self.assertEqual(session.scalar(select(func.count()).select_from(OutboxEvent).where(
                    OutboxEvent.order_id == first.json()["id"],
                )), 1)
                payload["serviceOrderItem"][0]["service"]["serviceCharacteristic"][-1]["value"] = "PREMIUM"
                self.assertEqual(client.post(path, json=payload, headers=hdr).status_code, 409)
            session.rollback()

    def test_enriched_order_replay_canonicalizes_routes_and_rejects_changed_intent(self):
        partner_id = uuid4()
        payload = {
            "externalId": "enriched-ntn-db", "partnerId": str(partner_id), "category": "NTN_ACTIVATION",
            "priority": "1", "serviceOrderItem": [{"id": "1", "action": "add", "service": {
                "serviceSpecification": {"id": "spec"},
                "serviceCharacteristic": [
                    {"name": "imsi", "value": "999990123456789"}, {"name": "msisdn", "value": "15551234567"},
                    {"name": "imsiType", "value": "MNO_ROAMING"}, {"name": "dataMode", "value": "NIDD"},
                    {"name": "apnName", "value": "apn"}, {"name": "allowedRegions", "value": ["US"]},
                    {"name": "qosTier", "value": "STANDARD"}, {"name": "subscriberState", "value": "PARKED"},
                    {"name": "roamingRoutes", "value": ["S8", "S6a"]},
                ],
            }}],
        }
        with workflow_session() as session:
            session.execute(insert(Partner).values(
                partner_id=partner_id, external_partner_id=str(partner_id), status="active",
            ))
            with patch.object(tmf, "connect", side_effect=lambda: nullcontext(session)):
                client = TestClient(app)
                path = "/tmf-api/serviceOrdering/v4/serviceOrder"
                hdr = {"X-Correlation-ID": "test-corr-roaming"}
                first = client.post(path, json=payload, headers=hdr)
                payload["serviceOrderItem"][0]["service"]["serviceCharacteristic"][-1]["value"].reverse()
                replay = client.post(path, json=payload, headers=hdr)
                self.assertEqual((first.status_code, replay.status_code), (202, 202))
                self.assertEqual(first.json()["id"], replay.json()["id"])
                self.assertEqual(first.json()["simulationScope"], "ntn-intent-simulation")
                payload["serviceOrderItem"][0]["service"]["serviceCharacteristic"][-2]["value"] = "ACTIVE"
                self.assertEqual(client.post(path, json=payload, headers=hdr).status_code, 409)
            session.rollback()

    def test_validation_is_structured_bad_request(self):
        client = TestClient(app)
        path = "/tmf-api/serviceOrdering/v4/serviceOrder"
        response = client.post(path, json={})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["code"], "INVALID_REQUEST")
        self.assertTrue(response.json()["errors"])
        response = client.post(path, json={
            "externalId": "ref", "partnerId": str(uuid4()), "serviceOrderItem": [
                {"service": {"characteristic": [
                    {"name": "deviceId", "value": "a"},
                    {"name": "deviceId", "value": "b"},
                    {"name": "iccid", "value": "123"},
                ]}},
            ],
        })
        self.assertEqual(response.status_code, 400)

