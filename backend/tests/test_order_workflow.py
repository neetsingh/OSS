"""Opt-in integration test against the running Compose workflow."""

import os
import secrets
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from unittest.mock import MagicMock
from uuid import uuid4

import httpx
from openpyxl import load_workbook

from backend.core.db import connect
from backend.core.session import api_session
from backend.orders.service import submit


def trace_service(span):
    attributes = span.get("resource", {}).get("attributes", [])
    for attribute in attributes:
        if attribute.get("key") == "service.name":
            value = attribute.get("value", {})
            return value.get("string_value") or value.get("stringValue")
    return None


def stored_trace(trace_id):
    response = httpx.get(
        f"http://localhost:8000/tracing/traces/{trace_id}",
        timeout=5,
    )
    if response.status_code == 404:
        return []
    response.raise_for_status()
    return response.json()["spans"]


@unittest.skipUnless(os.getenv("OSS_WORKFLOW_TEST") == "1", "requires the running Compose workflow")
class OrderWorkflowTest(unittest.TestCase):
    def setUp(self):
        self.partner_id = uuid4()
        self.partner_ids = [self.partner_id]
        with connect() as conn:
            conn.execute(
                "INSERT INTO oss.partner (partner_id, external_partner_id, status) VALUES (%s, %s, 'active')",
                (self.partner_id, f"workflow-test-{self.partner_id}"),
            )

    def tearDown(self):
        with connect() as conn:
            pending = conn.execute(
                """SELECT count(*) AS n FROM oss.service_order
                   WHERE partner_id = ANY(%s) AND status NOT IN ('completed', 'manual_review', 'failed')""",
                (self.partner_ids,),
            ).fetchone()["n"]
            if pending:
                self.fail(f"Test partner {self.partner_id} retained: order is still being processed")
            conn.execute(
                """DELETE FROM oss.simulator_operation WHERE operation_id IN
                   (SELECT a.operation_id FROM oss.activation_operation a
                    JOIN oss.service_order o USING (order_id) WHERE o.partner_id = ANY(%s))""",
                (self.partner_ids,),
            )
            for table in ("outbox_event", "activation_operation", "order_request", "order_idempotency"):
                conn.execute(
                    f"""DELETE FROM oss.{table} WHERE order_id IN
                        (SELECT order_id FROM oss.service_order WHERE partner_id = ANY(%s))""",
                    (self.partner_ids,),
                )
            conn.execute("DELETE FROM oss.service_order WHERE partner_id = ANY(%s)", (self.partner_ids,))
            conn.execute("DELETE FROM oss.service_instance WHERE partner_id = ANY(%s)", (self.partner_ids,))
            conn.execute("DELETE FROM oss.partner WHERE partner_id = ANY(%s)", (self.partner_ids,))

    def test_concurrent_submission_activation_inventory_and_trace(self):
        trace_id = uuid4().hex
        headers = {"idempotency-key": "workflow-test", "traceparent": f"00-{trace_id}-1234567890abcdef-01"}
        device = "35" + "".join(str(secrets.randbelow(10)) for _ in range(13))
        payload = {
            "externalId": "workflow-test", "partnerId": str(self.partner_id), "category": "NTN_ACTIVATION",
            "serviceOrderItem": [{"id": "1", "action": "add", "service": {
                "serviceSpecification": {"id": "test-product"},
                "serviceCharacteristic": [
                    {"name": "imsi", "value": device}, {"name": "msisdn", "value": "15551234567"},
                    {"name": "imsiType", "value": "OSS_LOCAL"}, {"name": "subscriberState", "value": "ACTIVE"},
                    {"name": "dataMode", "value": "NIDD"}, {"name": "apnName", "value": "example.apn"},
                    {"name": "allowedRegions", "value": ["US"]}, {"name": "qosTier", "value": "STANDARD"},
                ],
            }}],
        }
        path = "http://localhost:8000/tmf-api/serviceOrdering/v4/serviceOrder"

        def submit(_):
            return httpx.post(path, json=payload, headers=headers, timeout=10)

        with ThreadPoolExecutor(max_workers=6) as pool:
            responses = list(pool.map(submit, range(6)))
        self.assertEqual([r.status_code for r in responses], [202] * 6)
        order_ids = {r.json()["orderId"] for r in responses}
        self.assertEqual(len(order_ids), 1)
        order_id = order_ids.pop()

        import copy
        changed_payload = copy.deepcopy(payload)
        changed_payload["serviceOrderItem"][0]["service"]["serviceCharacteristic"][-1]["value"] = "PREMIUM"
        conflict = httpx.post(path, json=changed_payload, headers=headers, timeout=10)
        self.assertEqual(conflict.status_code, 409)

        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            order = httpx.get(f"http://localhost:8000/service-orders/{order_id}", timeout=5).json()
            if order["status"] in ("completed", "manual_review", "failed"):
                break
            time.sleep(0.5)
        if order["status"] in ("manual_review", "failed"):
            events = httpx.get(f"http://localhost:8000/service-orders/{order_id}/events", timeout=5).json()
            self.assertEqual(sum(event["code"] == "activation.rejected" for event in events), 3)
            self.assertTrue(any(event["code"] == "order.manual_review" for event in events))
            self.assertIsNone(order["service_id"])
            return
        self.assertEqual(order["status"], "completed")

        with connect() as conn:
            state = conn.execute(
                """SELECT o.service_id, a.operation_id, a.status, s.status AS simulator_status,
                          i.connection_verification_state,
                          (SELECT count(*) FROM oss.outbox_event e WHERE e.order_id=o.order_id) AS events
                   FROM oss.service_order o JOIN oss.activation_operation a USING (order_id)
                   JOIN oss.simulator_operation s USING (operation_id)
                   JOIN oss.service_instance i USING (service_id)
                   WHERE o.order_id=%s""",
                (order_id,),
            ).fetchone()
        self.assertEqual(state["events"], 1)
        self.assertEqual(state["status"], "completed")
        self.assertEqual(state["simulator_status"], "completed")
        self.assertEqual(state["connection_verification_state"], "unknown")
        filters = {"partner_id": str(self.partner_id), "device": device, "state": "configured"}
        inventory = httpx.get("http://localhost:8000/services", params=filters, timeout=5)
        self.assertEqual(inventory.status_code, 200, inventory.text)
        self.assertEqual(inventory.json()["count"], 1)
        self.assertEqual(inventory.json()["services"][0]["service_id"], str(state["service_id"]))
        for key, value in (("device", "other-device"), ("state", "failed"), ("partner_id", str(uuid4()))):
            filtered = httpx.get("http://localhost:8000/services", params={**filters, key: value}, timeout=5)
            self.assertEqual(filtered.json()["count"], 0)

        expected = {
            "order.accepted": "API", "outbox.staged": "DATABASE",
            "broker.confirmed": "KAFKA", "order.claimed": "ORCHESTRATOR",
            "activation.completed": "activation_stub", "inventory.created": "INVENTORY",
            "order.completed": "ORCHESTRATOR",
        }
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            response = httpx.get(f"http://localhost:8000/service-orders/{order_id}/events", timeout=5)
            self.assertEqual(response.status_code, 200)
            event_rows = response.json()
            if expected.keys() <= {event["code"] for event in event_rows}:
                break
            time.sleep(0.25)
        else:
            self.fail(f"Missing order events: {expected.keys() - {event['code'] for event in event_rows}}")
        for event in event_rows:
            if event["code"] in expected:
                self.assertEqual(event["tier"], expected[event["code"]])
                self.assertEqual(event["trace_id"], trace_id)
                self.assertTrue(event["source_service"], event)
                self.assertTrue(event["source_instance"], event)
                if event["code"] == "broker.confirmed":
                    self.assertEqual(event["source_service"], "oss-order-relay")
                    self.assertTrue(event["broker_node"], event)
        self.assertEqual(
            httpx.get(f"http://localhost:8000/service-orders/{uuid4()}/events").status_code, 404
        )

        operation_url = f"http://activation_stub:8001/operations/{state['operation_id']}"
        with connect() as conn:
            context = conn.execute("SELECT ntn_context FROM oss.simulator_operation WHERE operation_id=%s",
                                   (state["operation_id"],)).fetchone()["ntn_context"]
        same = httpx.post(operation_url, json={"product_ref": "test-product", "device_ref": device, "ntn_context": context})
        changed = httpx.post(operation_url, json={"product_ref": "different", "device_ref": device, "ntn_context": context})
        self.assertEqual((same.status_code, changed.status_code), (200, 409))

        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            spans = stored_trace(trace_id)
            if spans:
                services = {trace_service(span) for span in spans}
                if {"oss-api", "oss-order-relay", "oss-order-orchestrator",
                    "activation_stub"} <= services:
                    break
            time.sleep(1)
        else:
            self.fail("Trace did not reach the collector from all workflow services")

        publish = next(s for s in spans if s["name"] == "order.outbox.publish")
        consume = next(s for s in spans if s["name"] == "order.orchestrate")
        self.assertEqual(consume["parent_span_id"], publish["span_id"])
        api_ids = {
            s["span_id"] for s in spans if trace_service(s) == "oss-api"
        }
        self.assertIn(publish["parent_span_id"], api_ids)

    def test_tmf_order_inventory_reconciliation_and_trace(self):
        trace_id = uuid4().hex
        device = "35" + "".join(str(secrets.randbelow(10)) for _ in range(13))
        path = "http://localhost:8000/tmf-api/serviceOrdering/v4/serviceOrder"
        payload = {
            "externalId": "tmf-test", "partnerId": str(self.partner_id), "category": "NTN_ACTIVATION",
            "serviceOrderItem": [{"id": "1", "action": "add", "service": {
                "serviceSpecification": {"id": "test-spec"},
                "serviceCharacteristic": [
                    {"name": "imsi", "value": device}, {"name": "msisdn", "value": "15551234567"},
                    {"name": "imsiType", "value": "OSS_LOCAL"}, {"name": "subscriberState", "value": "ACTIVE"},
                    {"name": "dataMode", "value": "NIDD"}, {"name": "apnName", "value": "example.apn"},
                    {"name": "allowedRegions", "value": ["US"]}, {"name": "qosTier", "value": "STANDARD"},
                ],
            }}],
        }
        headers = {"Idempotency-Key": "tmf-test", "X-Correlation-ID": trace_id,
                   "traceparent": f"00-{trace_id}-1234567890abcdef-01"}
        first = httpx.post(path, json=payload, headers=headers, timeout=10)
        replay = httpx.post(path, json=payload, headers=headers, timeout=10)
        self.assertEqual((first.status_code, replay.status_code), (202, 202), first.text)
        self.assertEqual(first.json()["orderId"], replay.json()["orderId"])
        self.assertEqual(first.json()["correlationId"], trace_id)
        order_id = first.json()["orderId"]
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            order = httpx.get(f"{path}/{order_id}", timeout=5).json()
            if order["state"] in ("completed", "failed", "held"):
                break
            time.sleep(0.25)
        self.assertEqual(order["state"], "completed", order)
        with connect() as conn:
            events = conn.execute(
                """SELECT count(*) AS n, min(trace_context->>'correlationId') AS correlation
                   FROM oss.outbox_event WHERE order_id=%s""", (order_id,),
            ).fetchone()
        self.assertEqual((events["n"], events["correlation"]), (1, trace_id))
        inventory = httpx.get(
            "http://inventory-api:8003/tmf-api/serviceInventory/v4/service",
            params={"deviceId": device, "partnerId": str(self.partner_id), "state": "ACTIVE"}, timeout=5,
        ).json()
        self.assertEqual(len(inventory), 1)
        service = inventory[0]
        self.assertEqual((service["orderId"], service["externalId"]), (order_id, "tmf-test"))
        activations = httpx.get("http://activation_stub:8001/stub/activations", timeout=5).json()
        self.assertTrue(any(a["activationRef"] == service["activationRef"] and a["orderId"] == order_id
                            and a["deviceId"] == device and a["partnerId"] == str(self.partner_id)
                            for a in activations))
        report = httpx.post("http://inventory-reconciliation:8004/reconciliation/run", timeout=10).json()
        self.assertFalse(any(f["deviceId"] == device for f in report["findings"]))
        export = httpx.get(
            f"http://localhost:8000/reconciliation/history/{report['runId']}/export",
            timeout=15,
        )
        self.assertEqual(export.status_code, 200, export.text[:200])
        workbook = load_workbook(BytesIO(export.content), read_only=True)
        rows = list(workbook["Devices"].values)
        self.assertTrue(any(row[0] == device and row[1] == "NO FINDING" for row in rows))
        events = list(workbook["Activation evidence"].values)
        self.assertTrue(any(row[0] == device and row[3] == "activation.completed" for row in events))

        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            spans = stored_trace(trace_id)
            if spans:
                names = {trace_service(span) for span in spans}
                if {"oss-api", "oss-order-relay", "oss-order-orchestrator",
                    "activation_stub", "oss-inventory"} <= names:
                    break
            time.sleep(1)
        else:
            self.fail("Trace did not reach all five workflow services")
        inventory_parent = next(span for span in spans if span["name"] == "inventory.record")
        inventory_spans = [span for span in spans if trace_service(span) == "oss-inventory"]
        self.assertTrue(any(span["parent_span_id"] == inventory_parent["span_id"] for span in inventory_spans))

    def test_global_trace_collection_switch(self):
        config_url = "http://localhost:8000/tracing/config"
        disabled_id, enabled_id = uuid4().hex, uuid4().hex
        try:
            disabled = httpx.put(config_url, json={"enabled": False}, timeout=5)
            self.assertEqual(disabled.status_code, 200)
            httpx.get("http://localhost:8000/partners", headers={
                "traceparent": f"00-{disabled_id}-1234567890abcdef-01",
            }, timeout=5).raise_for_status()
            time.sleep(7)
            self.assertEqual(stored_trace(disabled_id), [])
            enabled = httpx.put(config_url, json={"enabled": True}, timeout=5)
            self.assertEqual(enabled.status_code, 200)
            httpx.get("http://localhost:8000/partners", headers={
                "traceparent": f"00-{enabled_id}-1234567890abcdef-01",
            }, timeout=5).raise_for_status()
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline and not stored_trace(enabled_id):
                time.sleep(1)
            self.assertTrue(stored_trace(enabled_id))
        finally:
            httpx.put(config_url, json={"enabled": True}, timeout=5).raise_for_status()

    def test_outbox_failure_rolls_back_order(self):
        with api_session() as session:
            failing_conn = MagicMock(wraps=session)

            def execute(query, *args, **kwargs):
                if getattr(getattr(query, "table", None), "name", None) == "outbox_event":
                    raise RuntimeError("simulated outbox failure")
                return session.execute(query, *args, **kwargs)

            failing_conn.execute.side_effect = execute
            with self.assertRaisesRegex(RuntimeError, "simulated outbox failure"):
                submit(failing_conn, self.partner_id, "rollback", "rollback", "product", "device")
        with connect() as conn:
            count = conn.execute(
                "SELECT count(*) AS n FROM oss.service_order WHERE partner_id=%s", (self.partner_id,)
            ).fetchone()["n"]
            self.assertEqual(count, 0)

    def test_inventory_pages_include_orders_without_service_or_request(self):
        order_ids = [uuid4() for _ in range(3)]
        service_id = uuid4()
        with connect() as conn:
            conn.execute(
                """INSERT INTO oss.service_instance
                   (service_id, partner_id, product_ref, protected_device_ref,
                    configuration_state, connection_verification_state)
                   VALUES (%s, %s, 'legacy-product', 'legacy-device', 'configured', 'unknown')""",
                (service_id, self.partner_id),
            )
            for index, order_id in enumerate(order_ids):
                conn.execute(
                    """INSERT INTO oss.service_order
                       (order_id, partner_id, partner_order_ref, idempotency_key, request_digest, status, created_at)
                       VALUES (%s, %s, %s, %s, 'test', 'manual_review', '2026-01-01T00:00:00Z')""",
                    (order_id, self.partner_id, f"inventory-{index}", f"inventory-{index}"),
                )
            conn.execute(
                "UPDATE oss.service_order SET service_id=%s WHERE order_id=%s",
                (service_id, order_ids[0]),
            )
        params = {"partner_id": str(self.partner_id), "limit": 1}
        found = []
        for _ in range(3):
            response = httpx.get("http://localhost:8000/service-orders", params=params, timeout=5)
            self.assertEqual(response.status_code, 200, response.text)
            result = response.json()
            self.assertEqual(len(result["orders"]), 1)
            item = result["orders"][0]
            found.append(item["order_id"])
            if item["order_id"] == str(order_ids[0]):
                self.assertEqual(item["service_id"], str(service_id))
                self.assertEqual((item["product_ref"], item["device_ref"]), ("legacy-product", "legacy-device"))
            else:
                self.assertIsNone(item["service_id"])
                self.assertIsNone(item["product_ref"])
            cursor = result["next_cursor"]
            if cursor:
                params.update(before_created_at=cursor["created_at"], before_order_id=cursor["order_id"])
        self.assertIsNone(cursor)
        self.assertEqual(found, sorted((str(order_id) for order_id in order_ids), reverse=True))
        invalid = httpx.get(
            "http://localhost:8000/service-orders", params={"before_order_id": str(order_ids[0])}, timeout=5,
        )
        self.assertEqual(invalid.status_code, 422)


if __name__ == "__main__":
    unittest.main()
