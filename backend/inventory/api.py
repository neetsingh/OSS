"""Independently instrumented inventory service."""

from typing import Literal
from uuid import UUID

from fastapi import FastAPI, HTTPException
from opentelemetry import trace
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags, set_span_in_context
from pydantic import BaseModel
from sqlalchemy import func, insert, select, update

from backend.api.tmf_orders_inventory import inventory_query, inventory_result, inventory_router
from backend.core.orm import ActivationOperation, OrderEvent, OrderRequest, ServiceInstance, ServiceOrder, SimulatorOperation, TraceSpan
from backend.core.logging_json import configure_json_logging
from backend.core.session import workflow_session as connect
from backend.core.tracing import configure_tracing
from backend.orders.events import record_order_event
from backend.orders.ntn import activation_intent, configuration_state_for, inventory_created_message, ntn_drift_fields

configure_json_logging()
app = FastAPI(title="OSS Service Inventory")
provider = configure_tracing("oss-inventory")
FastAPIInstrumentor.instrument_app(app, tracer_provider=provider, excluded_urls="/health")
app.include_router(inventory_router)


class ActivationReceipt(BaseModel):
    activationRef: UUID
    orderId: UUID
    partnerId: UUID
    deviceId: str


class DriftResolution(BaseModel):
    driftType: Literal["MISSING_IN_STUB", "MISSING_IN_INVENTORY", "STATE_MISMATCH"]
    deviceId: str
    serviceId: UUID | None = None
    activationRef: UUID | None = None
    source: str | None = None
    mode: str | None = None
    runId: str | None = None


@app.get("/health")
def health():
    with connect() as conn:
        conn.execute(select(1))
    return {"status": "ok"}


@app.get("/internal/reconciliation/inventory")
def reconciliation_inventory():
    with connect() as conn:
        rows = conn.execute(inventory_query().outerjoin(
            OrderRequest, OrderRequest.order_id == ServiceOrder.order_id,
        ).add_columns(OrderRequest.ntn_payload).order_by(ServiceInstance.service_id)).mappings()
        return [
            {
                **inventory_result(row),
                **(ntn_drift_fields(activation_intent(row["ntn_payload"]))
                   if row["ntn_payload"] is not None else {"imsi": None}),
            }
            for row in rows
        ]


@app.put("/internal/inventory/activations/{order_id}")
def record_activation(order_id: UUID, receipt: ActivationReceipt):
    if order_id != receipt.orderId:
        raise HTTPException(status_code=409, detail="Order does not match receipt")
    with connect() as conn:
        row = conn.execute(select(
            ServiceOrder.status, ServiceOrder.partner_id, ServiceOrder.service_id,
            OrderRequest.device_ref, OrderRequest.product_ref, OrderRequest.ntn_payload, ActivationOperation.operation_id,
            SimulatorOperation.status.label("activation_status"),
            SimulatorOperation.device_ref.label("activated_device"),
            SimulatorOperation.product_ref.label("activated_product"),
            SimulatorOperation.ntn_context.label("activated_context"),
        ).join(OrderRequest, OrderRequest.order_id == ServiceOrder.order_id).join(
            ActivationOperation, (ActivationOperation.order_id == ServiceOrder.order_id)
            & (ActivationOperation.operation_kind == "activate"),
        ).outerjoin(SimulatorOperation, SimulatorOperation.operation_id == ActivationOperation.operation_id).where(
            ServiceOrder.order_id == order_id,
        ).with_for_update(of=ServiceOrder)).mappings().one_or_none()
        if row is None:
            raise HTTPException(status_code=404, detail="Order not found")
        intent = activation_intent(row["ntn_payload"])
        if (row["status"] not in ("processing", "completed")
                or row["partner_id"] != receipt.partnerId or row["device_ref"] != receipt.deviceId
                or row["operation_id"] != receipt.activationRef or row["activation_status"] != "completed"
                or row["activated_device"] != row["device_ref"]
                or row["activated_product"] != row["product_ref"] or row["activated_context"] != intent):
            raise HTTPException(status_code=409, detail="Receipt does not match a confirmed activation")
        configuration = configuration_state_for(intent["subscriberState"])
        service_id = row["service_id"]
        if service_id is None:
            service_id = conn.execute(insert(ServiceInstance).values(
                partner_id=row["partner_id"], product_ref=row["product_ref"],
                protected_device_ref=row["device_ref"], configuration_state=configuration,
                connection_verification_state="unknown",
            ).returning(ServiceInstance.service_id)).scalar_one()
            conn.execute(update(ServiceOrder).where(ServiceOrder.order_id == order_id).values(service_id=service_id))
            record_order_event(conn, order_id, "INVENTORY", "inventory.created",
                               inventory_created_message(configuration))
        else:
            existing = conn.execute(select(ServiceInstance).where(
                ServiceInstance.service_id == service_id,
                ServiceInstance.partner_id == receipt.partnerId,
                ServiceInstance.protected_device_ref == receipt.deviceId,
                ServiceInstance.product_ref == row["product_ref"],
                ServiceInstance.configuration_state == configuration,
            )).scalar_one_or_none()
            if existing is None:
                raise HTTPException(status_code=409, detail="Existing inventory conflicts with activation")
        return {"id": service_id, "state": "PARKED" if configuration == "parked" else "ACTIVE"}


