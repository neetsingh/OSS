"""Activation duplicate checks; run only against a disposable PostgreSQL database."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import func, insert, select, update

from backend.core.auth import get_auth_context
from backend.core.orm import ActivationOperation, Partner, ServiceInstance, ServiceOrder, SimulatorOperation
from backend.core.session import workflow_session
from backend.inventory import api as inventory_api
from backend.inventory.drift import classify
from backend.main import app
from backend.orders import activation_stub
from backend.orders.ntn import activation_intent


@unittest.skipUnless(os.getenv("OSS_DUPLICATE_TEST") == "1", "requires a disposable PostgreSQL database")
class DuplicateActivationTest(unittest.TestCase):
    def setUp(self):
        from types import SimpleNamespace

        app.dependency_overrides[get_auth_context] = lambda: SimpleNamespace(is_admin=True, partner_ids=frozenset())
        self.addCleanup(app.dependency_overrides.clear)
        self.partner = self.create_partner()
        self.client = TestClient(app)
        self.device = f"35{uuid4().int % 10**13:013d}"

    def create_partner(self):
        partner = uuid4()
        with workflow_session() as session:
            session.execute(insert(Partner).values(
                partner_id=partner, external_partner_id=str(partner), status="active",
            ))
        return partner

    def payload(self, reference, *, partner=None, imsi="999990123456789"):
        return {
            "externalId": reference, "partnerId": str(partner or self.partner), "category": "NTN_ACTIVATION",
            "serviceOrderItem": [{"id": "1", "action": "add", "service": {
                "serviceSpecification": {"id": "spec"},
                "serviceCharacteristic": [
                    {"name": "imsi", "value": imsi}, {"name": "msisdn", "value": "15551234567"},
                    {"name": "imsiType", "value": "OSS_LOCAL"}, {"name": "dataMode", "value": "NIDD"},
                    {"name": "apnName", "value": "example.apn"}, {"name": "allowedRegions", "value": ["US"]},
                    {"name": "qosTier", "value": "STANDARD"}, {"name": "subscriberState", "value": "ACTIVE"},
                ],
            }}],
        }

    def submit(self, payload):
        return self.client.post(
            "/tmf-api/serviceOrdering/v4/serviceOrder",
            json=payload,
            headers={"X-Correlation-ID": f"corr-{payload['externalId']}"},
        )

    def test_existing_order_states_block_duplicates_but_exact_retries_replay(self):
        for state in ("accepted", "processing", "pending_retry", "completed", "manual_review"):
            with self.subTest(state=state):
                partner = self.create_partner()
                original = self.payload("original", partner=partner)
                first = self.submit(original)
                self.assertEqual(first.status_code, 202, first.text)
                with workflow_session() as session:
                    session.execute(update(ServiceOrder).where(
                        ServiceOrder.order_id == first.json()["id"],
                    ).values(status=state))
                retry = self.submit(original)
                self.assertEqual(retry.status_code, 202, retry.text)
                self.assertEqual(retry.json()["id"], first.json()["id"])
                duplicate = self.submit(self.payload("different-reference", partner=partner))
                self.assertEqual(duplicate.status_code, 409, duplicate.text)
                self.assertIn("partner, device and subscription", duplicate.json()["detail"]["message"])

    def test_failed_order_retry_depends_on_recorded_activation(self):
        first = self.submit(self.payload("failed"))
        with workflow_session() as session:
            session.execute(update(ServiceOrder).where(ServiceOrder.order_id == first.json()["id"]).values(status="failed"))
        self.assertEqual(self.submit(self.payload("retry")).status_code, 202)

        partner = self.create_partner()
        payload = self.payload("activated", partner=partner)
        order = self.submit(payload).json()
        with workflow_session() as session:
            operation = session.scalar(select(ActivationOperation.operation_id).where(
                ActivationOperation.order_id == order["id"],
            ))
        with patch.object(activation_stub.random, "random", return_value=0.5):
            activation_stub.activate_operation(str(operation), activation_stub.OperationRequest(
                product_ref="spec", device_ref=self.device, ntn_context=activation_intent(payload),
            ))
        with workflow_session() as session:
            session.execute(update(ServiceOrder).where(ServiceOrder.order_id == order["id"]).values(status="failed"))
        self.assertEqual(self.submit(self.payload("retry", partner=partner)).status_code, 409)

    def test_other_partners_and_subscriptions_can_activate_the_same_device(self):
        other_partner = self.create_partner()
        payloads = [self.payload("first"), self.payload("second", imsi="999990123456788"),
                    self.payload("third", partner=other_partner)]
        order_ids = set()
        for payload in payloads:
            response = self.submit(payload)
            self.assertEqual(response.status_code, 202, response.text)
            order_id = response.json()["id"]
            order_ids.add(order_id)
            with workflow_session() as session:
                operation = session.scalar(select(ActivationOperation.operation_id).where(
                    ActivationOperation.order_id == order_id,
                ))
            with patch.object(activation_stub.random, "random", return_value=0.5):
                result = activation_stub.activate_operation(str(operation), activation_stub.OperationRequest(
                    product_ref="spec", device_ref=self.device, ntn_context=activation_intent(payload),
                ))
            self.assertEqual(result["status"], "completed")
            with workflow_session() as session:
                session.execute(update(ServiceOrder).where(ServiceOrder.order_id == order_id).values(status="processing"))
            inventory_api.record_activation(UUID(order_id), inventory_api.ActivationReceipt(
                activationRef=operation, orderId=order_id, partnerId=payload["partnerId"], deviceId=self.device,
            ))
        inventory = [row for row in inventory_api.reconciliation_inventory() if str(row["orderId"]) in order_ids]
        activations = [row for row in activation_stub.list_activations() if str(row["orderId"]) in order_ids]
        self.assertEqual(classify(inventory, activations)["findings"], [])
        self.assertEqual(classify(inventory[:-1], activations)["findings"][0]["reason"], "AMBIGUOUS_DEVICE")

    def test_unlinked_inventory_and_activation_require_manual_review(self):
        with workflow_session() as session:
            session.execute(insert(ServiceInstance).values(
                partner_id=self.partner, product_ref="spec", protected_device_ref=self.device,
                configuration_state="configured", connection_verification_state="unknown",
            ))
        self.assertEqual(self.submit(self.payload("unlinked-inventory")).status_code, 409)
        other_partner = self.create_partner()
        with workflow_session() as session:
            session.execute(insert(SimulatorOperation).values(
                operation_id=uuid4(), product_ref="spec", device_ref=self.device,
                status="completed", ntn_context=activation_intent(self.payload("orphan")),
            ))
        self.assertEqual(self.submit(self.payload("unlinked-activation", partner=other_partner)).status_code, 409)

    def test_inventory_linked_to_a_different_device_requires_review(self):
        requested_device = self.device
        self.device = "1" + self.device[1:]
        previous = self.submit(self.payload("previous"))
        self.assertEqual(previous.status_code, 202)
        self.device = requested_device
        with workflow_session() as session:
            service_id = session.scalar(insert(ServiceInstance).values(
                partner_id=self.partner, product_ref="spec", protected_device_ref=self.device,
                configuration_state="configured", connection_verification_state="unknown",
            ).returning(ServiceInstance.service_id))
            session.execute(update(ServiceOrder).where(
                ServiceOrder.order_id == previous.json()["id"],
            ).values(service_id=service_id))
        response = self.submit(self.payload("new"))
        self.assertEqual(response.status_code, 409, response.text)
        self.assertIn("manual review", response.json()["detail"]["message"])

    def test_concurrent_distinct_references_create_only_one_order(self):
        payloads = [self.payload("concurrent-a"), self.payload("concurrent-b")]
        barrier = Barrier(2)

        def submit(payload):
            barrier.wait(timeout=10)
            return TestClient(app).post(
                "/tmf-api/serviceOrdering/v4/serviceOrder",
                json=payload,
                headers={"X-Correlation-ID": f"corr-{payload['externalId']}"},
            ).status_code

        with ThreadPoolExecutor(max_workers=2) as executor:
            statuses = sorted(executor.map(submit, payloads))
        self.assertEqual(statuses, [202, 409])
        with workflow_session() as session:
            self.assertEqual(session.scalar(select(func.count()).select_from(ServiceOrder).where(
                ServiceOrder.partner_id == self.partner,
            )), 1)


if __name__ == "__main__":
    unittest.main()
