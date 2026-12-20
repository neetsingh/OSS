"""Development activation stub."""
import math
import os
import random
import threading
import time
from collections import deque
from dataclasses import dataclass
from uuid import UUID

from fastapi import FastAPI, Header, HTTPException
from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from pydantic import BaseModel
from sqlalchemy import delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert
import uvicorn
from backend.core.config import load_workflow_environment
from backend.api.models import Text
from backend.core.logging_json import configure_json_logging
from backend.core.orm import ActivationOperation, OrderRequest, ServiceOrder, SimulatorOperation
from backend.core.session import workflow_session as connect
from backend.core.tracing import configure_tracing
from backend.orders.activation_view import activation_record, activation_records_query
from backend.orders.ntn import ActivationIntent, activation_intent
from backend.orders.events import record_order_event

load_workflow_environment()
configure_json_logging()

FAILURE_RATE = float(os.environ.get("FAILURE_RATE", "0.10"))
FAILURE_MODE = "timeout"
FAILURE_BATCH_SIZE = 10
TIMEOUT_SECONDS = 6.0
if not 0 <= FAILURE_RATE <= 1:
    raise ValueError("Invalid simulator failure rate")


app = FastAPI(title="OSS Activation Stub")
tracing_provider = configure_tracing("activation_stub")
FastAPIInstrumentor.instrument_app(app, tracer_provider=tracing_provider, excluded_urls="/health")


class OperationRequest(BaseModel):
    product_ref: str
    device_ref: str
    ntn_context: ActivationIntent


class ActivationRequest(BaseModel):
    orderId: UUID
    partnerId: UUID
    deviceId: Text
    serviceSpec: Text


class DriftInjection(BaseModel):
    activationRef: UUID


@dataclass(frozen=True)
class FailureReason:
    code: str
    reason: str
    action: str

    def event_message(self) -> str:
        return f"Simulated {self.code}: {self.reason} Suggested action: {self.action}"


REJECTION_REASONS = (
    FailureReason(
        "SUBSCRIBER_PROFILE_SYNC_DELAY",
        "The subscriber profile has not yet propagated to the core provisioning system.",
        "Retry; if it persists, check subscriber profile synchronization and UDM health.",
    ),
    FailureReason(
        "PARTNER_GATEWAY_UNAVAILABLE",
        "The partner provisioning gateway is temporarily unavailable.",
        "Retry; if it persists, check the partner interconnect and gateway health.",
    ),
    FailureReason(
        "CORE_PROVISIONING_OVERLOADED",
        "The core provisioning service is temporarily overloaded.",
        "Retry with backoff; if it persists, check core provisioning capacity.",
    ),
)
TIMEOUT_REASON = FailureReason(
    "ACTIVATION_RESPONSE_TIMEOUT",
    "The provisioning response was delayed after activation_stub recorded the operation.",
    "Query the existing operation before retrying; investigate the provisioning response path.",
)


def choose_failure(sample: float, rate: float, mode: str = "mixed"):
    if sample < rate and mode == "error":
        return "rejected", REJECTION_REASONS[int(sample / rate * len(REJECTION_REASONS))]
    if sample < rate and mode == "timeout":
        return "timeout", TIMEOUT_REASON
    if sample < rate / 2:
        return "rejected", REJECTION_REASONS[int(sample / (rate / 2) * len(REJECTION_REASONS))]
    if sample < rate:
        return "timeout", TIMEOUT_REASON
    return None, None


class BatchFailureScheduler:
    """Assigns exact failure/timeout percentages across rolling request batches."""

    def __init__(self, batch_size: int, rate: float, mode: str = "mixed", persistent: bool = False):
        self.batch_size = batch_size
        self.rate = rate
        self.mode = mode
        self.persistent = persistent
        self._lock = threading.Lock()
        self._batch_id = 0
        self._batch_failures = 0
        self._slots: deque[tuple[str | None, FailureReason | None]] = deque()
        self._reason_cursor = 0
        self._mixed_flip = False
        self._assigned: dict[str, tuple[str | None, FailureReason | None, int, int]] = {}

    def _refill(self) -> None:
        self._batch_id += 1
        failure_count = min(self.batch_size, max(0, round(self.batch_size * self.rate)))
        self._batch_failures = failure_count
        slots: list[tuple[str | None, FailureReason | None]] = []

        if self.mode == "error":
            timeout_count, reject_count = 0, failure_count
        elif self.mode == "timeout":
            timeout_count, reject_count = failure_count, 0
        else:
            timeout_count = failure_count // 2
            reject_count = failure_count // 2
            if failure_count % 2 == 1:
                if self._mixed_flip:
                    timeout_count += 1
                else:
                    reject_count += 1
                self._mixed_flip = not self._mixed_flip

        for _ in range(reject_count):
            reason = REJECTION_REASONS[self._reason_cursor % len(REJECTION_REASONS)]
            self._reason_cursor += 1
            slots.append(("rejected", reason))
        for _ in range(timeout_count):
            slots.append(("timeout", TIMEOUT_REASON))
        while len(slots) < self.batch_size:
            slots.append((None, None))

        random.shuffle(slots)
        self._slots = deque(slots)

    def next_outcome(self, operation_id: str) -> tuple[str | None, FailureReason | None, int, int]:
        with self._lock:
            if self.persistent and operation_id in self._assigned:
                return self._assigned[operation_id]
            if not self._slots:
                self._refill()
            failure, reason = self._slots.popleft()
            result = (failure, reason, self._batch_id, self._batch_failures)
            if self.persistent:
                self._assigned[operation_id] = result
            return result

    def lookup_assigned(self, operation_id: str) -> tuple[str | None, FailureReason | None, int, int] | None:
        with self._lock:
            return self._assigned.get(operation_id)


