import json
import logging
import math
import os
import random
import time
from datetime import datetime, timedelta, timezone
from uuid import UUID

import httpx
from kafka.errors import KafkaError
import psycopg
from opentelemetry import trace
from opentelemetry.trace import SpanKind, Status, StatusCode
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from prometheus_client import REGISTRY, Counter, Histogram, start_http_server
from prometheus_client.core import GaugeMetricFamily
from sqlalchemy import func, insert, select, update
from sqlalchemy.exc import DBAPIError

from backend.orders import broker as messaging
from backend.core.config import load_workflow_environment
from backend.core.orm import ActivationOperation, OrderRequest, OutboxEvent, ServiceInstance, ServiceOrder
from backend.core.session import workflow_session as connect
from backend.core.tracing import configure_tracing, inject_trace_headers
from backend.core.logging_json import configure_json_logging
from backend.orders.events import record_order_event
from backend.orders.ntn import activation_intent, configuration_state_for, inventory_created_message
from backend.orders.state_machine import PUBLIC_STATE, transition

log = logging.getLogger(__name__)

load_workflow_environment()

ACTIVATION_STUB_URL = os.environ.get("ACTIVATION_STUB_URL", "http://127.0.0.1:8001")
INVENTORY_URL = os.environ.get("INVENTORY_URL")
RETRY_ENABLED = os.environ.get("ACTIVATION_RETRY_ENABLED", "true").lower() == "true"
MAX_ATTEMPTS = int(os.environ.get("ACTIVATION_MAX_ATTEMPTS", "3"))
EFFECTIVE_MAX_ATTEMPTS = MAX_ATTEMPTS if RETRY_ENABLED else 1
HTTP_TIMEOUT = float(os.environ.get("ACTIVATION_TIMEOUT_SECONDS", "2"))
SIMULATE_DRIFT_ON_TIMEOUT = os.environ.get("SIMULATE_DRIFT_ON_TIMEOUT", "true").lower() == "true"
if MAX_ATTEMPTS < 1 or not math.isfinite(HTTP_TIMEOUT) or HTTP_TIMEOUT <= 0:
    raise ValueError("Activation attempt limit and timeout must be positive")
ORDER_RESULTS = Counter("oss_order_results_total", "Terminal order results", ["outcome"])
for outcome in ("completed", "manual_review"):
    ORDER_RESULTS.labels(outcome=outcome)
ORDER_FAILURE_REASONS = Counter("oss_order_failures_by_reason_total", "Failed/manual-review orders by reason", ["reason"])
for _reason in ("activation_unconfirmed", "activation_rejected", "activation_timeout_drift"):
    ORDER_FAILURE_REASONS.labels(reason=_reason)
ACTIVATION_LATENCY = Histogram(
    "oss_activation_request_duration_seconds", "Duration of simulator activation POST attempts",
    buckets=(0.1, 0.25, 0.5, 1, 2, 5, 10),
)
ACTIVATION_ATTEMPTS = Counter("activation_attempts_total", "Activation POST attempts", ["result"])
TRANSITIONS = Counter("order_state_transitions_total", "Order state transitions", ["from_state", "to_state"])
for result in ("success", "error", "timeout"):
    ACTIVATION_ATTEMPTS.labels(result)


def transition_metric(source, target):
    TRANSITIONS.labels(PUBLIC_STATE[source], PUBLIC_STATE[target]).inc()


class WorkflowGauges:
    def describe(self):
        yield GaugeMetricFamily("orders_by_state", "Current orders by state", labels=["state"])
        yield GaugeMetricFamily("order_dlq_messages", "Messages in the order dead-letter queue")

    def collect(self):
        counts = {state: 0 for state in set(PUBLIC_STATE.values())}
        with connect() as conn:
            for state, count in conn.execute(
                select(ServiceOrder.status, func.count()).group_by(ServiceOrder.status)
            ):
                if state in PUBLIC_STATE:
                    counts[PUBLIC_STATE[state]] += count
        states = GaugeMetricFamily("orders_by_state", "Current orders by state", labels=["state"])
        for state, count in counts.items():
            states.add_metric([state], count)
        yield states
        try:
            dlq_depth = messaging.topic_message_count(messaging.DLQ)
            dlq = GaugeMetricFamily("order_dlq_messages", "Messages in the order dead-letter queue")
            dlq.add_metric([], dlq_depth)
            yield dlq
        except (KafkaError, OSError, ValueError):
            log.exception("Could not collect dead-letter queue depth")


class PermanentActivationError(Exception):
    """Activation was rejected with a non-retryable response."""


