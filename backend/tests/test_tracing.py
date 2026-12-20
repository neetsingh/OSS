import unittest
from contextlib import nullcontext
from unittest.mock import MagicMock, patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind

from backend.core.messaging import KafkaConnection
from backend.api import tracing


class TraceDisplayNameTest(unittest.TestCase):
    def setUp(self):
        self.trace_id = "1" * 32
        self.spans = [
            {"span_id": "parent", "name": "POST /operations/{operation_id}", "attributes": [
                {"key": "http.method", "value": {"string_value": "POST"}},
                {"key": "http.route", "value": {"string_value": "/operations/{operation_id}"}},
                {"key": "http.target", "value": {"string_value": "/operations/actual-id?secret=ignored"}},
            ]},
            {"span_id": "child", "parent_span_id": "parent", "name": "POST /operations/{operation_id} http send"},
            {"span_id": "unknown", "name": "GET /orders/{order_id}"},
            {"span_id": "mismatch", "parent_span_id": "parent", "name": "POST /other/{operation_id}"},
            {"span_id": "nested", "name": "GET /partners/{partner_id}/orders/{order_id}", "attributes": [
                {"key": "http.request.method", "value": {"stringValue": "GET"}},
                {"key": "http.route", "value": {"stringValue": "/partners/{partner_id}/orders/{order_id}"}},
                {"key": "url.full", "value": {"stringValue": "https://example.test/partners/p1/orders/o1?token=hidden"}},
            ]},
            {"span_id": "converters", "name": "GET /files/{owner:uuid}/{file:path}", "attributes": [
                {"key": "http.method", "value": {"string_value": "GET"}},
                {"key": "http.route", "value": {"string_value": "/files/{owner:uuid}/{file:path}"}},
                {"key": "url.path", "value": {"string_value": "/files/owner/folder/file.txt"}},
            ]},
        ]
        from types import SimpleNamespace
        from backend.core.auth import get_auth_context
        app = FastAPI()
        app.dependency_overrides[get_auth_context] = lambda: SimpleNamespace(
            is_admin=True, partner_ids=frozenset(), permissions=frozenset({"tracing:manage", "orders:read"}),
        )
        app.include_router(tracing.router)
        self.client = TestClient(app)

    def test_trace_and_order_resolve_paths_without_changing_recorded_names(self):
        conn = MagicMock()
        conn.execute.return_value.scalars.return_value = self.spans
        with patch.object(tracing, "connect", return_value=nullcontext(conn)):
            response = self.client.get(f"/tracing/traces/{self.trace_id}")
        spans = response.json()["spans"]
        self.assertEqual(spans[0]["name"], "POST /operations/{operation_id}")
        self.assertEqual(spans[0]["display_name"], "POST /operations/actual-id")
        self.assertEqual(spans[1]["display_name"], "POST /operations/actual-id http send")
        self.assertNotIn("display_name", spans[2])
        self.assertNotIn("display_name", spans[3])
        self.assertEqual(spans[4]["display_name"], "GET /partners/p1/orders/o1")
        self.assertEqual(spans[5]["display_name"], "GET /files/owner/folder/file.txt")
        self.assertNotIn("display_name", self.spans[0])

        conn = MagicMock()
        conn.execute.side_effect = [
            MagicMock(**{"scalar_one_or_none.return_value": uuid4()}),
            MagicMock(**{"scalars.return_value": [self.trace_id]}),
            MagicMock(**{"mappings.return_value": [
                {"trace_id": self.trace_id, "span": span} for span in self.spans
            ]}),
        ]
        with patch.object(tracing, "connect", return_value=nullcontext(conn)):
            response = self.client.get(f"/tracing/orders/{uuid4()}")
        self.assertEqual(response.json()["traces"][0]["spans"][1]["display_name"],
                         "POST /operations/actual-id http send")

    def test_unmatched_and_missing_paths_do_not_invent_identifiers(self):
        span = {"span_id": "bad", "name": "GET /operations/{operation_id}", "attributes": [
            {"key": "http.method", "value": {"string_value": "GET"}},
            {"key": "http.route", "value": {"string_value": "/operations/{operation_id}"}},
            {"key": "http.target", "value": {"string_value": "/unrelated/value"}},
        ]}
        cycle = {"span_id": "cycle", "parent_span_id": "cycle", "name": "GET /operations/{operation_id}"}
        self.assertEqual(tracing._with_display_names([span, cycle]), [span, cycle])


class MessagingTracingTest(unittest.TestCase):
    def setUp(self):
        self.exporter = InMemorySpanExporter()
        self.provider = TracerProvider()
        self.provider.add_span_processor(SimpleSpanProcessor(self.exporter))
        self.tracer = self.provider.get_tracer("test")
        self.get_tracer = patch("opentelemetry.trace.get_tracer", return_value=self.tracer)
        self.get_tracer.start()
        self.addCleanup(self.get_tracer.stop)
        self.addCleanup(self.provider.shutdown)

    def test_publish_injects_trace_context(self):
        mq = KafkaConnection()
        future = MagicMock()
        future.get.return_value = MagicMock(partition=0, offset=1)
        mq.producer = MagicMock()
        mq.producer.send.return_value = future
        original_headers = {"example": "value"}
        self.assertTrue(mq.publish_message("orders.submissions.v1", "{}", headers=original_headers))
        sent_headers = dict(mq.producer.send.call_args.kwargs["headers"])
        self.assertIn("traceparent", sent_headers)
        self.assertEqual(original_headers, {"example": "value"})

        producer, = self.exporter.get_finished_spans()
        self.assertEqual(producer.kind, SpanKind.PRODUCER)


if __name__ == "__main__":
    unittest.main()
