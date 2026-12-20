"""Integration checks against a disposable PostgreSQL database."""

import os
import unittest
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from io import BytesIO
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi.testclient import TestClient
import httpx
from openpyxl import load_workbook
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from sqlalchemy import insert, select, update

from backend.api import reconciliation as history_api, tracing as tracing_api
from backend.core import trace_collector
from backend.core.auth import require_admin
from backend.core.orm import OrderEvent, ReconciliationAction, ReconciliationEvidence, ReconciliationRun, ReconciliationSnapshot, ServiceOrder, TraceSpan
from backend.core.session import workflow_session
from backend.inventory import reconciliation
from backend.inventory.drift import classify, evidence
from backend.main import app


@unittest.skipUnless(os.getenv("OSS_DRIFT_TEST") == "1", "requires an isolated PostgreSQL database")
class TraceEvidenceTest(unittest.TestCase):
    def setUp(self):
        app.dependency_overrides[require_admin] = lambda: None
        self.addCleanup(app.dependency_overrides.clear)
        self.context = workflow_session()
        self.session = self.context.__enter__()
        self.conn = self.session.connection()
        self.patches = [
            patch.object(module, "connect", side_effect=lambda: nullcontext(self.conn))
            for module in (history_api, tracing_api, trace_collector, reconciliation)
        ]
        for item in self.patches:
            item.start()
        self.environment = patch.dict(os.environ, {"OSS_OPERATOR_TOKEN": "unused-demo-token"})
        self.environment.start()
        self.client = TestClient(app)

    def tearDown(self):
        self.session.rollback()
        self.context.__exit__(None, None, None)
        self.environment.stop()
        for item in self.patches:
            item.stop()

    def test_collector_stores_real_spans_and_global_switch_discards(self):
        request = ExportTraceServiceRequest()
        resource = request.resource_spans.add()
        resource.resource.attributes.add(key="service.name").value.string_value = "test-service"
        span = resource.scope_spans.add().spans.add()
        span.trace_id = bytes.fromhex("1" * 32)
        span.span_id = bytes.fromhex("2" * 16)
        span.name = "activation"
        self.assertEqual(trace_collector.collect(request.SerializeToString()), 1)
        self.assertEqual(trace_collector.collect(request.SerializeToString()), 1)
        self.assertEqual(len(self.conn.execute(select(TraceSpan)).all()), 1)
        self.assertEqual(self.client.get("/tracing/config").status_code, 200)
        response = self.client.get("/tracing/traces/" + "1" * 32)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["spans"][0]["name"], "activation")
        response = self.client.put("/tracing/config", json={"enabled": False})
        self.assertEqual(response.status_code, 200)
        span.span_id = bytes.fromhex("3" * 16)
        self.assertEqual(trace_collector.collect(request.SerializeToString()), 0)
        self.assertEqual(len(self.conn.execute(select(TraceSpan)).all()), 1)

    def test_order_trace_correlation_and_expiry(self):
        partner, order = uuid4(), uuid4()
        self.conn.exec_driver_sql(
            "INSERT INTO oss.partner (partner_id, external_partner_id, status) VALUES (%s, %s, 'active')",
            (partner, str(partner)),
        )
        self.conn.execute(insert(ServiceOrder).values(
            order_id=order, partner_id=partner, partner_order_ref=str(order),
            idempotency_key=str(order), request_digest="digest", status="accepted",
        ))
        self.conn.execute(insert(OrderEvent).values(
            order_id=order, tier="API", level="INFO", code="order.accepted", message="Accepted", trace_id="a" * 32,
        ))
        self.conn.execute(insert(TraceSpan).values(
            trace_id="a" * 32, span_id="b" * 16, span={"name": "accept"},
        ))
        response = self.client.get(f"/tracing/orders/{order}")
        self.assertEqual(response.json()["traces"][0]["spans"][0]["name"], "accept")
        self.conn.execute(update(TraceSpan).values(captured_at=datetime.now(timezone.utc) - timedelta(days=8)))
        self.assertEqual(self.client.get("/tracing/traces/" + "a" * 32).status_code, 404)

    def test_export_contains_matched_devices_findings_and_formula_safe_strings(self):
        inventory = [
            {"id": "svc-1", "deviceId": "=device", "state": "ACTIVE", "partnerId": "p", "imsi": "999990123456789",
             "orderId": None, "externalId": "o", "activationRef": "a", "serviceSpec": "s"},
            {"id": "svc-2", "deviceId": "missing", "state": "ACTIVE", "partnerId": "p",
             "orderId": None, "externalId": "o2", "activationRef": "b", "serviceSpec": "s"},
        ]
        activation = [dict(inventory[0])]
        findings = classify(inventory, activation)["findings"]
        devices = evidence(inventory, activation, findings)
        run = self.conn.execute(insert(ReconciliationRun).values(
            source="manual", mode="REPORT_ONLY", status="completed",
        ).returning(ReconciliationRun.run_id)).scalar_one()
        self.conn.execute(insert(ReconciliationSnapshot).values(snapshot_hash="test-hash", devices=devices))
        self.conn.execute(insert(ReconciliationEvidence).values(run_id=run, snapshot_hash="test-hash"))
        response = self.client.get(f"/reconciliation/history/{run}/export")
        self.assertEqual(response.status_code, 200)
        workbook = load_workbook(BytesIO(response.content), read_only=True, data_only=False)
        rows = list(workbook["Devices"].iter_rows())
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[1][0].value, "=device")
        self.assertEqual(rows[1][0].data_type, "s")
        self.assertEqual(rows[1][1].value, "NO FINDING")
        self.assertEqual(rows[2][1].value, "MISSING_IN_STUB")
        self.assertIn("report-only", rows[2][5].value)
        comparison_rows = list(workbook["Comparisons"].values)
        self.assertIn(("=device", "serviceSpec", "s", "s"), comparison_rows)
        self.assertIn(("=device", "imsi", "999990123456789", "999990123456789"), comparison_rows)
        self.conn.execute(update(ReconciliationEvidence).where(ReconciliationEvidence.run_id == run).values(
            captured_at=datetime.now(timezone.utc) - timedelta(days=8),
        ))
        self.assertEqual(self.client.get(f"/reconciliation/history/{run}/export").status_code, 410)

    def test_scans_capture_and_share_unchanged_evidence(self):
        source = [{"id": "svc", "deviceId": "d", "state": "ACTIVE", "partnerId": "p",
                   "orderId": None, "externalId": "o", "activationRef": "a", "serviceSpec": "s"}]
        report = classify(source, source)
        report["devices"] = evidence(source, source, report["findings"])
        with patch.object(reconciliation, "scan", return_value=report):
            first = reconciliation.execute("REPORT_ONLY")
            second = reconciliation.execute("REPORT_ONLY")
        self.assertNotIn("devices", first)
        self.assertNotEqual(first["runId"], second["runId"])
        snapshots = self.conn.execute(select(ReconciliationSnapshot.snapshot_hash)).scalars().all()
        self.assertEqual(len(snapshots), 1)
        response = self.client.get(f"/reconciliation/history/{first['runId']}/export")
        self.assertEqual(response.status_code, 200)

    def test_reconciliation_evidence_includes_current_and_legacy_activation_tiers(self):
        partner, order = uuid4(), uuid4()
        self.conn.exec_driver_sql(
            "INSERT INTO oss.partner (partner_id, external_partner_id, status) VALUES (%s, %s, 'active')",
            (partner, str(partner)),
        )
        self.conn.execute(insert(ServiceOrder).values(
            order_id=order, partner_id=partner, partner_order_ref=str(order),
            idempotency_key=str(order), request_digest="digest", status="accepted",
        ))
        for tier in ("ACTIVATION", "activation_stub"):
            self.conn.execute(insert(OrderEvent).values(
                order_id=order, tier=tier, level="INFO", code=f"test.{tier}", message=tier,
            ))
        record = {"orderId": str(order)}
        report = {"counts": {}, "devices": [{"deviceId": "test", "inventory": [record], "activation": []}]}

        def fake_run(client, mode, on_progress):
            on_progress(report)
            return report

        with patch.object(reconciliation, "_run_once", side_effect=fake_run):
            result = reconciliation.execute("REPORT_ONLY")
        devices = self.conn.execute(select(ReconciliationSnapshot.devices).join(
            ReconciliationEvidence, ReconciliationEvidence.snapshot_hash == ReconciliationSnapshot.snapshot_hash,
        ).where(ReconciliationEvidence.run_id == result["runId"])).scalar_one()
        self.assertEqual({event["code"] for event in devices[0]["activationEvents"]},
                         {"test.ACTIVATION", "test.activation_stub"})

    def test_auto_fix_actions_and_unknown_outcomes_are_retained(self):
        source = [{"id": "svc", "deviceId": "d", "state": "ACTIVE", "partnerId": "p",
                   "orderId": None, "externalId": "o", "activationRef": "a", "serviceSpec": "s"}]
        initial = classify(source, [])
        initial["devices"] = evidence(source, [], initial["findings"])
        remaining = {"counts": {"MISSING_IN_STUB": 0, "MISSING_IN_INVENTORY": 0, "STATE_MISMATCH": 0},
                     "findings": [], "devices": []}
        with patch.object(reconciliation, "scan", side_effect=[initial, remaining]), \
                patch.object(reconciliation, "request", return_value=Mock(status_code=200, json=lambda: {"action": "MARK_DRIFTED"})):
            result = reconciliation.execute("AUTO_FIX")
        action = self.conn.execute(select(ReconciliationAction.action).where(
            ReconciliationAction.run_id == result["runId"],
        )).scalar_one()
        self.assertEqual(action["result"]["action"], "MARK_DRIFTED")
        self.assertEqual(self.conn.execute(select(ReconciliationEvidence.remaining).where(
            ReconciliationEvidence.run_id == result["runId"],
        )).scalar_one(), [])

        initial = classify(source, [])
        initial["devices"] = evidence(source, [], initial["findings"])
        with patch.object(reconciliation, "scan", return_value=initial), \
                patch.object(reconciliation, "request", side_effect=httpx.TimeoutException("timeout")):
            with self.assertRaises(httpx.TimeoutException):
                reconciliation.execute("AUTO_FIX")
        failed = self.conn.execute(select(ReconciliationRun.run_id).where(
            ReconciliationRun.status == "failed",
        )).scalar_one()
        action = self.conn.execute(select(ReconciliationAction.action).where(
            ReconciliationAction.run_id == failed,
        )).scalar_one()
        self.assertIn("outcome unknown", action["error"])
        self.assertEqual(self.client.get(f"/reconciliation/history/{failed}/export").status_code, 200)

    def test_failed_run_without_evidence_exports_summary(self):
        run = self.conn.execute(insert(ReconciliationRun).values(
            source="scheduled", mode="REPORT_ONLY", status="failed",
        ).returning(ReconciliationRun.run_id)).scalar_one()
        response = self.client.get(f"/reconciliation/history/{run}/export")
        self.assertEqual(response.status_code, 200)
        workbook = load_workbook(BytesIO(response.content), read_only=True)
        self.assertIn(("Device evidence", "Unavailable: this run failed before device evidence was recorded."),
                      list(workbook["Run"].values))

    def test_export_separates_fixes_and_manual_intervention(self):
        def device(identifier, finding=None, state="ACTIVE"):
            return {"deviceId": identifier, "finding": finding,
                    "inventory": [{"state": state}], "activation": []}

        def finding(identifier, kind="STATE_MISMATCH", **extra):
            return {"deviceId": identifier, "driftType": kind, **extra}

        devices = [
            device("fixed", finding("fixed")),
            device("marked", finding("marked", "MISSING_IN_STUB")),
            device("conflict", finding("conflict")),
            device("ambiguous", finding("ambiguous", reason="AMBIGUOUS_DEVICE")),
            device("old-drift", state="DRIFTED"),
            device("unattempted", finding("unattempted")),
        ]
        run = self.conn.execute(insert(ReconciliationRun).values(
            source="scheduled", mode="AUTO_FIX", status="completed",
        ).returning(ReconciliationRun.run_id)).scalar_one()
        self.conn.execute(insert(ReconciliationSnapshot).values(snapshot_hash="outcomes-hash", devices=devices))
        self.conn.execute(insert(ReconciliationEvidence).values(
            run_id=run, snapshot_hash="outcomes-hash",
            remaining=[finding("conflict"), finding("ambiguous", reason="AMBIGUOUS_DEVICE"),
                       finding("new")],
        ))
        for identifier, action in (
            ("fixed", {"status": 200, "result": {"action": "RESTORE_ACTIVE"}}),
            ("marked", {"status": 200, "result": {"action": "MARK_DRIFTED"}}),
            ("conflict", {"status": 409, "result": {"detail": "Inventory changed"}}),
            ("ambiguous", {"error": "Ambiguous device; manual review required"}),
        ):
            self.conn.execute(insert(ReconciliationAction).values(run_id=run, device_id=identifier, action=action))
        response = self.client.get(f"/reconciliation/history/{run}/export")
        self.assertEqual(response.status_code, 200)
        workbook = load_workbook(BytesIO(response.content), read_only=True)
        fixes = list(workbook["Fixes performed"].values)
        manual = list(workbook["Manual intervention"].values)
        self.assertEqual({row[0] for row in fixes[1:]}, {"fixed", "marked"})
        self.assertEqual({row[0] for row in manual[1:]}, {"marked", "conflict", "ambiguous", "old-drift", "unattempted", "new"})
        instructions = {row[0]: row[3] for row in manual[1:]}
        self.assertIn("not reprovisioned", instructions["marked"])
        self.assertIn("multiple", instructions["ambiguous"])
        self.assertIn("response", instructions["conflict"])
        self.assertIn("DRIFTED", instructions["old-drift"])
        self.assertIn("No resolution", instructions["unattempted"])

    def test_report_flags_unverified_fix_and_report_only_findings(self):
        finding = {"deviceId": "d", "driftType": "MISSING_IN_INVENTORY"}
        devices = [{"deviceId": "d", "finding": finding, "inventory": [], "activation": []}]
        action = {"d": {"status": 200, "result": {"action": "RESTORE_ACTIVE"}}}
        fixes, manual = history_api._outcomes(devices, action, None, "AUTO_FIX")
        self.assertEqual(fixes[0][3], "Not rescanned")
        self.assertIn("did not complete", manual[0][3])
        fixes, manual = history_api._outcomes(devices, {}, None, "REPORT_ONLY")
        self.assertFalse(fixes)
        self.assertIn("report-only", manual[0][3])

    @unittest.skipUnless(os.getenv("OSS_SCALE_TEST") == "1", "requires explicit isolated scale test")
    def test_exports_fifty_thousand_evaluated_devices(self):
        record = {"id": "svc", "state": "ACTIVE", "partnerId": "p", "orderId": None,
                  "externalId": "o", "activationRef": "a", "serviceSpec": "s"}
        devices = [{"deviceId": f"device-{index}", "inventory": [record], "activation": [record], "finding": None}
                   for index in range(50000)]
        run = self.conn.execute(insert(ReconciliationRun).values(
            source="manual", mode="REPORT_ONLY", status="completed",
        ).returning(ReconciliationRun.run_id)).scalar_one()
        self.conn.execute(insert(ReconciliationSnapshot).values(snapshot_hash="scale", devices=devices))
        self.conn.execute(insert(ReconciliationEvidence).values(run_id=run, snapshot_hash="scale"))
        response = self.client.get(f"/reconciliation/history/{run}/export")
        self.assertEqual(response.status_code, 200)
        workbook = load_workbook(BytesIO(response.content), read_only=True)
        self.assertEqual(sum(1 for _ in workbook["Devices"].values), 50001)
        self.assertEqual(sum(1 for _ in workbook["Comparisons"].values), 350001)