def claim(order_id):
    """Claim an order for processing; return the order row or None if already processed."""
    with connect() as conn:
        row = conn.execute(
            select(ServiceOrder.status, ServiceOrder.partner_id, ServiceOrder.correlation_id,
                   ActivationOperation.operation_id, ActivationOperation.attempt_count,
                   ActivationOperation.next_attempt_at,
                   OrderRequest.product_ref, OrderRequest.device_ref, OrderRequest.ntn_payload)
            .join(OrderRequest, OrderRequest.order_id == ServiceOrder.order_id)
            .join(ActivationOperation, ActivationOperation.order_id == ServiceOrder.order_id)
            .where(ServiceOrder.order_id == order_id, ActivationOperation.operation_kind == "activate")
            .with_for_update(of=(ServiceOrder, ActivationOperation))
        ).mappings().one_or_none()
        if not row or row["status"] not in ("accepted", "processing", "pending_retry"):
            return None
        fresh = row["status"] == "accepted"
        if fresh:
            conn.execute(update(ServiceOrder).where(ServiceOrder.order_id == order_id).values(
                status=transition(row["status"], "processing"), updated_at=func.now(),
            ))
            conn.execute(update(ActivationOperation).where(
                ActivationOperation.operation_id == row["operation_id"]
            ).values(status="processing", updated_at=func.now()))
            record_order_event(conn, order_id, "ORCHESTRATOR", "order.claimed",
                               "Order claimed and moved to processing.")
            transition_metric(row["status"], "processing")
        else:
            record_order_event(conn, order_id, "ORCHESTRATOR", "order.resumed",
                               "Redelivered order; checking the existing activation outcome.")
        return dict(row), fresh


def matches_operation(operation, row):
    return (
        operation.get("status") == "completed"
        and operation.get("product_ref") == row["product_ref"]
        and operation.get("device_ref") == row["device_ref"]
        and operation.get("ntn_context") == activation_intent(row.get("ntn_payload"))
    )


def lookup(client, row):
    """Check if the operation was completed on the simulator."""
    try:
        response = activation_request(client, "GET", row["operation_id"])
        if response.status_code != 200:
            return False
        operation = response.json()
        return matches_operation(operation, row)
    except (httpx.RequestError, ValueError):
        log.warning("Could not verify simulated activation outcome", exc_info=True)
        return False


def activation_request(client, method, operation_id, payload=None):
    span_name = "activation_stub.activate (POST)" if method == "POST" else f"activation_stub.lookup ({method})"
    with trace.get_tracer(__name__).start_as_current_span(
        span_name, kind=SpanKind.CLIENT,
        attributes={"simulation": True, "http.request.method": method},
    ) as span:
        headers = inject_trace_headers(extra={"Idempotency-Key": str(operation_id)} if method == "POST" else None)
        started = time.monotonic()
        try:
            response = client.request(
                method, f"{ACTIVATION_STUB_URL}/operations/{operation_id}", json=payload, headers=headers,
            )
        except httpx.TimeoutException as exc:
            if method == "POST":
                ACTIVATION_ATTEMPTS.labels("timeout").inc()
            span.set_attribute("error.type", type(exc).__name__)
            span.set_status(Status(StatusCode.ERROR, "activation_stub request timed out"))
            raise
        except httpx.RequestError as exc:
            if method == "POST":
                ACTIVATION_ATTEMPTS.labels("error").inc()
            span.set_attribute("error.type", type(exc).__name__)
            span.set_status(Status(StatusCode.ERROR, "activation_stub request failed"))
            raise
        finally:
            if method == "POST":
                duration = time.monotonic() - started
                ACTIVATION_LATENCY.observe(duration)
        if method == "POST":
            ACTIVATION_ATTEMPTS.labels("success" if response.status_code < 400 else "error").inc()
        span.set_attribute("http.response.status_code", response.status_code)
        if response.status_code >= 400:
            span.set_attribute("error.type", f"http_{response.status_code}")
            span.set_status(Status(StatusCode.ERROR, f"activation_stub returned HTTP {response.status_code}"))
        return response