@app.post("/internal/reconciliation/resolve")
def resolve_drift(finding: DriftResolution):
    with connect() as conn:
        if finding.driftType == "MISSING_IN_STUB":
            service = conn.execute(select(
                ServiceInstance.protected_device_ref, ServiceInstance.configuration_state,
            ).where(
                ServiceInstance.service_id == finding.serviceId,
            ).with_for_update()).mappings().one_or_none()
            if service is None or service["protected_device_ref"] != finding.deviceId:
                raise HTTPException(status_code=409, detail="Inventory changed since scan")
            active = conn.execute(select(SimulatorOperation.operation_id).where(
                SimulatorOperation.device_ref == finding.deviceId,
                SimulatorOperation.status == "completed",
            )).first()
            if active or service["configuration_state"] != "configured":
                raise HTTPException(status_code=409, detail="Stub or inventory changed since scan")
            conn.execute(update(ServiceInstance).where(ServiceInstance.service_id == finding.serviceId).values(
                configuration_state="drifted", updated_at=func.now(),
            ))
            return {"action": "MARK_DRIFTED"}

        source = conn.execute(select(
            ServiceOrder.order_id, ServiceOrder.partner_id, ServiceOrder.status, ServiceOrder.service_id,
            OrderRequest.device_ref, OrderRequest.product_ref, OrderRequest.ntn_payload,
            SimulatorOperation.ntn_context, SimulatorOperation.device_ref.label("stub_device"),
            SimulatorOperation.product_ref.label("stub_product"), SimulatorOperation.status.label("stub_status"),
        ).join(ActivationOperation, ActivationOperation.order_id == ServiceOrder.order_id).join(
            SimulatorOperation, SimulatorOperation.operation_id == ActivationOperation.operation_id,
        ).join(OrderRequest, OrderRequest.order_id == ServiceOrder.order_id).where(
            SimulatorOperation.operation_id == finding.activationRef,
        ).with_for_update(of=ServiceOrder)).mappings().one_or_none()
        if (source is None or source["status"] not in ("completed", "failed") or source["stub_status"] != "completed"
                or source["stub_device"] != finding.deviceId or source["device_ref"] != finding.deviceId
                or source["stub_product"] != source["product_ref"]
                or source["ntn_context"] != activation_intent(source["ntn_payload"])
                or (source["ntn_context"] and source["ntn_context"]["subscriberState"] == "PARKED")):
            raise HTTPException(status_code=409, detail="Activation is ambiguous, in flight, or changed since scan")
        if finding.serviceId is not None and source["service_id"] != finding.serviceId:
            raise HTTPException(status_code=409, detail="Inventory belongs to another order")
        other = conn.execute(select(ServiceInstance.service_id).where(
            ServiceInstance.protected_device_ref == finding.deviceId,
            ServiceInstance.configuration_state == "configured",
            ServiceInstance.service_id != source["service_id"] if source["service_id"] else True,
        )).first()
        if other:
            raise HTTPException(status_code=409, detail="Another active inventory record exists for device")
        original_trace_id = conn.execute(
            select(OrderEvent.trace_id)
            .where(OrderEvent.order_id == source["order_id"], OrderEvent.trace_id.is_not(None))
            .order_by(OrderEvent.event_id.asc())
            .limit(1)
        ).scalar_one_or_none()
        parent_ctx = None
        if original_trace_id and len(original_trace_id) == 32:
            try:
                tid = int(original_trace_id, 16)
                anchor_span_id = conn.execute(
                    select(TraceSpan.span["span_id"].astext)
                    .where(
                        TraceSpan.trace_id == original_trace_id,
                        TraceSpan.span["name"].astext.in_(("order.manual_review", "order.orchestrate")),
                    )
                    .order_by(TraceSpan.captured_at.desc())
                    .limit(1)
                ).scalar_one_or_none()
                if not anchor_span_id:
                    anchor_span_id = conn.execute(
                        select(TraceSpan.span["span_id"].astext)
                        .where(TraceSpan.trace_id == original_trace_id)
                        .order_by(TraceSpan.captured_at.asc())
                        .limit(1)
                    ).scalar_one_or_none()
                sid = int(anchor_span_id, 16) if anchor_span_id and len(anchor_span_id) == 16 else 1
                parent_ctx = set_span_in_context(NonRecordingSpan(SpanContext(
                    trace_id=tid,
                    span_id=sid,
                    is_remote=True,
                    trace_flags=TraceFlags(TraceFlags.SAMPLED),
                )))
            except ValueError:
                parent_ctx = None
        previous_status = source["status"]
        if source["service_id"] is None:
            service_id = conn.execute(insert(ServiceInstance).values(
                partner_id=source["partner_id"], product_ref=source["stub_product"],
                protected_device_ref=source["stub_device"], configuration_state="configured",
                connection_verification_state="unknown",
            ).returning(ServiceInstance.service_id)).scalar_one()
        else:
            service_id = source["service_id"]
            conn.execute(update(ServiceInstance).where(ServiceInstance.service_id == service_id).values(
                product_ref=source["stub_product"], protected_device_ref=source["stub_device"],
                configuration_state="configured", updated_at=func.now(),
            ))
        conn.execute(update(ServiceOrder).where(ServiceOrder.order_id == source["order_id"]).values(
            service_id=service_id, status="completed", updated_at=func.now(),
        ))
        conn.execute(update(ActivationOperation).where(
            ActivationOperation.order_id == source["order_id"],
            ActivationOperation.operation_kind == "activate",
        ).values(status="completed", last_checked_at=func.now(), updated_at=func.now()))
        span_attrs = {
            "reconciliation.drift_type": finding.driftType,
            "reconciliation.action": "RESTORE_ACTIVE",
            "reconciliation.device_id": finding.deviceId,
            "reconciliation.order_id": str(source["order_id"]),
            "reconciliation.service_id": str(service_id),
            "reconciliation.previous_order_status": previous_status,
            "reconciliation.mode": finding.mode or "AUTO_FIX",
            "oss.service.id": str(service_id),
            "oss.drift.type": finding.driftType,
            "oss.reconciliation.action": "RESTORE_ACTIVE",
            "http.response.status_code": 200,
        }
        if finding.source:
            span_attrs["reconciliation.source"] = finding.source
        if finding.runId:
            span_attrs["reconciliation.run_id"] = finding.runId
        with trace.get_tracer(__name__).start_as_current_span(
            "reconciliation.restore_active",
            context=parent_ctx,
            attributes=span_attrs,
        ):
            record_order_event(
                conn,
                source["order_id"],
                "RECONCILIATION",
                "reconciliation.fixed",
                f"Reconciliation fixed {finding.driftType} drift: restored service {service_id} to ACTIVE and completed order without re-invoking activation_stub.",
                "INFO",
            )
        return {"action": "RESTORE_ACTIVE", "id": service_id}
