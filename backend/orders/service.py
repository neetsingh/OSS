from datetime import datetime, timezone
import hashlib
import json
import secrets
from typing import Literal
from uuid import UUID, uuid4

from backend.core.tracing import inject_trace_headers
from sqlalchemy import func, insert, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from backend.core.connection_compat import statement_executor
from backend.core.orm import ActivationOperation, OrderIdempotency, OrderRequest, OutboxEvent, Partner, ServiceInstance, ServiceOrder, SimulatorOperation
from backend.orders.events import record_order_event
from backend.orders.ntn import activation_intent


class Conflict(Exception):
    pass


class UnknownPartner(Exception):
    pass


def _compute_request_digest(product: str, device: str, iccid: str | None = None, *,
                            ntn_payload: dict | None = None) -> str:
    """Compute a digest of the activation input, including any NTN context."""
    request = {
        "product_ref": product,
        "device_ref": device,
    }
    if iccid is not None:
        request["iccid"] = iccid
    if ntn_payload is not None:
        request["ntn_payload"] = ntn_payload
    request_json = json.dumps(request, sort_keys=True)
    return hashlib.sha256(request_json.encode()).hexdigest()


def generate_batch_id(prefix: Literal["SB", "MB"], conn=None) -> str:
    """Generate a batch ID in the format (SB|MB)YYYYMMDDHHMM_NNNN."""
    if prefix not in ("SB", "MB"):
        raise ValueError("Batch ID prefix must be SB or MB")
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M")
    for _ in range(20):
        candidate = f"{prefix}{timestamp}_{secrets.randbelow(10000):04d}"
        if conn is None:
            return candidate
        exists = statement_executor(conn).execute(
            select(ServiceOrder.order_id).where(ServiceOrder.batch_id == candidate).limit(1)
        ).first()
        if exists is None:
            return candidate
    return f"{prefix}{timestamp}_{secrets.randbelow(10000):04d}"


