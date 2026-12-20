import json
import logging
import time
from uuid import uuid4

from kafka.errors import KafkaError, KafkaTimeoutError
from opentelemetry import trace
from opentelemetry.trace import SpanKind, Status, StatusCode
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from sqlalchemy import func, select, update

from backend.core.config import load_workflow_environment
from backend.core.logging_json import configure_json_logging
from backend.core.orm import OutboxEvent
from backend.core.session import workflow_session as connect
from backend.core.tracing import configure_tracing, inject_trace_headers
from backend.orders import broker as messaging
from backend.orders.events import record_order_event

log = logging.getLogger(__name__)

load_workflow_environment()


def broker_node(producer=None):
    """Resolve the connected Kafka broker node from cluster metadata, if available."""
    try:
        node = messaging.describe_broker_node(producer)
        if node:
            return node
        log.warning("Kafka broker metadata unavailable; node not resolved")
    except (KafkaError, OSError, ValueError, TypeError) as exc:
        log.warning("Kafka node lookup failed: %s", type(exc).__name__)
    return None


def publish_one(producer, node=None, event_type: str | None = "order.submitted.v1"):
    """Publish one unpublished outbox event to Kafka and mark it as published."""
    with connect() as conn:
        query = select(*OutboxEvent.__table__.columns).where(OutboxEvent.published_at.is_(None))
        if event_type is not None:
            event_types = (event_type, "order.failed.dlq") if event_type == "order.submitted.v1" else (event_type,)
            query = query.where(OutboxEvent.event_type.in_(event_types))
        event = conn.execute(query.order_by(
            OutboxEvent.created_at, OutboxEvent.event_id,
        ).with_for_update(skip_locked=True).limit(1)).mappings().one_or_none()
        if not event:
            return False
        topic = messaging.topic_for_routing_key(event.get("routing_key") or event.get("event_type"))
        key = str(event["order_id"]).encode("utf-8") if event.get("order_id") else str(event["event_id"]).encode("utf-8")
        propagator = TraceContextTextMapPropagator()
        context = propagator.extract(event["trace_context"] or {})
        with trace.get_tracer(__name__).start_as_current_span(
            "order.outbox.publish", context=context, kind=SpanKind.PRODUCER,
            attributes={"messaging.system": "kafka", "messaging.destination.name": topic},
        ) as span:
            correlation_id = (event["trace_context"] or {}).get("correlationId")
            raw_headers = inject_trace_headers(correlation_id)
            raw_headers["message_id"] = str(event["event_id"])
            raw_headers["event_type"] = str(event.get("event_type", ""))
            headers = messaging.encode_headers(raw_headers)
            try:
                future = producer.send(
                    topic,
                    key=key,
                    value=json.dumps(event["payload"]).encode("utf-8"),
                    headers=headers,
                )
                metadata = future.get(timeout=10)
                if metadata is not None:
                    span.set_attribute("messaging.kafka.destination.partition", getattr(metadata, "partition", 0))
                    span.set_attribute("messaging.kafka.message.offset", getattr(metadata, "offset", 0))
            except (KafkaError, KafkaTimeoutError, OSError) as exc:
                span.record_exception(exc)
                span.set_status(Status(StatusCode.ERROR, "Outbox publish failed"))
                conn.execute(update(OutboxEvent).where(OutboxEvent.event_id == event["event_id"]).values(
                    attempt_count=OutboxEvent.attempt_count + 1, last_error=type(exc).__name__,
                ))
                if event["order_id"]:
                    record_order_event(conn, event["order_id"], "RELAY", "broker.rejected",
                                       f"Kafka publish failed ({type(exc).__name__}); relay will retry.",
                                       "WARNING", broker_node=node)
                log.error("Outbox event %s was not confirmed by Kafka", event["event_id"])
                return False
            conn.execute(update(OutboxEvent).where(OutboxEvent.event_id == event["event_id"]).values(
                published_at=func.now(), attempt_count=OutboxEvent.attempt_count + 1, last_error=None,
            ))
            if event["order_id"]:
                current_event_type = event.get("event_type", "")
                if current_event_type == "order.failed.dlq":
                    msg = "Kafka confirmed the DLQ event."
                    level = "WARNING"
                elif current_event_type == "order.completed":
                    msg = "Kafka confirmed the completion event."
                    level = "INFO"
                else:
                    msg = "Kafka confirmed the submission event."
                    level = "INFO"
                record_order_event(conn, event["order_id"], "KAFKA", "broker.confirmed",
                                   msg, level, broker_node=node)
    return True


def main():
    configure_json_logging()
    provider = configure_tracing("oss-order-relay")
    try:
        run()
    finally:
        provider.shutdown()


def run():
    while True:
        producer = None
        try:
            client_id = f"oss-order-relay-{uuid4()}"
            messaging.ensure_topics(client_id=client_id)
            producer = messaging.create_producer(client_id=client_id)
            node = broker_node(producer)
            while True:
                if not publish_one(producer, node):
                    time.sleep(0.5)
        except (KafkaError, OSError) as exc:
            log.error("Outbox relay connection failed: %s", type(exc).__name__)
            time.sleep(5)
        finally:
            if producer is not None:
                try:
                    producer.close()
                except Exception:
                    pass


if __name__ == "__main__":
    main()
