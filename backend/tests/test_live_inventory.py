"""Database tests use a rolled-back transaction and never modify shared records."""

import os
import json
import unittest
from contextlib import nullcontext
from unittest.mock import Mock, patch
from uuid import uuid4

from kafka.errors import KafkaTimeoutError
from fastapi import HTTPException

from backend.orders import activation_stub as simulator, orchestrator, relay
from backend.inventory.reconcile import reconcile

DEVICE = "356938035643809"


def intent(device=DEVICE):
    return {
        "imsi": device, "msisdn": "15551234567", "imsiType": "OSS_LOCAL",
        "subscriberState": "ACTIVE", "dataMode": "NIDD", "apnName": "example.apn",
        "allowedRegions": ["US"], "qosTier": "STANDARD",
    }


def order_payload(device=DEVICE):
    values = intent(device)
    return {"serviceOrderItem": [{"service": {
        "serviceCharacteristic": [{"name": key, "value": value} for key, value in values.items()]
    }}]}


@unittest.skipUnless(os.getenv("OSS_WORKFLOW_TEST") == "1", "requires the Compose database")
class LiveInventoryTest(unittest.TestCase):
    def setUp(self):
        self.session_context = orchestrator.connect()
        self.session = self.session_context.__enter__()
        self.conn = self.session.connection()
        self.partner = uuid4()
        self.conn.exec_driver_sql(
            "INSERT INTO oss.partner (partner_id, external_partner_id, status) VALUES (%s, %s, 'active')",
            (self.partner, f"rollback-test-{self.partner}"),
        )

    def tearDown(self):
        self.session.rollback()
        self.session_context.__exit__(None, None, None)

    def order(self, status, *, service=None, simulator_record=False, product="product"):
        order_id, operation_id = uuid4(), uuid4()
        self.conn.exec_driver_sql(
            """INSERT INTO oss.service_order
               (order_id, partner_id, partner_order_ref, idempotency_key, request_digest, status, service_id)
               VALUES (%s, %s, %s, %s, 'digest', %s, %s)""",
            (order_id, self.partner, str(order_id), str(order_id), status, service),
        )
        self.conn.exec_driver_sql(
            "INSERT INTO oss.order_request (order_id, product_ref, device_ref, ntn_payload) VALUES (%s, %s, %s, %s::jsonb)",
            (order_id, product, DEVICE, json.dumps(order_payload())),
        )
        self.conn.exec_driver_sql(
            """INSERT INTO oss.activation_operation
               (operation_id, order_id, operation_kind, target_ref, status)
               VALUES (%s, %s, 'activate', %s, 'pending')""",
            (operation_id, order_id, DEVICE),
        )
        if simulator_record:
            self.conn.exec_driver_sql(
                """INSERT INTO oss.simulator_operation (operation_id, product_ref, device_ref, status, ntn_context)
                   VALUES (%s, 'product', %s, 'completed', %s::jsonb)""",
                (operation_id, DEVICE, json.dumps(intent())),
            )
        return order_id, operation_id

    def service(self, product="product"):
        return self.conn.exec_driver_sql(
            """INSERT INTO oss.service_instance
               (partner_id, product_ref, protected_device_ref, configuration_state, connection_verification_state)
               VALUES (%s, %s, %s, 'configured', 'unknown') RETURNING service_id""",
            (self.partner, product, DEVICE),
        ).mappings().fetchone()["service_id"]

    def test_state_transitions_are_guarded_and_inventory_is_created_once(self):
        order_id, _ = self.order("accepted")
        with patch.object(orchestrator, "connect", side_effect=lambda: nullcontext(self.conn)), \
                patch.object(orchestrator, "INVENTORY_URL", None):
            row, fresh = orchestrator.claim(order_id)
            self.assertTrue(fresh)
            self.assertFalse(orchestrator.claim(order_id)[1])
            orchestrator.finish(order_id, row, True)
            self.assertIsNone(orchestrator.claim(order_id))
            orchestrator.finish(order_id, row, True)
        order = self.conn.exec_driver_sql(
            "SELECT status, service_id FROM oss.service_order WHERE order_id=%s", (order_id,)
        ).mappings().fetchone()
        self.assertEqual(order["status"], "completed")
        self.assertIsNotNone(order["service_id"])
        self.assertEqual(self.conn.exec_driver_sql(
            "SELECT count(*) AS n FROM oss.service_instance WHERE partner_id=%s", (self.partner,)
        ).mappings().fetchone()["n"], 1)

    def test_api_lists_orders_and_filtered_services(self):
        from fastapi.testclient import TestClient

        from backend.api import inventory as inventory_api, orders as orders_api
        from backend.main import app

        service_id = self.service()
        order_id, _ = self.order("completed", service=service_id, simulator_record=True)
        with patch.object(orders_api, "connect", side_effect=lambda: nullcontext(self.conn)):
            with patch.object(inventory_api, "connect", side_effect=lambda: nullcontext(self.conn)):
                client = TestClient(app)
                response = client.get("/service-orders", params={"partner_id": str(self.partner)})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["orders"][0]["order_id"], str(order_id))
                response = client.get("/services", params={
                    "partner_id": str(self.partner), "device": DEVICE, "state": "configured",
                })
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["count"], 1)
                self.assertEqual(response.json()["services"][0]["service_id"], str(service_id))

    def test_stub_and_inventory_receipt_are_idempotent(self):
        from fastapi.testclient import TestClient

        from backend.api import tmf_orders_inventory as tmf
        from backend.inventory import api as inventory_api

        order_id, operation_id = self.order("processing")
        payload = {
            "orderId": str(order_id), "partnerId": str(self.partner),
            "deviceId": DEVICE, "serviceSpec": "product",
        }
        with patch.object(simulator, "connect", side_effect=lambda: nullcontext(self.conn)), \
                patch.object(simulator.random, "random", return_value=0.5):
            client = TestClient(simulator.app)
            first = client.post("/stub/activations", json=payload, headers={"Idempotency-Key": str(order_id)})
            replay = client.post("/stub/activations", json=payload, headers={"Idempotency-Key": str(order_id)})
            self.assertEqual((first.status_code, replay.status_code), (200, 200))
            self.assertEqual(first.json()["activationRef"], str(operation_id))
            self.assertEqual(first.json(), replay.json())
            self.assertIn(first.json(), client.get("/stub/activations").json())
            with patch.dict(os.environ, {"ENABLE_DRIFT_INJECTION": "false"}):
                disabled = client.post("/stub/activations/inject-drift", json={"activationRef": str(operation_id)})
                self.assertEqual(disabled.status_code, 403)

        receipt = {"orderId": str(order_id), "partnerId": str(self.partner),
                   "deviceId": DEVICE, "activationRef": str(operation_id)}
        with patch.object(inventory_api, "connect", side_effect=lambda: nullcontext(self.conn)), \
                patch.object(tmf, "connect", side_effect=lambda: nullcontext(self.conn)):
            client = TestClient(inventory_api.app)
            path = f"/internal/inventory/activations/{order_id}"
            first = client.put(path, json=receipt)
            replay = client.put(path, json=receipt)
            self.assertEqual((first.status_code, replay.status_code), (200, 200))
            self.assertEqual(first.json(), replay.json())
            rows = client.get("/tmf-api/serviceInventory/v4/service", params={
                "deviceId": DEVICE, "partnerId": str(self.partner), "state": "ACTIVE",
            }).json()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["orderId"], str(order_id))
            self.assertEqual(rows[0]["activationRef"], str(operation_id))

    def test_ntn_intent_is_verified_and_parked_is_never_auto_activated(self):
        from fastapi.testclient import TestClient
        from sqlalchemy import update

        from backend.api import tmf_orders_inventory as tmf
        from backend.core.orm import OrderRequest, SimulatorOperation
        from backend.inventory import api as inventory_api
        from backend.orders.ntn import activation_intent

        for state, imsi_type, routes, imsi in (
            ("ACTIVE", "OSS_LOCAL", None, "356938035643809"),
            ("PARKED", "MNO_ROAMING", ["S6a", "SGd"], "356938035643810"),
        ):
            with self.subTest(state=state):
                order_id, operation_id = self.order("processing")
                values = {
                    "imsi": imsi, "msisdn": "15551234567", "imsiType": imsi_type,
                    "subscriberState": state, "dataMode": "NIDD", "apnName": "example.apn",
                    "allowedRegions": ["US", "CA"], "qosTier": "STANDARD",
                }
                if routes is not None:
                    values["roamingRoutes"] = routes
                payload = {"priority": "1", "serviceOrderItem": [{"service": {
                    "serviceCharacteristic": [{"name": key, "value": value} for key, value in values.items()]
                }}]}
                self.session.execute(update(OrderRequest).where(OrderRequest.order_id == order_id).values(
                    device_ref=imsi, ntn_payload=payload,
                ))
                intent = activation_intent(payload)
                activation = {"product_ref": "product", "device_ref": imsi, "ntn_context": intent}
                receipt = {"orderId": str(order_id), "partnerId": str(self.partner),
                           "deviceId": imsi, "activationRef": str(operation_id)}
                with patch.object(simulator, "connect", side_effect=lambda: nullcontext(self.session)), \
                        patch.object(simulator.random, "random", return_value=0.5), \
                        patch.object(inventory_api, "connect", side_effect=lambda: nullcontext(self.session)), \
                        patch.object(tmf, "connect", side_effect=lambda: nullcontext(self.session)):
                    stub = TestClient(simulator.app)
                    inventory = TestClient(inventory_api.app)
                    operation_path = f"/operations/{operation_id}"
                    first = stub.post(operation_path, json=activation)
                    self.assertEqual(first.status_code, 200, first.text)
                    self.assertEqual(first.json()["ntn_context"], intent)
                    self.assertEqual(stub.post(operation_path, json=activation).status_code, 200)
                    self.assertEqual(stub.get(operation_path).json()["ntn_context"], intent)
                    changed = {**activation, "ntn_context": {**intent, "qosTier": "PREMIUM"}}
                    self.assertEqual(stub.post(operation_path, json=changed).status_code, 409)
                    self.session.execute(update(SimulatorOperation).where(
                        SimulatorOperation.operation_id == operation_id,
                    ).values(ntn_context=changed["ntn_context"]))
                    receipt_path = f"/internal/inventory/activations/{order_id}"
                    self.assertEqual(inventory.put(receipt_path, json=receipt).status_code, 409)
                    self.session.execute(update(SimulatorOperation).where(
                        SimulatorOperation.operation_id == operation_id,
                    ).values(ntn_context=intent))
                    recorded = inventory.put(receipt_path, json=receipt)
                    self.assertEqual(recorded.status_code, 200, recorded.text)
                    self.assertEqual(recorded.json()["state"], state)
                    self.assertEqual(inventory.put(receipt_path, json=receipt).json(), recorded.json())
                    rows = inventory.get("/tmf-api/serviceInventory/v4/service", params={
                        "partnerId": str(self.partner), "deviceId": imsi, "state": state,
                    }).json()
                    self.assertEqual(len(rows), 1)
                    self.assertEqual(rows[0]["state"], state)
                    if state == "PARKED":
                        self.conn.exec_driver_sql(
                            "UPDATE oss.service_order SET status='completed' WHERE order_id=%s", (order_id,),
                        )
                        resolution = inventory.post("/internal/reconciliation/resolve", json={
                            "driftType": "STATE_MISMATCH", "deviceId": imsi,
                            "serviceId": recorded.json()["id"], "activationRef": str(operation_id),
                        })
                        self.assertEqual(resolution.status_code, 409)
                        rows = inventory.get("/tmf-api/serviceInventory/v4/service", params={
                            "partnerId": str(self.partner), "deviceId": imsi, "state": "PARKED",
                        }).json()
                        self.assertEqual(len(rows), 1)

    def test_unconfirmed_activation_fails_and_stays_terminal(self):
        order_id, _ = self.order("accepted")
        with patch.object(orchestrator, "connect", side_effect=lambda: nullcontext(self.conn)):
            row, _ = orchestrator.claim(order_id)
            orchestrator.finish(order_id, row, False)
            self.assertIsNone(orchestrator.claim(order_id))
            orchestrator.finish(order_id, row, True)
        order = self.conn.exec_driver_sql(
            "SELECT status, service_id FROM oss.service_order WHERE order_id=%s", (order_id,)
        ).mappings().fetchone()
        self.assertEqual(order["status"], "failed")
        self.assertIsNone(order["service_id"])
        self.assertEqual(self.conn.exec_driver_sql(
            "SELECT count(*) FROM oss.outbox_event WHERE order_id=%s AND event_type='order.failed.dlq'",
            (order_id,),
        ).scalar_one(), 1)

    def test_retry_budget_survives_redelivery_and_stages_dlq(self):
        order_id, operation_id = self.order("pending_retry")
        self.conn.exec_driver_sql(
            """UPDATE oss.activation_operation SET attempt_count=2, next_attempt_at=now() - interval '1 second'
               WHERE operation_id=%s""", (operation_id,),
        )
        with patch.object(orchestrator, "connect", side_effect=lambda: nullcontext(self.conn)), \
                patch.object(orchestrator, "lookup", return_value=False), \
                patch.object(orchestrator, "confirmed", return_value=False) as activate, \
                patch.object(orchestrator, "INVENTORY_URL", None):
            orchestrator.process(order_id, Mock())
            orchestrator.process(order_id, Mock())
        self.assertEqual(activate.call_count, 1)
        row = self.conn.exec_driver_sql(
            """SELECT o.status, a.attempt_count,
                      (SELECT count(*) FROM oss.outbox_event e
                       WHERE e.order_id=o.order_id AND e.event_type='order.failed.dlq') AS dlq_events
               FROM oss.service_order o JOIN oss.activation_operation a USING (order_id)
               WHERE o.order_id=%s""", (order_id,),
        ).mappings().one()
        self.assertEqual((row["status"], row["attempt_count"], row["dlq_events"]), ("failed", 3, 1))

    def test_reconciliation_classifies_and_fixes_all_drift_types(self):
        import httpx
        from fastapi.testclient import TestClient

        from backend.api import tmf_orders_inventory as tmf
        from backend.inventory import api as inventory_api
        from backend.inventory import reconciliation

        cases = [
            ("356938035643801", self.service(), False, "product"),
            ("356938035643802", None, True, "product"),
            ("356938035643803", self.service("wrong"), True, "product"),
        ]
        for device, service_id, has_stub, product in cases:
            order_id, operation_id = self.order("completed", service=service_id, simulator_record=has_stub,
                                                product=product)
            self.conn.exec_driver_sql("UPDATE oss.order_request SET device_ref=%s, ntn_payload=%s::jsonb WHERE order_id=%s",
                                      (device, json.dumps(order_payload(device)), order_id))
            if service_id:
                self.conn.exec_driver_sql(
                    "UPDATE oss.service_instance SET protected_device_ref=%s WHERE service_id=%s",
                    (device, service_id),
                )
            if has_stub:
                self.conn.exec_driver_sql(
                    "UPDATE oss.simulator_operation SET device_ref=%s, ntn_context=%s::jsonb WHERE operation_id=%s",
                    (device, json.dumps(intent(device)), operation_id))

        with patch.object(inventory_api, "connect", side_effect=lambda: nullcontext(self.conn)), \
                patch.object(tmf, "connect", side_effect=lambda: nullcontext(self.conn)), \
                patch.object(simulator, "connect", side_effect=lambda: nullcontext(self.conn)):
            inventory_client = TestClient(inventory_api.app)
            stub_client = TestClient(simulator.app)
            self.assertEqual(inventory_client.get("/tmf-api/serviceInventory/v4/service").status_code, 401)

            class Client:
                def request(inner, method, url, headers, **kwargs):
                    if url.endswith("/internal/reconciliation/inventory"):
                        response = inventory_client.get("/internal/reconciliation/inventory")
                        self.assertEqual(response.status_code, 200)
                        rows = [row for row in response.json() if row["partnerId"] == str(self.partner)]
                        return httpx.Response(200, json=rows, request=httpx.Request("GET", url))
                    if url.endswith("/stub/activations"):
                        rows = stub_client.get("/stub/activations").json()
                        return httpx.Response(200, json=[row for row in rows
                                                        if row["partnerId"] == str(self.partner)],
                                              request=httpx.Request("GET", url))
                    return inventory_client.post("/internal/reconciliation/resolve", json=kwargs["json"])

            report = reconciliation.run_once(Client(), "AUTO_FIX")
        self.assertEqual(report["counts"], {
            "MISSING_IN_STUB": 1, "MISSING_IN_INVENTORY": 1, "STATE_MISMATCH": 1,
        })
        self.assertEqual(report["remaining"]["findings"], [])
        self.assertTrue(all(fix["status"] == 200 for fix in report["fixes"]))

    def test_reconciliation_identifies_drift_without_flagging_inflight(self):
        matching, _ = self.order("completed", service=self.service(), simulator_record=True)
        missing_simulator, _ = self.order("completed", service=self.service())
        missing_inventory, _ = self.order("completed", simulator_record=True)
        mismatch, _ = self.order("completed", service=self.service("other"), simulator_record=True)
        unresolved, _ = self.order("manual_review", simulator_record=True)
        inflight, _ = self.order("processing", simulator_record=True)
        unlinked = self.service()
        orphan = uuid4()
        self.conn.exec_driver_sql(
            """INSERT INTO oss.simulator_operation (operation_id, product_ref, device_ref, status)
               VALUES (%s, 'product', 'device', 'completed')""", (orphan,)
        )
        findings = {(item["category"], item["reference"]) for item in reconcile(self.conn)["findings"]}
        for category, reference in [
            ("completed_missing_simulator", missing_simulator),
            ("completed_missing_inventory", missing_inventory),
            ("record_mismatch", mismatch),
            ("activation_without_completed_order", unresolved),
            ("orphan_simulator_operation", orphan),
            ("unlinked_inventory", unlinked),
        ]:
            self.assertIn((category, str(reference)), findings)
        self.assertFalse(any(ref in (str(matching), str(inflight)) for _, ref in findings))

    def test_relay_rejection_keeps_event_unpublished_for_retry(self):
        order_id, _ = self.order("accepted")
        event_type = f"test.{uuid4()}"
        event_id = self.conn.exec_driver_sql(
            """INSERT INTO oss.outbox_event (order_id, event_type, routing_key, payload)
               VALUES (%s, %s, 'order.submitted.v1', '{}')
               RETURNING event_id""", (order_id, event_type),
        ).scalar_one()
        producer = Mock()
        producer.send.side_effect = KafkaTimeoutError("broker timeout")
        with patch.object(relay, "connect", side_effect=lambda: nullcontext(self.conn)):
            self.assertFalse(relay.publish_one(producer, event_type=event_type))
        event = self.conn.exec_driver_sql(
            "SELECT published_at, attempt_count, last_error FROM oss.outbox_event WHERE event_id=%s",
            (event_id,),
        ).mappings().one()
        self.assertIsNone(event["published_at"])
        self.assertEqual(event["attempt_count"], 1)
        self.assertEqual(event["last_error"], "KafkaTimeoutError")

    def test_simulator_failure_timeout_and_idempotent_replay(self):
        operation_id = uuid4()
        request = simulator.OperationRequest(product_ref="product", device_ref=DEVICE, ntn_context=intent())
        with patch.object(simulator, "connect", side_effect=lambda: nullcontext(self.conn)):
            with patch.object(simulator.random, "random", return_value=0.01):
                with self.assertRaises(HTTPException) as error:
                    simulator.activate_operation(str(operation_id), request)
                self.assertEqual(error.exception.status_code, 503)
                self.assertIsNone(self.conn.exec_driver_sql(
                    "SELECT 1 FROM oss.simulator_operation WHERE operation_id=%s", (operation_id,)
                ).mappings().fetchone())
            with patch.object(simulator.random, "random", return_value=0.07), patch.object(simulator.time, "sleep") as sleep:
                simulator.activate_operation(str(operation_id), request)
                sleep.assert_called_once_with(6)
            with patch.object(simulator.random, "random", side_effect=AssertionError("replay sampled failure")):
                self.assertEqual(simulator.activate_operation(str(operation_id), request)["status"], "completed")
                with self.assertRaises(HTTPException) as conflict:
                    simulator.activate_operation(str(operation_id), simulator.OperationRequest(
                        product_ref="other", device_ref=DEVICE, ntn_context=intent()))
                self.assertEqual(conflict.exception.status_code, 409)

    def test_simulator_rejects_a_second_order_for_the_same_device(self):
        device = str(uuid4().int % 10**15).zfill(15)
        request = simulator.OperationRequest(product_ref="product", device_ref=device, ntn_context=intent(device))
        operation_id = uuid4()
        with patch.object(simulator, "connect", side_effect=lambda: nullcontext(self.conn)), \
                patch.object(simulator.random, "random", return_value=0.5):
            simulator.activate_operation(str(operation_id), request)
            self.assertEqual(simulator.activate_operation(str(operation_id), request)["status"], "completed")
            with self.assertRaises(HTTPException) as conflict:
                simulator.activate_operation(str(uuid4()), request)
            self.assertEqual(conflict.exception.status_code, 409)
        self.assertEqual(self.conn.exec_driver_sql(
            "SELECT count(*) FROM oss.simulator_operation WHERE device_ref=%s", (device,),
        ).scalar_one(), 1)

    def test_simulated_rejections_report_reason_and_action_in_order_timeline(self):
        for index, (sample, code) in enumerate((
            (0.01, "SUBSCRIBER_PROFILE_SYNC_DELAY"),
            (0.025, "PARTNER_GATEWAY_UNAVAILABLE"),
            (0.04, "CORE_PROVISIONING_OVERLOADED"),
        )):
            with self.subTest(code=code):
                device = f"35693803564380{index}"
                request = simulator.OperationRequest(product_ref="product", device_ref=device, ntn_context=intent(device))
                order_id, operation_id = self.order("accepted")
                with patch.object(simulator, "connect", side_effect=lambda: nullcontext(self.conn)):
                    with patch.object(simulator.random, "random", return_value=sample):
                        with self.assertRaises(HTTPException) as error:
                            simulator.activate_operation(str(operation_id), request)
                    detail = error.exception.detail
                    self.assertEqual(error.exception.status_code, 503)
                    self.assertEqual(detail["code"], code)
                    self.assertTrue(detail["simulated"])
                    self.assertTrue(detail["retryable"])
                    event = self.conn.exec_driver_sql(
                        """SELECT message, level FROM oss.order_event
                           WHERE order_id=%s AND code='activation.rejected'""", (order_id,)
                    ).mappings().fetchone()
                    self.assertEqual(event["level"], "WARNING")
                    self.assertIn(detail["reason"], event["message"])
                    self.assertIn(detail["suggested_action"], event["message"])
                    with patch.object(simulator.random, "random", return_value=0.5):
                        self.assertEqual(simulator.activate_operation(str(operation_id), request)["status"], "completed")

    def test_simulated_timeout_reports_ambiguous_result_and_check(self):
        order_id, operation_id = self.order("accepted")
        request = simulator.OperationRequest(product_ref="product", device_ref=DEVICE, ntn_context=intent())
        with patch.object(simulator, "connect", side_effect=lambda: nullcontext(self.conn)):
            with patch.object(simulator.random, "random", return_value=0.07), patch.object(simulator.time, "sleep"):
                simulator.activate_operation(str(operation_id), request)
            event = self.conn.exec_driver_sql(
                """SELECT tier, message FROM oss.order_event
                   WHERE order_id=%s AND code='activation.timeout'""", (order_id,)
            ).mappings().fetchone()
            self.assertEqual(event["tier"], "activation_stub")
            self.assertIn("ACTIVATION_RESPONSE_TIMEOUT", event["message"])
            self.assertIn("Query the existing operation before retrying", event["message"])
            self.assertEqual(simulator.get_operation(str(operation_id))["status"], "completed")
