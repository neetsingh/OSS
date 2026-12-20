"""Read queries used by the order API."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import and_, func, select, tuple_
from backend.core.connection_compat import ConnectionLike, statement_executor
from backend.core.orm import (
    ActivationMetadataValue, ActivationSpecificationDefault, OrderEvent, OrderRequest,
    Partner, ServiceInstance, ServiceOrder,
)


def _order_rows_base_query():
    return select(
        ServiceOrder.batch_id, ServiceOrder.order_id, ServiceOrder.partner_id, Partner.external_partner_id,
        ServiceOrder.partner_order_ref, ServiceOrder.status, ServiceOrder.service_id,
        ServiceOrder.created_at, ServiceOrder.updated_at,
        func.coalesce(OrderRequest.product_ref, ServiceInstance.product_ref).label("product_ref"),
        func.coalesce(OrderRequest.device_ref, ServiceInstance.protected_device_ref).label("device_ref"),
        OrderRequest.ntn_payload,
        ServiceInstance.configuration_state, ServiceInstance.connection_verification_state,
    ).join(Partner, Partner.partner_id == ServiceOrder.partner_id).outerjoin(
        OrderRequest, OrderRequest.order_id == ServiceOrder.order_id
    ).outerjoin(ServiceInstance, ServiceInstance.service_id == ServiceOrder.service_id)


def list_order_rows(
    conn: ConnectionLike,
    partner_id: UUID | None,
    before_created_at: datetime | None,
    before_order_id: UUID | None,
    limit: int,
    allowed_partners: frozenset[UUID] | None = None,
    statuses: tuple[str, ...] | None = None,
    batch_id: str | None = None,
) -> list[dict[str, Any]]:
    """Fetch one extra row for cursor pagination."""
    query = _order_rows_base_query()
    if partner_id is not None:
        query = query.where(ServiceOrder.partner_id == partner_id)
    if batch_id is not None:
        query = query.where(ServiceOrder.batch_id == batch_id)
    if allowed_partners is not None:
        query = query.where(ServiceOrder.partner_id.in_(allowed_partners))
    if statuses:
        query = query.where(ServiceOrder.status.in_(statuses))
    if before_created_at is not None:
        query = query.where(tuple_(ServiceOrder.created_at, ServiceOrder.order_id) <
                            tuple_(before_created_at, before_order_id))
    query = query.order_by(ServiceOrder.created_at.desc(), ServiceOrder.order_id.desc()).limit(limit + 1)
    return [dict(row) for row in statement_executor(conn).execute(query).mappings()]


def export_order_rows(
    conn: ConnectionLike,
    start_at: datetime,
    end_at: datetime,
    partner_id: UUID | None = None,
    allowed_partners: frozenset[UUID] | None = None,
    limit: int = 10000,
) -> list[dict[str, Any]]:
    """Fetch orders created within an inclusive time range for CSV export."""
    query = _order_rows_base_query().where(
        ServiceOrder.created_at >= start_at,
        ServiceOrder.created_at <= end_at,
    )
    if partner_id is not None:
        query = query.where(ServiceOrder.partner_id == partner_id)
    if allowed_partners is not None:
        query = query.where(ServiceOrder.partner_id.in_(allowed_partners))
    query = query.order_by(ServiceOrder.created_at.desc(), ServiceOrder.order_id.desc()).limit(limit)
    return [dict(row) for row in statement_executor(conn).execute(query).mappings()]


def order_exists(conn: ConnectionLike, order_id: UUID) -> bool:
    """Check whether an order exists."""
    return statement_executor(conn).execute(
        select(ServiceOrder.order_id).where(ServiceOrder.order_id == order_id)
    ).first() is not None


def order_event_rows(conn: ConnectionLike, order_id: UUID) -> list[dict[str, Any]]:
    """Fetch the most recent order events in chronological order."""
    recent = select(
        OrderEvent.event_id, OrderEvent.occurred_at, OrderEvent.tier, OrderEvent.level,
        OrderEvent.code, OrderEvent.message, OrderEvent.trace_id, OrderEvent.source_service,
        OrderEvent.source_instance, OrderEvent.broker_node,
    ).where(OrderEvent.order_id == order_id).order_by(
        OrderEvent.occurred_at.desc(), OrderEvent.event_id.desc(),
    ).limit(500).subquery()
    return [dict(row) for row in statement_executor(conn).execute(
        select(recent).order_by(recent.c.occurred_at, recent.c.event_id)
    ).mappings()]


def active_partner_rows(conn: ConnectionLike, allowed_partners: frozenset[UUID] | None = None) -> list[dict[str, Any]]:
    """Fetch active partners."""
    query = select(Partner.partner_id, Partner.external_partner_id, Partner.status).where(
        Partner.status == "active",
    )
    if allowed_partners is not None:
        query = query.where(Partner.partner_id.in_(allowed_partners))
    query = query.order_by(Partner.external_partner_id).limit(100)
    return [dict(row) for row in statement_executor(conn).execute(query).mappings()]


def activation_metadata_rows(conn: ConnectionLike) -> list[dict[str, Any]]:
    query = select(
        ActivationMetadataValue.type_key, ActivationMetadataValue.code,
        ActivationMetadataValue.label, ActivationMetadataValue.is_illustrative, ActivationMetadataValue.description,
    ).where(ActivationMetadataValue.is_active.is_(True)).order_by(
        ActivationMetadataValue.type_key, ActivationMetadataValue.sort_order, ActivationMetadataValue.code,
    )
    values = [dict(row) for row in statement_executor(conn).execute(query).mappings()]
    specifications = {
        value["code"]: value for value in values if value["type_key"] == "serviceSpecification"
    }
    defaults = select(
        ActivationSpecificationDefault.specification_code,
        ActivationSpecificationDefault.characteristic_type,
        ActivationSpecificationDefault.value_code,
    ).join(ActivationMetadataValue, and_(
        ActivationMetadataValue.type_key == ActivationSpecificationDefault.characteristic_type,
        ActivationMetadataValue.code == ActivationSpecificationDefault.value_code,
    )).where(ActivationMetadataValue.is_active.is_(True))
    for row in statement_executor(conn).execute(defaults).mappings():
        specification = specifications.get(row["specification_code"])
        if specification is not None:
            specification.setdefault("defaults", {})[row["characteristic_type"]] = row["value_code"]
    return values
