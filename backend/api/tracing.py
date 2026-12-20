"""Operator-controlled trace access and collection settings."""

from datetime import datetime, timedelta, timezone
import re
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select, update

from backend.core.auth import AuthContext, get_auth_context, require_permission
from backend.core.orm import OrderEvent, ServiceOrder, TraceCollectionSettings, TraceSpan
from backend.core.session import api_session as connect

router = APIRouter(prefix="/tracing", tags=["tracing"])
_PATH_PARAMETER = re.compile(r"\{[a-zA-Z_][a-zA-Z0-9_]*(?::[a-zA-Z_][a-zA-Z0-9_]*)?\}")


def _http_route_and_path(span: dict) -> tuple[str, str] | None:
    attributes = {}
    for attribute in span.get("attributes", []):
        value = attribute.get("value", {})
        attributes[attribute.get("key")] = value.get("string_value", value.get("stringValue"))
    route = attributes.get("http.route")
    method = attributes.get("http.request.method") or attributes.get("http.method")
    if not isinstance(route, str) or not isinstance(method, str) or not _PATH_PARAMETER.search(route):
        return None

    pattern = []
    position = 0
    for match in _PATH_PARAMETER.finditer(route):
        pattern.append(re.escape(route[position:match.start()]))
        pattern.append(".*" if match.group().endswith(":path}") else "[^/]+")
        position = match.end()
    pattern.append(re.escape(route[position:]))
    for key in ("url.path", "http.target", "url.full", "http.url"):
        target = attributes.get(key)
        if not isinstance(target, str):
            continue
        try:
            path = urlsplit(target).path
        except ValueError:
            continue
        if path.startswith("/") and not _PATH_PARAMETER.search(path) and re.fullmatch("".join(pattern), path):
            return f"{method} {route}", f"{method} {path}"
    return None


def _with_display_names(spans: list[dict]) -> list[dict]:
    by_id = {span.get("span_id"): span for span in spans if span.get("span_id")}
    route_paths = {span_id: _http_route_and_path(span) for span_id, span in by_id.items()}
    result = []
    for span in spans:
        name = span.get("name", "")
        current = span
        visited = set()
        while isinstance(name, str) and _PATH_PARAMETER.search(name):
            span_id = current.get("span_id")
            if not span_id or span_id in visited:
                break
            visited.add(span_id)
            route_path = route_paths.get(span_id)
            if route_path is not None:
                template, resolved = route_path
                if name in (template, f"{template} http send", f"{template} http receive"):
                    span = {**span, "display_name": resolved + name[len(template):]}
                    break
            parent_id = current.get("parent_span_id")
            if parent_id not in by_id:
                break
            current = by_id[parent_id]
        result.append(span)
    return result


class CollectionSetting(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


@router.get("/config")
def get_trace_config():
    with connect() as conn:
        row = conn.execute(select(TraceCollectionSettings.enabled, TraceCollectionSettings.updated_at).where(
            TraceCollectionSettings.singleton.is_(True)
        )).mappings().one()
    return dict(row)


@router.put("/config", dependencies=[Depends(require_permission("traces:manage"))])
def set_trace_config(setting: CollectionSetting):
    with connect() as conn:
        row = conn.execute(update(TraceCollectionSettings).where(
            TraceCollectionSettings.singleton.is_(True)
        ).values(enabled=setting.enabled, updated_at=func.now()).returning(
            TraceCollectionSettings.enabled, TraceCollectionSettings.updated_at,
        )).mappings().one()
    return dict(row)


@router.get("/traces/{trace_id}")
def get_trace(
    trace_id: str = Path(pattern=r"^[0-9a-f]{32}$"),
    ctx: AuthContext = Depends(get_auth_context),
):
    with connect() as conn:
        if not ctx.is_admin:
            allowed = conn.execute(
                select(OrderEvent.event_id)
                .join(ServiceOrder, ServiceOrder.order_id == OrderEvent.order_id)
                .where(
                    OrderEvent.trace_id == trace_id,
                    ServiceOrder.partner_id.in_(ctx.partner_ids),
                )
                .limit(1)
            ).first()
            if allowed is None:
                raise HTTPException(status_code=404, detail="Trace is not available or has expired.")
        spans = list(conn.execute(select(TraceSpan.span).where(
            TraceSpan.trace_id == trace_id,
            TraceSpan.captured_at >= datetime.now(timezone.utc) - timedelta(days=7),
        )).scalars())
    if not spans:
        raise HTTPException(status_code=404, detail="Trace is not available or has expired.")
    return {"trace_id": trace_id, "spans": _with_display_names(spans)}


@router.get("/orders/{order_id}")
def get_order_traces(order_id: UUID, ctx: AuthContext = Depends(get_auth_context)):
    with connect() as conn:
        order_query = select(ServiceOrder.order_id).where(ServiceOrder.order_id == order_id)
        if not ctx.is_admin:
            order_query = order_query.where(ServiceOrder.partner_id.in_(ctx.partner_ids))
        if conn.execute(order_query).scalar_one_or_none() is None:
            raise HTTPException(status_code=404, detail="Order not found.")
        ids = list(conn.execute(select(OrderEvent.trace_id).where(
            OrderEvent.order_id == order_id, OrderEvent.trace_id.is_not(None),
        ).distinct()).scalars())
        rows = conn.execute(select(TraceSpan.trace_id, TraceSpan.span).where(
            TraceSpan.trace_id.in_(ids),
            TraceSpan.captured_at >= datetime.now(timezone.utc) - timedelta(days=7),
        )).mappings()
        groups = {}
        for row in rows:
            groups.setdefault(row["trace_id"], []).append(row["span"])
    return {"order_id": str(order_id), "traces": [
        {"trace_id": trace_id, "spans": _with_display_names(groups.get(trace_id, []))} for trace_id in ids
    ]}
