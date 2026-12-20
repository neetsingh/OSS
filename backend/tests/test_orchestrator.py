import unittest
from unittest.mock import MagicMock, patch
from copy import deepcopy

import httpx
from prometheus_client import REGISTRY

from backend.orders.orchestrator import PermanentActivationError, activation_request, confirmed


class ActivationVerificationTest(unittest.TestCase):
    def setUp(self):
        values = {
            "imsi": "999990123456789", "msisdn": "15551234567", "imsiType": "OSS_LOCAL",
            "subscriberState": "ACTIVE", "dataMode": "NIDD", "apnName": "apn",
            "allowedRegions": ["US"], "qosTier": "STANDARD",
        }
        self.row = {
            "operation_id": "operation", "product_ref": "product", "device_ref": values["imsi"],
            "ntn_payload": {"serviceOrderItem": [{"service": {
                "serviceCharacteristic": [{"name": key, "value": value} for key, value in values.items()]
            }}]},
        }
        self.operation = {"status": "completed", "product_ref": "product", "device_ref": values["imsi"],
                          "ntn_context": values}
        self.client = MagicMock()

    def test_timeout_checks_matching_simulator_record(self):
        self.client.request.side_effect = [
            httpx.ReadTimeout("response timed out"),
            httpx.Response(200, json=self.operation),
        ]
        self.assertTrue(confirmed(self.client, self.row, True))
        self.assertEqual(self.client.request.call_count, 2)

    def test_activation_latency_counts_failed_posts_but_not_lookups(self):
        metric = "oss_activation_request_duration_seconds_count"
        before = REGISTRY.get_sample_value(metric)
        self.client.request.side_effect = [
            httpx.ReadTimeout("response timed out"),
            httpx.Response(404),
        ]
        with self.assertRaises(httpx.ReadTimeout):
            activation_request(self.client, "POST", "operation")
        activation_request(self.client, "GET", "operation")
        self.assertEqual(REGISTRY.get_sample_value(metric) - before, 1)

    def test_mismatched_completed_record_is_not_confirmed(self):
        self.client.request.return_value = httpx.Response(
            200, json={**self.operation, "product_ref": "other"},
        )
        self.assertFalse(confirmed(self.client, self.row, False))

    def test_conflict_does_not_confirm_existing_operation(self):
        self.client.request.return_value = httpx.Response(409)
        self.assertFalse(confirmed(self.client, self.row, True))
        self.assertEqual(self.client.request.call_count, 1)

    def test_enriched_context_is_sent_and_checked_on_post_and_timeout_lookup(self):
        values = {
            "imsi": "999990123456789", "msisdn": "15551234567", "imsiType": "MNO_ROAMING",
            "subscriberState": "PARKED", "dataMode": "NIDD", "apnName": "apn",
            "allowedRegions": ["US"], "qosTier": "STANDARD", "roamingRoutes": ["S6a", "S8"],
        }
        self.row["device_ref"] = values["imsi"]
        self.row["ntn_payload"] = {"priority": "1", "serviceOrderItem": [{"service": {
            "serviceCharacteristic": [{"name": key, "value": value} for key, value in values.items()]
        }}]}
        intent = {**values, "priority": "1"}
        operation = {"status": "completed", "product_ref": "product", "device_ref": values["imsi"],
                     "ntn_context": intent}
        self.client.request.return_value = httpx.Response(200, json=operation)
        self.assertTrue(confirmed(self.client, self.row, True))
        self.assertEqual(self.client.request.call_args.kwargs["json"]["ntn_context"], intent)
        mismatch = deepcopy(operation)
        mismatch["ntn_context"]["subscriberState"] = "ACTIVE"
        self.client.request.return_value = httpx.Response(200, json=mismatch)
        self.assertFalse(confirmed(self.client, self.row, True))
        self.client.request.side_effect = [
            httpx.ReadTimeout("response timed out"), httpx.Response(200, json=operation),
        ]
        self.assertTrue(confirmed(self.client, self.row, True))

    def test_conflict_is_non_retryable_for_worker(self):
        self.client.request.return_value = httpx.Response(409)
        with self.assertRaises(PermanentActivationError):
            confirmed(self.client, self.row, True, attempts=1, raise_permanent=True)
        self.assertEqual(self.client.request.call_count, 1)

    @patch("backend.orders.orchestrator.time.sleep")
    @patch("backend.orders.orchestrator.random.uniform", return_value=0.25)
    def test_temporary_failure_is_retried_with_same_operation_id(self, uniform, sleep):
        self.client.request.side_effect = [
            httpx.Response(503), httpx.Response(404),
            httpx.Response(200, json=self.operation),
        ]
        self.assertTrue(confirmed(self.client, self.row, True))
        self.assertEqual([call.args[0] for call in self.client.request.call_args_list], ["POST", "GET", "POST"])
        self.assertTrue(all(call.args[1].endswith("/operations/operation") for call in self.client.request.call_args_list))
        sleep.assert_called_once_with(0.25)

    @patch("backend.orders.orchestrator.time.sleep")
    @patch("backend.orders.orchestrator.random.uniform", return_value=0.25)
    def test_failures_are_bounded_and_unconfirmed(self, uniform, sleep):
        self.client.request.side_effect = [httpx.Response(503), httpx.Response(404)] * 3
        self.assertFalse(confirmed(self.client, self.row, True))
        self.assertEqual(self.client.request.call_count, 6)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [0.25, 0.5])
