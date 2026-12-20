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

logger = logging.getLogger("oss.order_events")
if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(handler)
logger.setLevel(logging.INFO)
logger.propagate = False


def record_order_event(conn, order_id, tier: str, code: str, message: str, level: str = "INFO",
                       broker_node: str | None = None) -> None:
    span_context = trace.get_current_span().get_span_context()
    trace_id = f"{span_context.trace_id:032x}" if span_context.is_valid else None
    span_id = f"{span_context.span_id:016x}" if span_context.is_valid else None
    source_service = os.getenv("OTEL_SERVICE_NAME")
    source_instance = socket.gethostname()
    executor = statement_executor(conn)
    details = executor.execute(select(
        ServiceOrder.partner_id, ServiceOrder.status, ServiceOrder.correlation_id, OrderRequest.device_ref,
    ).outerjoin(OrderRequest, OrderRequest.order_id == ServiceOrder.order_id).where(
        ServiceOrder.order_id == order_id,
    )).mappings().one_or_none()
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
