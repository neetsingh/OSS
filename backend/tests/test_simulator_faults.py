import unittest
from contextlib import nullcontext
from unittest.mock import Mock, patch

from fastapi import HTTPException
from opentelemetry.sdk.trace import TracerProvider

from backend.orders import activation_stub as simulator
from backend.orders.activation_stub import choose_failure


class SimulatorFaultSelectionTest(unittest.TestCase):
    def test_fault_rate_is_split_between_rejection_and_timeout(self):
        self.assertEqual(choose_failure(0.0, 0.1)[0], "rejected")
        self.assertEqual(choose_failure(0.049, 0.1)[0], "rejected")
        self.assertEqual(choose_failure(0.05, 0.1)[0], "timeout")
        self.assertEqual(choose_failure(0.099, 0.1)[0], "timeout")
        self.assertEqual(choose_failure(0.1, 0.1), (None, None))
        self.assertEqual(choose_failure(0.0, 0.0), (None, None))
        self.assertEqual(choose_failure(0.75, 1.0, "error")[0], "rejected")
        self.assertEqual(choose_failure(0.25, 1.0, "timeout")[0], "timeout")

    def test_simulated_failures_include_code_and_reason_in_trace(self):
        device = "356938035643809"
        request = simulator.OperationRequest(
            product_ref="product", device_ref=device,
            ntn_context=simulator.ActivationIntent(
                imsi=device, msisdn="15551234567", imsiType="OSS_LOCAL",
                subscriberState="ACTIVE", dataMode="NIDD", apnName="example.apn",
                allowedRegions=["US"], qosTier="STANDARD",
            ),
        )
        operation = {
            "product_ref": request.product_ref, "device_ref": device,
            "ntn_context": request.ntn_context.model_dump(mode="json", exclude_none=True),
        }
        tracer = TracerProvider().get_tracer(__name__)
        for failure, reason in [
            *(("rejected", reason) for reason in simulator.REJECTION_REASONS),
            ("timeout", simulator.TIMEOUT_REASON),
        ]:
            with self.subTest(failure=failure, code=reason.code):
                conn = Mock()
                empty = Mock()
                empty.mappings.return_value.one_or_none.return_value = None
                empty.first.return_value = None
                inserted = Mock()
                inserted.mappings.return_value.one_or_none.return_value = operation
                conn.execute.side_effect = [Mock(), empty, empty, empty, inserted]
                with patch.object(simulator, "connect", return_value=nullcontext(conn)), \
                        patch.object(simulator.batch_scheduler, "next_outcome",
                                     return_value=(failure, reason, "batch-1", 1)), \
                        patch.object(simulator.time, "sleep"), \
                        tracer.start_as_current_span("activation") as span:
                    if failure == "rejected":
                        with self.assertRaises(HTTPException):
                            simulator.activate_operation("operation", request)
                    else:
                        simulator.activate_operation("operation", request)
                    self.assertEqual(span.attributes["simulation.failure.code"], reason.code)
                    self.assertEqual(span.attributes["simulation.failure.reason"], reason.reason)
