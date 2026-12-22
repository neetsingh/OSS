import unittest
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.assurance.telemetry import router
from backend.core.auth import require_admin


class DemoTelemetryTest(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[require_admin] = lambda: None
        self.client = TestClient(app)
        self.event = {
            "scenario": "b", "step": 3, "phase": "DETECT", "title": "Slow burn",
            "success": 96.5, "latency": 490, "affected": 350, "severity": "critical",
            "action_taken": "Compared the baseline.", "next_action": "Investigate the beam.",
            "evidence": ["350 failures", "Static threshold silent"],
        }

    def test_event_exports_labeled_metrics_and_evidence(self):
        with patch("backend.assurance.telemetry.tracer") as tracer:
            span = MagicMock()
            span.get_span_context.return_value.trace_id = 123
            tracer.start_as_current_span.return_value.__enter__.return_value = span
            response = self.client.post("/assurance-demo/events", json=self.event)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["trace_id"], f"{123:032x}")
        attributes = span.set_attributes.call_args.args[0]
        self.assertEqual(attributes["simulation.action_taken"], "Compared the baseline.")
        self.assertEqual(span.add_event.call_count, 2)
        metrics = self.client.get("/metrics").text
        self.assertIn('oss_assurance_demo_success_ratio{scenario="b",simulated="true"} 0.965', metrics)
        self.assertIn('oss_assurance_demo_burn_ratio{scenario="b",simulated="true"} 3.5', metrics)
        self.assertIn('oss_assurance_demo_alarm_level{scenario="b",simulated="true"} 2.0', metrics)
        self.assertIn('oss_assurance_demo_slo_compliance{scenario="b",simulated="true"} 0.0', metrics)
        self.assertIn('oss_assurance_demo_sla_credit_risk_pct{scenario="b",simulated="true"} 50.0', metrics)
        self.assertIn('oss_assurance_demo_slow_burn_alert{scenario="b",simulated="true"} 1.0', metrics)
        self.assertIn('oss_assurance_demo_accessibility_ratio{scenario="b",simulated="true"} 0.965', metrics)
        self.assertIn('oss_assurance_demo_accessibility_burn_ratio{scenario="b",simulated="true"} 3.5', metrics)
        self.assertIn('oss_assurance_demo_mobility_ratio{scenario="b",simulated="true"} 0.985', metrics)
        self.assertIn('oss_assurance_demo_retainability_ratio{scenario="b",simulated="true"} 0.965', metrics)
        self.assertIn('oss_assurance_demo_hss_udm_auth_success_ratio{scenario="b",simulated="true"} 0.999', metrics)
        self.assertIn('oss_assurance_demo_udm_hss_sync_pending_records{scenario="b",simulated="true"} 0.0', metrics)
        self.assertIn('oss_assurance_demo_udm_api_latency_ms{scenario="b",simulated="true"} 74.0', metrics)

    def test_accepts_incident_a_8_steps(self):
        self.event["scenario"] = "a"
        self.event["step"] = 8
        with patch("backend.assurance.telemetry.tracer") as tracer:
            span = MagicMock()
            span.get_span_context.return_value.trace_id = 456
            tracer.start_as_current_span.return_value.__enter__.return_value = span
            response = self.client.post("/assurance-demo/events", json=self.event)
        self.assertEqual(response.status_code, 200)

    def test_rejects_invalid_scenario_and_out_of_range_step(self):
        self.event["scenario"] = "loop"
        self.event["step"] = 5
        self.assertEqual(self.client.post("/assurance-demo/events", json=self.event).status_code, 422)
        self.event["scenario"] = "unknown"
        self.assertEqual(self.client.post("/assurance-demo/events", json=self.event).status_code, 422)


if __name__ == "__main__":
    unittest.main()