batch_scheduler = BatchFailureScheduler(
    batch_size=FAILURE_BATCH_SIZE,
    rate=FAILURE_RATE,
    mode=FAILURE_MODE,
    persistent=True,
)


@app.get("/health")
def health():
    """Health check endpoint."""
    return {"status": "ok", "service": "activation_stub"}


@app.post("/operations/{operation_id}")
def activate_operation(operation_id: str, request: OperationRequest):
    """Simulate activation of a service operation."""
    intent = request.ntn_context.model_dump(mode="json", exclude_none=True)
    if request.device_ref != intent["imsi"]:
        raise HTTPException(status_code=409, detail="Device does not match NTN intent")
    failure = None
    reason = None
    with connect() as conn:
        conn.execute(select(func.pg_advisory_xact_lock(
            func.hashtextextended(f"simulator-device:{request.device_ref}", 0)
        )))
        operation = conn.execute(select(*SimulatorOperation.__table__.columns).where(
            SimulatorOperation.operation_id == operation_id,
        )).mappings().one_or_none()
        if operation is None:
            order = conn.execute(select(ActivationOperation.order_id, ServiceOrder.partner_id).join(
                ServiceOrder, ServiceOrder.order_id == ActivationOperation.order_id,
            ).where(ActivationOperation.operation_id == operation_id)).mappings().one_or_none()
            existing_query = select(SimulatorOperation.operation_id).outerjoin(
                ActivationOperation, ActivationOperation.operation_id == SimulatorOperation.operation_id,
            ).outerjoin(ServiceOrder, ServiceOrder.order_id == ActivationOperation.order_id).where(
                SimulatorOperation.device_ref == request.device_ref,
                or_(SimulatorOperation.ntn_context["imsi"].astext == intent["imsi"],
                    SimulatorOperation.ntn_context["imsi"].astext.is_(None)),
            )
            if order is not None:
                existing_query = existing_query.where(or_(
                    ServiceOrder.partner_id == order["partner_id"], ServiceOrder.partner_id.is_(None),
                ))
            existing_device = conn.execute(existing_query).first()
            if existing_device:
                raise HTTPException(status_code=409, detail="An activation already exists for this device and subscription")
            created = False
            failure, reason, batch_id, batch_failures = batch_scheduler.next_outcome(str(operation_id))
            if failure != "rejected":
                operation = conn.execute(insert(SimulatorOperation).values(
                    operation_id=operation_id, product_ref=request.product_ref,
                    device_ref=request.device_ref, status="completed", ntn_context=intent,
                ).on_conflict_do_nothing(index_elements=[SimulatorOperation.operation_id]).returning(
                    *SimulatorOperation.__table__.columns
                )).mappings().one_or_none()
                created = operation is not None
                if operation is None:
                    operation = conn.execute(select(*SimulatorOperation.__table__.columns).where(
                        SimulatorOperation.operation_id == operation_id,
                    )).mappings().one_or_none()
                    failure = None
                    reason = None
            span = trace.get_current_span()
            span.set_attribute("ntn.subscriber_state", intent["subscriberState"])
            if intent["subscriberState"] == "PARKED":
                span.set_attribute(
                    "ntn.parked.reason",
                    "Order requested subscriberState=PARKED (pre-provisioned); attach and billable data are barred until activated.",
                )
            span.set_attribute("simulation.batch.id", batch_id)
            span.set_attribute("simulation.batch.size", FAILURE_BATCH_SIZE)
            span.set_attribute("simulation.batch.failures", batch_failures)
            if reason:
                span.set_attribute("simulation.failure.code", reason.code)
                span.set_attribute("simulation.failure.reason", reason.reason)
                span.set_attribute("error.type", reason.code)
                span.set_status(Status(StatusCode.ERROR, f"{reason.code}: {reason.reason}"))
            if order and (created or failure == "rejected"):
                if failure == "rejected":
                    if reason is None:
                        raise RuntimeError("Simulated rejection has no failure reason")
                    record_order_event(conn, order["order_id"], "activation_stub", "activation.rejected",
                                       reason.event_message(), "WARNING")
                else:
                    message = (f"Simulator recorded NTN intent in {intent['subscriberState']} state; "
                               "no device was activated.")
                    record_order_event(conn, order["order_id"], "activation_stub", "activation.completed", message)
                    if failure == "timeout":
                        if reason is None:
                            raise RuntimeError("Simulated timeout has no failure reason")
                        record_order_event(conn, order["order_id"], "activation_stub", "activation.timeout",
                                           reason.event_message(), "WARNING")
        if operation is not None and (
            operation["product_ref"] != request.product_ref or operation["device_ref"] != request.device_ref
            or operation["ntn_context"] != intent
        ):
            raise HTTPException(status_code=409, detail="Operation already exists with different input")
        if operation is not None and failure is None:
            assigned = batch_scheduler.lookup_assigned(str(operation_id))
            if assigned is not None and assigned[0] == "timeout":
                failure, reason, batch_id, batch_failures = assigned
                span = trace.get_current_span()
                span.set_attribute("simulation.batch.id", batch_id)
                span.set_attribute("simulation.batch.size", FAILURE_BATCH_SIZE)
                span.set_attribute("simulation.batch.failures", batch_failures)
                if reason:
                    span.set_attribute("simulation.failure.code", reason.code)
                    span.set_attribute("simulation.failure.reason", reason.reason)
                    span.set_attribute("error.type", reason.code)
                    span.set_status(Status(StatusCode.ERROR, f"{reason.code}: {reason.reason}"))
    if failure == "rejected":
        if reason is None:
            raise RuntimeError("Simulated rejection has no failure reason")
        raise HTTPException(status_code=503, detail={
            "simulated": True, "code": reason.code, "reason": reason.reason,
            "suggested_action": reason.action, "retryable": True,
        })
    if failure == "timeout":
        time.sleep(TIMEOUT_SECONDS)
    return dict(operation) if operation is not None else None


