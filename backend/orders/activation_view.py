"""Queries and representation shared with the activation simulator."""

from sqlalchemy import select

from backend.core.orm import ActivationOperation, OrderRequest, ServiceOrder, SimulatorOperation
from backend.orders.ntn import ntn_drift_fields


def activation_records_query():
    return select(
        SimulatorOperation.operation_id, SimulatorOperation.device_ref, SimulatorOperation.product_ref,
        SimulatorOperation.status, SimulatorOperation.completed_at, SimulatorOperation.ntn_context, ActivationOperation.order_id,
        ServiceOrder.partner_id, ServiceOrder.partner_order_ref, OrderRequest.iccid,
    ).outerjoin(ActivationOperation, ActivationOperation.operation_id == SimulatorOperation.operation_id).outerjoin(
        ServiceOrder, ServiceOrder.order_id == ActivationOperation.order_id,
    ).outerjoin(OrderRequest, OrderRequest.order_id == ServiceOrder.order_id)


def activation_record(row):
    context = row["ntn_context"]
    record = {
        "activationRef": row["operation_id"], "orderId": row["order_id"], "partnerId": row["partner_id"],
        "externalId": row["partner_order_ref"], "deviceId": row["device_ref"], "serviceSpec": row["product_ref"],
        "imsi": context.get("imsi") if context else None,
        "iccid": row["iccid"], "state": "PARKED" if context and
        context["subscriberState"] == "PARKED" else "ACTIVE", "activatedAt": row["completed_at"],
    }
    if context:
        record.update(ntn_drift_fields(context))
    return record
