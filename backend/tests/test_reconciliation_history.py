"""Reconciliation history tests against an isolated, rolled-back database."""

import os
import unittest
from contextlib import nullcontext
from unittest.mock import AsyncMock, call, patch

from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.api import reconciliation as history_api
from backend.core.auth import require_admin
from backend.core.orm import ReconciliationRun
from backend.core.session import workflow_session
from backend.inventory import reconciliation
from backend.main import app


@unittest.skipUnless(os.getenv("OSS_DRIFT_TEST") == "1", "requires an isolated PostgreSQL database")
class ReconciliationHistoryTest(unittest.TestCase):
    def setUp(self):
        app.dependency_overrides[require_admin] = lambda: None
        self.addCleanup(app.dependency_overrides.clear)
        self.context = workflow_session()
        self.session = self.context.__enter__()
        self.conn = self.session.connection()
        self.rec_connect = patch.object(reconciliation, "connect", side_effect=lambda: nullcontext(self.conn))
        self.rec_connect.start()
        self.api_connect = patch.object(history_api, "connect", side_effect=lambda: nullcontext(self.conn))
        self.api_connect.start()

    def tearDown(self):
        self.session.rollback()
        self.context.__exit__(None, None, None)
        self.api_connect.stop()
        self.rec_connect.stop()

    def test_scheduled_and_manual_runs_store_summaries(self):
        report = {"counts": {"MISSING_IN_STUB": 1, "MISSING_IN_INVENTORY": 0, "STATE_MISMATCH": 0},
                  "findings": [{"deviceId": "sensitive-device"}], "mode": "REPORT_ONLY"}
        with patch.object(reconciliation, "_run_once", return_value=report):
            scheduled = reconciliation.execute("REPORT_ONLY", "scheduled")
            manual = reconciliation.execute("REPORT_ONLY")
        rows = self.conn.execute(select(*ReconciliationRun.__table__.columns)).mappings().all()
        self.assertEqual({row["source"] for row in rows}, {"manual", "scheduled"})
        self.assertEqual({row["status"] for row in rows}, {"completed"})
        self.assertTrue(all(row["started_at"] and row["finished_at"] for row in rows))
        self.assertEqual({str(row["run_id"]) for row in rows}, {scheduled["runId"], manual["runId"]})
        response = TestClient(app).get("/reconciliation/history")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("sensitive-device", response.text)
        self.assertEqual(len(response.json()["runs"]), 2)
        first = TestClient(app).get("/reconciliation/history?limit=1").json()
        cursor = first["next_cursor"]
        second = TestClient(app).get("/reconciliation/history", params={
            "limit": 1, "before_requested_at": cursor["requested_at"], "before_run_id": cursor["run_id"],
        }).json()
        self.assertNotEqual(first["runs"][0]["run_id"], second["runs"][0]["run_id"])
        self.assertIsNone(second["next_cursor"])
        self.assertEqual(TestClient(app).get("/reconciliation/history?before_run_id=" + cursor["run_id"]).status_code, 422)

    def test_failure_is_recorded_and_propagated(self):
        with patch.object(reconciliation, "_run_once", side_effect=ValueError("private detail")):
            with self.assertRaises(ValueError):
                reconciliation.execute("REPORT_ONLY")
        row = self.conn.execute(select(*ReconciliationRun.__table__.columns)).mappings().one()
        self.assertEqual((row["status"], row["error"]), ("failed", "ValueError"))
        self.assertIsNotNone(row["finished_at"])

    def test_manual_api_always_requests_report_only(self):
        with patch.object(history_api, "upstream", new_callable=AsyncMock, return_value={"counts": {}}) as upstream:
            response = TestClient(app).post("/reconciliation/run")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(upstream.await_args_list, [
            call("GET", "/reconciliation/config"), call("POST", "/reconciliation/run?mode=REPORT_ONLY"),
        ])