def confirmed(client, row, fresh, attempts=3, *, raise_permanent=False, skip_lookup=False):
    """Activate or look up the operation; return True if confirmed completed."""
    if not fresh and not skip_lookup and lookup(client, row):
        return True
    for attempt in range(attempts):
        try:
            intent = activation_intent(row.get("ntn_payload"))
            payload = {"product_ref": row["product_ref"], "device_ref": row["device_ref"], "ntn_context": intent}
            response = activation_request(client, "POST", row["operation_id"], payload)
            if response.status_code == 200:
                operation = response.json()
                return matches_operation(operation, row)
            if response.status_code < 500 and response.status_code not in (408, 429):
                if raise_permanent:
                    raise PermanentActivationError(f"Activation rejected with HTTP {response.status_code}")
                return False
            log.warning("Simulator returned HTTP %s on attempt %s", response.status_code, attempt + 1)
        except (httpx.RequestError, ValueError):
            log.warning("Simulated activation response unavailable; checking outcome", exc_info=True)
        if not skip_lookup and lookup(client, row):
            return True
        if attempt + 1 < attempts:
            time.sleep(random.uniform(0.25, 0.5) * (2 ** attempt))
    return False


def begin_attempt(order_id, operation_id, *, count_attempt=True):
    with connect() as conn:
        row = conn.execute(select(ServiceOrder.status, ActivationOperation.attempt_count).join(
            ActivationOperation, ActivationOperation.order_id == ServiceOrder.order_id,
        ).where(ServiceOrder.order_id == order_id, ActivationOperation.operation_id == operation_id)
            .with_for_update(of=(ServiceOrder, ActivationOperation))).mappings().one()
        if row["status"] == "pending_retry":
            conn.execute(update(ServiceOrder).where(ServiceOrder.order_id == order_id).values(
                status=transition(row["status"], "processing"), updated_at=func.now(),
            ))
            transition_metric("pending_retry", "processing")
        elif row["status"] != "processing":
            raise ValueError(f"Cannot attempt activation from {row['status']}")
        attempts = row["attempt_count"] + (1 if count_attempt else 0)
        conn.execute(update(ActivationOperation).where(
            ActivationOperation.operation_id == operation_id,
        ).values(status="processing", attempt_count=attempts, next_attempt_at=None, updated_at=func.now()))
        return attempts


def schedule_retry(order_id, operation_id, delay):
    with connect() as conn:
        order = conn.execute(select(ServiceOrder.status).where(
            ServiceOrder.order_id == order_id,
        ).with_for_update()).scalar_one()
        conn.execute(update(ServiceOrder).where(ServiceOrder.order_id == order_id).values(
            status=transition(order, "pending_retry"), updated_at=func.now(),
        ))
        transition_metric(order, "pending_retry")
        conn.execute(update(ActivationOperation).where(
            ActivationOperation.operation_id == operation_id,
        ).values(status="pending_retry", next_attempt_at=datetime.now(timezone.utc) + timedelta(seconds=delay),
                 updated_at=func.now()))
        record_order_event(conn, order_id, "ORCHESTRATOR", "order.retry",
                           "Activation was not confirmed; a bounded retry is scheduled.", "WARNING")


def finish(order_id, row, success, reason="activation_unconfirmed"):
    """Record the activation result and transition the order state."""
    with connect() as conn:
        order = conn.execute(select(*ServiceOrder.__table__.columns).where(
            ServiceOrder.order_id == order_id,
        ).with_for_update()).mappings().one_or_none()
        if not order or order["status"] not in ("processing", "pending_retry"):
            return
        if success:
            if order["status"] != "processing":
                raise ValueError("Cannot complete an order while retry is pending")
            service_id = order["service_id"]
            if service_id is None:
                if INVENTORY_URL and not SIMULATE_DRIFT_ON_TIMEOUT:
                    raise RuntimeError("Inventory did not record the activated service")
                if not INVENTORY_URL:
                    intent = activation_intent(row.get("ntn_payload"))
                    configuration = configuration_state_for(intent["subscriberState"])
                    service_id = conn.execute(insert(ServiceInstance).values(
                        partner_id=order["partner_id"], product_ref=row["product_ref"],
                        protected_device_ref=row["device_ref"],
                        configuration_state=configuration,
                        connection_verification_state="unknown",
                    ).returning(ServiceInstance.service_id)).scalar_one()
                    record_order_event(conn, order_id, "INVENTORY", "inventory.created",
                                       inventory_created_message(configuration))
            with trace.get_tracer(__name__).start_as_current_span("order.completed") as span:
                conn.execute(update(ServiceOrder).where(ServiceOrder.order_id == order_id).values(
                    status=transition(order["status"], "completed"), service_id=service_id, updated_at=func.now(),
                ))
                if service_id is not None:
                    span.set_attribute("oss.service.id", str(service_id))
                record_order_event(conn, order_id, "ORCHESTRATOR", "order.completed",
                                   "Order completed after simulated activation.")
        else:
            with trace.get_tracer(__name__).start_as_current_span("order.manual_review") as span:
                conn.execute(update(ServiceOrder).where(ServiceOrder.order_id == order_id).values(
                    status=transition(order["status"], "failed"), updated_at=func.now(),
                ))
                log.warning("Order %s needs manual review: %s", order_id, reason)
                if reason == "activation_timeout_drift":
                    manual_msg = (
                        "activation_stub timed out after recording the operation; inventory was skipped "
                        "(MISSING_IN_INVENTORY drift). Run reconciliation or manual review."
                    )
                elif reason == "activation_rejected":
                    manual_msg = "Activation was permanently rejected by activation_stub; manual review required."
                else:
                    manual_msg = "Activation outcome was not confirmed; manual review required."
                span.set_status(Status(StatusCode.ERROR, manual_msg))
                if reason:
                    span.set_attribute("oss.failure.reason", reason)
                record_order_event(conn, order_id, "ORCHESTRATOR", "order.manual_review", manual_msg, "WARNING")
                headers = inject_trace_headers(order["correlation_id"])
                conn.execute(insert(OutboxEvent).values(
                    order_id=order_id, event_type="order.failed.dlq", routing_key=messaging.DLQ_ROUTING_KEY,
                    payload={"order_id": str(order_id), "reason": reason},
                    trace_context=headers,
                ))
        conn.execute(update(ActivationOperation).where(
            ActivationOperation.operation_id == row["operation_id"]
        ).values(status="completed" if success else "failed",
                 last_checked_at=func.now(), updated_at=func.now()))
    ORDER_RESULTS.labels(outcome="completed" if success else "manual_review").inc()
    if not success:
        ORDER_FAILURE_REASONS.labels(reason=reason).inc()
    transition_metric(order["status"], "completed" if success else "failed")


