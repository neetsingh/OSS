"""Structured, order-scoped workflow events written by each service."""

import json
import logging
import os
import socket
from datetime import datetime, timezone

from opentelemetry import trace
from sqlalchemy import insert, select

from backend.core.connection_compat import statement_executor
from backend.core.orm import OrderEvent, OrderRequest, ServiceOrder
from backend.core.tracing import enrich_span

logger = logging.getLogger("oss.order_events")
if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(handler)
logger.setLevel(logging.INFO)
logger.propagate = False


def _ntn_characteristics(payload: dict | None) -> dict:
    if not isinstance(payload, dict):
        return {}
    items = payload.get("serviceOrderItem") or []
    if not items:
        return {}
    chars = (items[0].get("service") or {}).get("serviceCharacteristic") or []
    return {item.get("name"): item.get("value") for item in chars if isinstance(item, dict) and item.get("name")}


def record_order_event(conn, order_id, tier: str, code: str, message: str, level: str = "INFO",
                       broker_node: str | None = None) -> None:
    span = trace.get_current_span()
    span_context = span.get_span_context()
    trace_id = f"{span_context.trace_id:032x}" if span_context.is_valid else None
    span_id = f"{span_context.span_id:016x}" if span_context.is_valid else None
    source_service = os.getenv("OTEL_SERVICE_NAME")
    source_instance = socket.gethostname()
    executor = statement_executor(conn)
    details = executor.execute(select(
        ServiceOrder.partner_id, ServiceOrder.batch_id, ServiceOrder.status,
        ServiceOrder.correlation_id, OrderRequest.device_ref, OrderRequest.ntn_payload,
    ).outerjoin(OrderRequest, OrderRequest.order_id == ServiceOrder.order_id).where(
        ServiceOrder.order_id == order_id,
    )).mappings().one_or_none()
    chars = _ntn_characteristics(details["ntn_payload"]) if details else {}
    enrich_span(
        span,
        **{
            "oss.order.id": str(order_id),
            "oss.batch.id": details["batch_id"] if details else None,
            "oss.partner.id": str(details["partner_id"]) if details else None,
            "oss.device.id": details["device_ref"] if details else None,
            "oss.order.state": details["status"] if details else None,
            "oss.correlation_id": details["correlation_id"] if details else None,
            "oss.subscriber.imsi": chars.get("imsi"),
            "oss.subscriber.msisdn": chars.get("msisdn"),
            "oss.subscriber.state": chars.get("subscriberState"),
            "oss.subscriber.imsi_type": chars.get("imsiType"),
            "oss.service.data_mode": chars.get("dataMode"),
            "oss.service.roaming_routes": chars.get("roamingRoutes"),
            "oss.broker.node": broker_node,
        },
    )
    if span.is_recording():
        event_attrs = {
            "tier": tier,
            "code": code,
            "level": level,
            "message": message,
        }
        if details and details["status"] is not None:
            event_attrs["state"] = details["status"]
        if broker_node:
            event_attrs["broker_node"] = broker_node
        span.add_event(code, attributes=event_attrs)
    executor.execute(insert(OrderEvent).values(
        order_id=order_id, tier=tier, level=level, code=code, message=message,
        trace_id=trace_id, source_service=source_service, source_instance=source_instance,
        broker_node=broker_node,
    ))
    logger.log(getattr(logging, level), json.dumps({
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "order_id": str(order_id), "tier": tier, "level": level,
        "code": code, "message": message, "trace_id": trace_id,
        "span_id": span_id, "service": source_service,
        "partner_id": str(details["partner_id"]) if details else None,
        "device_id": details["device_ref"] if details else None,
        "state": details["status"] if details else None,
        "correlation_id": details["correlation_id"] if details else None,
        "error": message if level in ("WARNING", "ERROR", "CRITICAL") else None,
        "source_service": source_service, "source_instance": source_instance, "broker_node": broker_node,
    }))