@app.get("/operations/{operation_id}")
def get_operation(operation_id: str):
    with connect() as conn:
        operation = conn.execute(select(*SimulatorOperation.__table__.columns).where(
            SimulatorOperation.operation_id == operation_id,
        )).mappings().one_or_none()
    if not operation:
        raise HTTPException(status_code=404, detail="Operation not found")
    return dict(operation)


@app.post("/stub/activations")
def create_activation(request: ActivationRequest, idempotency_key: str | None = Header(default=None)):
    if idempotency_key is not None and idempotency_key != str(request.orderId):
        raise HTTPException(status_code=409, detail="Idempotency key must match orderId")
    with connect() as conn:
        row = conn.execute(select(
            ActivationOperation.operation_id, ServiceOrder.partner_id, OrderRequest.device_ref,
            OrderRequest.product_ref, OrderRequest.ntn_payload,
        ).join(ServiceOrder, ServiceOrder.order_id == ActivationOperation.order_id).join(
            OrderRequest, OrderRequest.order_id == ServiceOrder.order_id,
        ).where(
            ServiceOrder.order_id == request.orderId, ActivationOperation.operation_kind == "activate",
        )).mappings().one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Activation order not found")
    if (row["partner_id"], row["device_ref"], row["product_ref"]) != (
        request.partnerId, request.deviceId, request.serviceSpec,
    ):
        raise HTTPException(status_code=409, detail="Activation does not match order")
    intent = activation_intent(row["ntn_payload"])
    activate_operation(str(row["operation_id"]), OperationRequest(
        product_ref=request.serviceSpec, device_ref=request.deviceId,
        ntn_context=ActivationIntent.model_validate(intent),
    ))
    with connect() as conn:
        record = conn.execute(activation_records_query().where(
            SimulatorOperation.operation_id == row["operation_id"],
        )).mappings().one()
        return activation_record(record)


@app.get("/stub/activations")
def list_activations():
    with connect() as conn:
        return [activation_record(row) for row in conn.execute(
            activation_records_query().order_by(SimulatorOperation.operation_id)
        ).mappings()]


@app.post("/stub/activations/inject-drift")
def inject_drift(request: DriftInjection):
    if os.getenv("ENABLE_DRIFT_INJECTION", "false").lower() != "true":
        raise HTTPException(status_code=403, detail="Drift injection is disabled")
    with connect() as conn:
        deleted = conn.execute(delete(SimulatorOperation).where(
            SimulatorOperation.operation_id == request.activationRef,
        ).returning(SimulatorOperation.operation_id)).scalar_one_or_none()
        if deleted is None:
            raise HTTPException(status_code=404, detail="Activation not found")
    return {"deletedActivationRef": deleted}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8001)