def process(order_id, client):
    """Process one order: claim, activate, and record the result."""
    with connect() as lock_conn:
        lock_conn.execute(select(func.pg_advisory_xact_lock(
            func.hashtextextended(f"order-activation:{order_id}", 0)
        )))
        claimed = claim(order_id)
        if claimed:
            row, fresh = claimed
            attempts = row["attempt_count"]
            success = not fresh and lookup(client, row)
            failure_reason = "activation_unconfirmed"
            if success:
                begin_attempt(order_id, row["operation_id"], count_attempt=False)
            while not success and attempts < EFFECTIVE_MAX_ATTEMPTS:
                if row["next_attempt_at"] is not None:
                    delay = (row["next_attempt_at"] - datetime.now(timezone.utc)).total_seconds()
                    if delay > 0:
                        time.sleep(delay)
                    row["next_attempt_at"] = None
                attempts = begin_attempt(order_id, row["operation_id"])
                try:
                    success = confirmed(client, row, True, attempts=1, raise_permanent=True, skip_lookup=SIMULATE_DRIFT_ON_TIMEOUT)
                except PermanentActivationError as exc:
                    log.warning("Activation rejected without retry: %s", exc)
                    failure_reason = "activation_rejected"
                    break
                if not success and attempts < EFFECTIVE_MAX_ATTEMPTS:
                    delay = random.uniform(0.25, 0.5) * (2 ** (attempts - 1))
                    schedule_retry(order_id, row["operation_id"], delay)
                    time.sleep(delay)
            orch_span = trace.get_current_span()
            subscriber_state = None
            if row.get("ntn_payload"):
                try:
                    subscriber_state = activation_intent(row["ntn_payload"]).get("subscriberState")
                except (KeyError, IndexError, TypeError, ValueError):
                    subscriber_state = None
            if subscriber_state:
                orch_span.set_attribute("ntn.subscriber_state", subscriber_state)
                if subscriber_state == "PARKED":
                    orch_span.set_attribute(
                        "ntn.parked.reason",
                        "Order requested subscriberState=PARKED (pre-provisioned); service stored as PARKED in inventory until activated.",
                    )
            skip_inventory_for_drift = False
            if SIMULATE_DRIFT_ON_TIMEOUT and not success and lookup(client, row):
                skip_inventory_for_drift = True
                failure_reason = "activation_timeout_drift"
                with connect() as conn:
                    record_order_event(
                        conn, order_id, "ORCHESTRATOR", "activation.drift",
                        "activation_stub timed out after recording the operation; skipped inventory write (MISSING_IN_INVENTORY drift).",
                        "WARNING",
                    )
            if success and INVENTORY_URL and not skip_inventory_for_drift:
                with trace.get_tracer(__name__).start_as_current_span(
                    "inventory.record", kind=SpanKind.CLIENT,
                ) as inv_span:
                    if subscriber_state:
                        inv_span.set_attribute("inventory.state", subscriber_state)
                        if subscriber_state == "PARKED":
                            inv_span.set_attribute(
                                "inventory.parked.reason",
                                "Pre-provisioned per order intent (subscriberState=PARKED); awaiting activation to ACTIVE.",
                            )
                    headers = inject_trace_headers()
                    response = client.put(
                        f"{INVENTORY_URL}/internal/inventory/activations/{order_id}",
                        json={"orderId": str(order_id), "partnerId": str(row["partner_id"]),
                              "deviceId": row["device_ref"], "activationRef": str(row["operation_id"])},
                        headers=headers,
                    )
                    response.raise_for_status()
            finish(order_id, row, success and not skip_inventory_for_drift, reason=failure_reason)
            if not success or skip_inventory_for_drift:
                status_msg = (
                    "ACTIVATION_RESPONSE_TIMEOUT: activation_stub timed out after recording the operation; skipped inventory write (MISSING_IN_INVENTORY drift)."
                    if skip_inventory_for_drift
                    else "ACTIVATION_REJECTED: activation_stub permanently rejected the activation request; manual review required."
                    if failure_reason == "activation_rejected"
                    else "ACTIVATION_UNCONFIRMED: Activation outcome could not be confirmed after bounded retries; manual review required."
                )
                orch_span.set_attribute("order.outcome", "failed")
                orch_span.set_attribute("order.failure.code", failure_reason)
                orch_span.set_attribute("order.failure.reason", status_msg)
                orch_span.set_status(Status(StatusCode.ERROR, status_msg))
            else:
                orch_span.set_attribute("order.outcome", "completed")


