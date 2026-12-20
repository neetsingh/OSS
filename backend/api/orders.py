"""HTTP endpoints for the main application."""

import csv
import io
import logging
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import select

from backend.api.pagination import paginate, validate_cursor
from backend.core.auth import AuthContext, get_auth_context, require_partner_scope, require_permission
from backend.core.orm import ServiceOrder
from backend.core.session import api_session as connect
from backend.orders import queries

logger = logging.getLogger("backend.main")
router = APIRouter()


STATUS_GROUPS: dict[str, tuple[str, ...]] = {
    "completed": ("completed", "active", "in_sync"),
    "pending": ("pending", "accepted", "processing", "inProgress", "acknowledged"),
    "retrying": ("pending_retry", "retrying", "held", "manual_review", "partial", "drifted", "parked"),
    "error": ("failed", "dlq", "rejected", "error"),
}


@router.get("/service-orders")
def list_orders(
    limit: Annotated[int, Query(ge=1, le=500)] = 20,
    partner_id: UUID | None = None,
    batch_id: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
    status: str | None = None,
    before_created_at: datetime | None = None,
    before_order_id: UUID | None = None,
    ctx: AuthContext = Depends(get_auth_context),
):
    """List orders, including orders without a service, newest first."""
    validate_cursor(before_created_at, before_order_id, label="Cursor")
    if partner_id is not None:
        require_partner_scope(partner_id, ctx)
    normalized_batch_id = batch_id.strip() if batch_id and batch_id.strip() else None
    statuses: tuple[str, ...] | None = None
    if status:
        key = status.strip().lower()
        if key in STATUS_GROUPS:
            statuses = STATUS_GROUPS[key]
        else:
            parsed = tuple(part.strip() for part in status.split(",") if part.strip())
            if parsed:
                statuses = parsed
    with connect() as conn:
        rows = queries.list_order_rows(
            conn, partner_id, before_created_at, before_order_id, limit,
            None if ctx.is_admin else ctx.partner_ids,
            statuses=statuses,
            batch_id=normalized_batch_id,
        )
    orders, next_cursor = paginate(rows, limit, timestamp_key="created_at", id_key="order_id")
    return {"orders": orders, "next_cursor": next_cursor}


CSV_COLUMNS = (
    "batch_id", "order_id", "client_order_reference", "partner", "partner_id", "status", "category",
    "specification_id", "specification_name", "service_id", "device_ref",
    "imsi", "msisdn", "imsi_type", "requested_state", "data_mode", "apn",
    "allowed_regions", "qos_tier", "priority", "roaming_routes",
    "configuration_state", "connectivity_state", "created_at", "updated_at",
)


def _csv_cell(value: Any) -> str:
    if value is None:
        return ""
    text = value.isoformat() if isinstance(value, datetime) else str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def _ntn_characteristic(payload: dict[str, Any] | None, name: str) -> str:
    if not payload:
        return ""
    items = payload.get("serviceOrderItem") or []
    if not items:
        return ""
    chars = (items[0].get("service") or {}).get("serviceCharacteristic") or []
    for item in chars:
        if item.get("name") == name:
            value = item.get("value")
            if isinstance(value, list):
                return ", ".join(str(v) for v in value)
            return "" if value is None else str(value)
    return ""


def build_order_history_csv(rows: list[dict[str, Any]]) -> str:
    """Serialize order history rows to RFC 4180 CSV with formula-injection protection."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(CSV_COLUMNS)
    for row in rows:
        payload = row.get("ntn_payload") if isinstance(row.get("ntn_payload"), dict) else None
        spec_name = ""
        if payload:
            items = payload.get("serviceOrderItem") or []
            if items:
                spec_name = ((items[0].get("service") or {}).get("serviceSpecification") or {}).get("name") or ""
        values = (
            row.get("batch_id"), row.get("order_id"), row.get("partner_order_ref"),
            row.get("external_partner_id"), row.get("partner_id"),
            row.get("status"), payload.get("category") if payload else "",
            row.get("product_ref"), spec_name, row.get("service_id"), row.get("device_ref"),
            _ntn_characteristic(payload, "imsi"), _ntn_characteristic(payload, "msisdn"),
            _ntn_characteristic(payload, "imsiType"), _ntn_characteristic(payload, "subscriberState"),
            _ntn_characteristic(payload, "dataMode"), _ntn_characteristic(payload, "apnName"),
            _ntn_characteristic(payload, "allowedRegions"), _ntn_characteristic(payload, "qosTier"),
            payload.get("priority") if payload else "", _ntn_characteristic(payload, "roamingRoutes"),
            row.get("configuration_state"), row.get("connection_verification_state"),
            row.get("created_at"), row.get("updated_at"),
        )
        writer.writerow([_csv_cell(v) for v in values])
    return buf.getvalue()


@router.get("/service-orders/export")
def export_orders_csv(
    start_at: datetime,
    end_at: datetime,
    partner_id: UUID | None = None,
    ctx: AuthContext = Depends(require_permission("orders:export")),
):
    """Export order history within an inclusive timezone-aware time range as CSV."""
    if start_at.utcoffset() is None or end_at.utcoffset() is None:
        raise HTTPException(status_code=422, detail="Start and end timestamps must include a timezone.")
    if start_at > end_at:
        raise HTTPException(status_code=422, detail="Start time must be before or equal to end time.")
    if partner_id is not None:
        require_partner_scope(partner_id, ctx)
    with connect() as conn:
        rows = queries.export_order_rows(
            conn, start_at, end_at, partner_id,
            None if ctx.is_admin else ctx.partner_ids,
        )
    filename = f"order-history-{start_at.strftime('%Y-%m-%d')}-to-{end_at.strftime('%Y-%m-%d')}.csv"
    return Response(
        content=build_order_history_csv(rows),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/service-orders/{order_id}")
def get_order_detail(order_id: UUID, ctx: AuthContext = Depends(get_auth_context)):
    """
    Get order details by order ID.
    
    Args:
        order_id: Order ID to retrieve
    
    Returns:
        Order details
    
    Raises:
        HTTPException: 404 if order not found
    """
    try:
        from backend.orders.service import get_order
        
        with connect() as conn:
            order = get_order(conn, order_id)
        
        if not order or (not ctx.is_admin and order["partner_id"] not in ctx.partner_ids):
            raise HTTPException(status_code=404, detail="Order not found.")
        
        return order
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"Order retrieval failed: {exc}")
        raise HTTPException(status_code=500, detail="Internal server error") from exc


@router.get("/service-orders/{order_id}/events")
def get_order_events(order_id: UUID, ctx: AuthContext = Depends(get_auth_context)):
    with connect() as conn:
        query = select(ServiceOrder.order_id).where(ServiceOrder.order_id == order_id)
        if not ctx.is_admin:
            query = query.where(ServiceOrder.partner_id.in_(ctx.partner_ids))
        if conn.execute(query).scalar_one_or_none() is None:
            raise HTTPException(status_code=404, detail="Order not found.")
        return queries.order_event_rows(conn, order_id)


@router.get("/partners")
def active_partners(ctx: AuthContext = Depends(get_auth_context)):
    with connect() as conn:
        return queries.active_partner_rows(conn, None if ctx.is_admin else ctx.partner_ids)


@router.get("/activation-metadata")
def activation_metadata(ctx: AuthContext = Depends(get_auth_context)):
    """Return active advisory reference values for activation orders."""
    with connect() as conn:
        return queries.activation_metadata_rows(conn)

