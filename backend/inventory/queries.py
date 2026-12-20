"""Read queries used by the inventory API."""

from typing import Any
from uuid import UUID

from sqlalchemy import select
from backend.core.connection_compat import ConnectionLike, statement_executor
from backend.core.orm import ServiceInstance, ServiceOrder


def service_rows(
    conn: ConnectionLike,
    partner_id: UUID | None,
    device: str | None,
    state: str | None,
    allowed_partners: frozenset[UUID] | None = None,
) -> list[dict[str, Any]]:
    """Fetch service inventory using the existing optional filters."""
    query = select(ServiceOrder.batch_id, *ServiceInstance.__table__.columns).outerjoin(
        ServiceOrder, ServiceOrder.service_id == ServiceInstance.service_id,
    )
    if partner_id is not None:
        query = query.where(ServiceInstance.partner_id == partner_id)
    if allowed_partners is not None:
        query = query.where(ServiceInstance.partner_id.in_(allowed_partners))
    if device is not None:
        query = query.where(ServiceInstance.protected_device_ref == device)
    if state is not None:
        query = query.where(ServiceInstance.configuration_state == state)
    query = query.order_by(ServiceInstance.service_id).limit(100)
    return [dict(row) for row in statement_executor(conn).execute(query).mappings()]