def main():
    configure_json_logging()
    REGISTRY.register(WorkflowGauges())
    start_http_server(8002)
    provider = configure_tracing("oss-order-orchestrator")
    try:
        run()
    finally:
        provider.shutdown()


def run():
    while True:
        consumer = None
        dlq_producer = None
        try:
            messaging.ensure_topics(client_id="oss-order-orchestrator-init")
            group_id = messaging.consumer_group()
            consumer = messaging.create_consumer(topic=messaging.TOPIC, group_id=group_id,
                                                 client_id="oss-order-orchestrator")
            dlq_producer = messaging.create_producer(client_id="oss-order-orchestrator-dlq")
            with httpx.Client(timeout=HTTP_TIMEOUT) as client:
                while True:
                    batch = consumer.poll(timeout_ms=1000, max_records=1)
                    for _tp, records in batch.items():
                        for record in records:
                            headers = messaging.decode_headers(record.headers)
                            context = TraceContextTextMapPropagator().extract(headers)
                            with trace.get_tracer(__name__).start_as_current_span(
                                "order.orchestrate", context=context, kind=SpanKind.CONSUMER,
                                attributes={
                                    "messaging.system": "kafka",
                                    "messaging.destination.name": record.topic,
                                    "messaging.kafka.consumer.group": group_id,
                                    "messaging.kafka.destination.partition": record.partition,
                                    "messaging.kafka.message.offset": record.offset,
                                    "simulation": True,
                                },
                            ) as span:
                                try:
                                    payload = record.value.decode("utf-8") if isinstance(record.value, (bytes, bytearray)) else record.value
                                    order_id = UUID(json.loads(payload)["order_id"])
                                    process(order_id, client)
                                except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
                                    span.record_exception(exc)
                                    span.set_status(Status(StatusCode.ERROR, "Invalid order message"))
                                    log.exception("Invalid message; forwarding to DLQ and committing offset")
                                    try:
                                        dlq_producer.send(
                                            messaging.DLQ,
                                            key=record.key,
                                            value=record.value,
                                            headers=record.headers,
                                        ).get(timeout=5)
                                    except (KafkaError, OSError):
                                        log.exception("Failed to forward poison message to Kafka DLQ")
                                    consumer.commit()
                                    continue
                                except (psycopg.Error, DBAPIError, httpx.HTTPError) as exc:
                                    span.record_exception(exc)
                                    span.set_status(Status(StatusCode.ERROR, "Order database error"))
                                    log.exception("Database error; reconnecting for redelivery")
                                    raise
                                consumer.commit()
        except (KafkaError, OSError, psycopg.Error, DBAPIError):
            log.exception("Worker connection failed")
            time.sleep(5)
        finally:
            if consumer is not None:
                try:
                    consumer.close()
                except Exception:
                    pass
            if dlq_producer is not None:
                try:
                    dlq_producer.close()
                except Exception:
                    pass


if __name__ == "__main__":
    main()