def submit(conn, partner_id: UUID, reference: str, key: str, product: str, device: str, *,
           iccid: str | None = None, ntn_payload: dict | None = None,
           correlation_id: str | None = None, batch_id: str | None = None,
           commit: bool = True):
    """
    Submit a new service order or return an existing one if the reference or key matches.

    Returns (order_dict, created_bool).
    
    Idempotency behavior:
    - An existing reference with matching request details returns the existing order
      and binds the supplied key to it.
    - A key reused with a different reference or request raises Conflict.
    - If partner does not exist or is not active, raise UnknownPartner.
    - Set commit=False only when the caller owns the surrounding transaction.
    """
    conn = statement_executor(conn)
    # Verify partner exists and is active
    partner = conn.execute(select(Partner.partner_id).where(
        Partner.partner_id == partner_id, Partner.status == "active",
    )).first()
    
    if not partner:
        raise UnknownPartner(f"Partner {partner_id} does not exist or is not active")
    
    request_digest = _compute_request_digest(product, device, iccid, ntn_payload=ntn_payload)
    imsi = activation_intent(ntn_payload)["imsi"] if ntn_payload is not None else None
    
    order_id = uuid4()
    try:
        # Serialize overlapping references and keys, including newly bound replay keys.
        locks = sorted((f"order-ref:{partner_id}:{reference}", f"order-key:{partner_id}:{key}"))
        if imsi is not None:
            locks.append("activation-identity:" + json.dumps([str(partner_id), device, imsi]))
            locks.append(f"simulator-device:{device}")
            locks.sort()
        for lock in locks:
            conn.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(lock, 0)))).first()

        alias_order = select(OrderIdempotency.order_id).where(
            OrderIdempotency.partner_id == partner_id,
            OrderIdempotency.idempotency_key == key,
        )
        matches = conn.execute(select(*ServiceOrder.__table__.columns).where(
            ServiceOrder.partner_id == partner_id,
            or_(ServiceOrder.partner_order_ref == reference, ServiceOrder.idempotency_key == key,
                ServiceOrder.order_id.in_(alias_order)),
        )).mappings().all()
        if matches:
            if (len(matches) != 1 or matches[0]["partner_order_ref"] != reference
                    or matches[0]["request_digest"] != request_digest):
                raise Conflict("Reference or idempotency key conflicts with an existing order")
            conn.execute(pg_insert(OrderIdempotency).values(
                partner_id=partner_id, idempotency_key=key, order_id=matches[0]["order_id"],
            ).on_conflict_do_nothing())
            if commit:
                conn.commit()
            return dict(matches[0]), False

        if imsi is not None:
            candidates = conn.execute(select(
                ServiceOrder.status, ServiceOrder.service_id, OrderRequest.ntn_payload,
                SimulatorOperation.operation_id.label("simulator_id"),
            ).join(OrderRequest, OrderRequest.order_id == ServiceOrder.order_id).outerjoin(
                ActivationOperation, (ActivationOperation.order_id == ServiceOrder.order_id)
                & (ActivationOperation.operation_kind == "activate"),
            ).outerjoin(
                SimulatorOperation, SimulatorOperation.operation_id == ActivationOperation.operation_id,
            ).where(
                ServiceOrder.partner_id == partner_id, OrderRequest.device_ref == device,
            )).mappings().all()
            for candidate in candidates:
                if candidate["status"] == "failed" and candidate["simulator_id"] is None and candidate["service_id"] is None:
                    continue
                existing = candidate["ntn_payload"]
                if existing is None:
                    raise Conflict("An existing order has no subscription identity; manual review is required")
                try:
                    existing_imsi = activation_intent(existing)["imsi"]
                except (KeyError, IndexError, TypeError, ValueError) as exc:
                    raise Conflict("An existing order has an invalid subscription identity; manual review is required") from exc
                if existing_imsi == imsi:
                    raise Conflict("An activation order already exists for this partner, device and subscription")
            orphan = conn.execute(select(SimulatorOperation.operation_id).outerjoin(
                ActivationOperation, ActivationOperation.operation_id == SimulatorOperation.operation_id,
            ).outerjoin(ServiceOrder, ServiceOrder.order_id == ActivationOperation.order_id).where(
                SimulatorOperation.device_ref == device, ServiceOrder.order_id.is_(None),
                or_(SimulatorOperation.ntn_context["imsi"].astext == imsi,
                    SimulatorOperation.ntn_context["imsi"].astext.is_(None)),
            )).first()
            unlinked = conn.execute(select(ServiceInstance.service_id).outerjoin(
                ServiceOrder, ServiceOrder.service_id == ServiceInstance.service_id,
            ).outerjoin(
                OrderRequest, OrderRequest.order_id == ServiceOrder.order_id,
            ).where(
                ServiceInstance.partner_id == partner_id, ServiceInstance.protected_device_ref == device,
                ServiceInstance.configuration_state.in_(("configured", "parked", "drifted")),
                or_(ServiceOrder.order_id.is_(None), OrderRequest.order_id.is_(None),
                    OrderRequest.device_ref != device),
            )).first()
            if orphan or unlinked:
                raise Conflict("Existing activation or inventory has no linked subscription; manual review is required")

        if batch_id is None:
            batch_id = generate_batch_id("SB", conn)
        order = conn.execute(
            pg_insert(ServiceOrder).values(
                order_id=order_id, partner_id=partner_id, partner_order_ref=reference,
                batch_id=batch_id, idempotency_key=key, request_digest=request_digest, status="accepted",
                correlation_id=correlation_id,
            ).on_conflict_do_nothing().returning(*ServiceOrder.__table__.columns)
        ).mappings().one_or_none()
        if order is None:
            raise RuntimeError("Order conflict occurred outside idempotency locking")

        conn.execute(insert(OrderRequest).values(
            order_id=order_id, product_ref=product, device_ref=device, iccid=iccid, ntn_payload=ntn_payload,
        ))
        conn.execute(insert(ActivationOperation).values(
            order_id=order_id, operation_kind="activate", target_ref=device, status="pending",
        ))
        trace_context = inject_trace_headers(correlation_id)
        conn.execute(insert(OutboxEvent).values(
            order_id=order_id, event_type="order.submitted.v1", routing_key="order.submitted.v1",
            payload={"order_id": str(order_id)}, trace_context=trace_context,
        ))
        record_order_event(conn, order_id, "API", "order.accepted",
                           "Order accepted; request and activation operation stored.")
        record_order_event(conn, order_id, "DATABASE", "outbox.staged",
                           "Submission event staged in the transactional outbox.")
        if commit:
            conn.commit()
        return dict(order), True
    except Exception:
        conn.rollback()
        raise


def get_order(conn, order_id: UUID):
    """Retrieve an order with its request details."""
    conn = statement_executor(conn)
    row = conn.execute(select(*ServiceOrder.__table__.columns).where(
        ServiceOrder.order_id == order_id,
    )).mappings().one_or_none()
    return dict(row) if row is not None else None
