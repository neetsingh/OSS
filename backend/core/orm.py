"""SQLAlchemy mappings for the existing order workflow schema.

The database migrations remain authoritative; these mappings do not create or
modify the production schema.
"""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import BigInteger, Boolean, DateTime, FetchedValue, Integer, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Base for mappings of existing tables."""


class Role(Base):
    __tablename__ = "role"
    __table_args__ = {"schema": "oss"}

    role_key: Mapped[str] = mapped_column(Text, primary_key=True)
    label: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)


class Permission(Base):
    __tablename__ = "permission"
    __table_args__ = {"schema": "oss"}

    permission_key: Mapped[str] = mapped_column(Text, primary_key=True)
    label: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)


class RolePermission(Base):
    __tablename__ = "role_permission"
    __table_args__ = {"schema": "oss"}

    role_key: Mapped[str] = mapped_column(Text, primary_key=True)
    permission_key: Mapped[str] = mapped_column(Text, primary_key=True)


class Partner(Base):
    __tablename__ = "partner"
    __table_args__ = {"schema": "oss"}

    partner_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    external_partner_id: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)


class ActivationMetadataValue(Base):
    __tablename__ = "activation_metadata_value"
    __table_args__ = {"schema": "oss"}

    type_key: Mapped[str] = mapped_column(Text, primary_key=True)
    code: Mapped[str] = mapped_column(Text, primary_key=True)
    label: Mapped[str] = mapped_column(Text)
    sort_order: Mapped[int] = mapped_column(Integer)
    is_active: Mapped[bool] = mapped_column(Boolean)
    is_illustrative: Mapped[bool] = mapped_column(Boolean)
    description: Mapped[str | None] = mapped_column(Text)


class ActivationSpecificationDefault(Base):
    __tablename__ = "activation_specification_default"
    __table_args__ = {"schema": "oss"}

    specification_type: Mapped[str] = mapped_column(Text)
    specification_code: Mapped[str] = mapped_column(Text, primary_key=True)
    characteristic_type: Mapped[str] = mapped_column(Text, primary_key=True)
    value_code: Mapped[str] = mapped_column(Text)
    is_illustrative: Mapped[bool] = mapped_column(Boolean)


class ServiceInstance(Base):
    __tablename__ = "service_instance"
    __table_args__ = {"schema": "oss"}

    service_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, server_default=FetchedValue())
    partner_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True))
    product_ref: Mapped[str] = mapped_column(Text)
    protected_device_ref: Mapped[str] = mapped_column(Text)
    configuration_state: Mapped[str] = mapped_column(Text)
    connection_verification_state: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=FetchedValue())


class ServiceOrder(Base):
    __tablename__ = "service_order"
    __table_args__ = {"schema": "oss"}

    batch_id: Mapped[str | None] = mapped_column(Text)
    order_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    partner_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True))
    partner_order_ref: Mapped[str] = mapped_column(Text)
    idempotency_key: Mapped[str] = mapped_column(Text)
    request_digest: Mapped[str] = mapped_column(Text)
    service_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    status: Mapped[str] = mapped_column(Text)
    correlation_id: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class OrderRequest(Base):
    __tablename__ = "order_request"
    __table_args__ = {"schema": "oss"}

    order_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    product_ref: Mapped[str] = mapped_column(Text)
    device_ref: Mapped[str] = mapped_column(Text)
    iccid: Mapped[str | None] = mapped_column(Text)
    ntn_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class OrderIdempotency(Base):
    __tablename__ = "order_idempotency"
    __table_args__ = {"schema": "oss"}

    partner_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(Text, primary_key=True)
    order_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True))


class ActivationOperation(Base):
    __tablename__ = "activation_operation"
    __table_args__ = {"schema": "oss"}

    operation_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, server_default=FetchedValue())
    order_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True))
    operation_kind: Mapped[str] = mapped_column(Text)
    target_ref: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    attempt_count: Mapped[int] = mapped_column(Integer)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class OutboxEvent(Base):
    __tablename__ = "outbox_event"
    __table_args__ = {"schema": "oss"}

    event_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, server_default=FetchedValue())
    order_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    event_type: Mapped[str] = mapped_column(Text)
    routing_key: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    trace_context: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempt_count: Mapped[int] = mapped_column(Integer)
    last_error: Mapped[str | None] = mapped_column(Text)


class OrderEvent(Base):
    __tablename__ = "order_event"
    __table_args__ = {"schema": "oss"}

    event_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    order_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    tier: Mapped[str] = mapped_column(Text)
    level: Mapped[str] = mapped_column(Text)
    code: Mapped[str] = mapped_column(Text)
    message: Mapped[str] = mapped_column(Text)
    trace_id: Mapped[str | None] = mapped_column(Text)
    source_service: Mapped[str | None] = mapped_column(Text)
    source_instance: Mapped[str | None] = mapped_column(Text)
    broker_node: Mapped[str | None] = mapped_column(Text)


class SimulatorOperation(Base):
    __tablename__ = "simulator_operation"
    __table_args__ = {"schema": "oss"}

    operation_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    product_ref: Mapped[str] = mapped_column(Text)
    device_ref: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    ntn_context: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ReconciliationRun(Base):
    __tablename__ = "reconciliation_run"
    __table_args__ = {"schema": "oss"}

    run_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, server_default=FetchedValue())
    source: Mapped[str] = mapped_column(Text)
    mode: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=FetchedValue())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    counts: Mapped[dict[str, int] | None] = mapped_column(JSONB)
    remaining_counts: Mapped[dict[str, int] | None] = mapped_column(JSONB)
    fix_count: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)


class ReconciliationSnapshot(Base):
    __tablename__ = "reconciliation_snapshot"
    __table_args__ = {"schema": "oss"}

    snapshot_hash: Mapped[str] = mapped_column(Text, primary_key=True)
    devices: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)


class ReconciliationEvidence(Base):
    __tablename__ = "reconciliation_evidence"
    __table_args__ = {"schema": "oss"}

    run_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=FetchedValue())
    snapshot_hash: Mapped[str] = mapped_column(Text)
    remaining: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)


class ReconciliationAction(Base):
    __tablename__ = "reconciliation_action"
    __table_args__ = {"schema": "oss"}

    run_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    device_id: Mapped[str] = mapped_column(Text, primary_key=True)
    action: Mapped[dict[str, Any]] = mapped_column(JSONB)


class TraceCollectionSettings(Base):
    __tablename__ = "trace_collection_settings"
    __table_args__ = {"schema": "oss"}

    singleton: Mapped[bool] = mapped_column(Boolean, primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class TraceSpan(Base):
    __tablename__ = "trace_span"
    __table_args__ = {"schema": "oss"}

    trace_id: Mapped[str] = mapped_column(Text, primary_key=True)
    span_id: Mapped[str] = mapped_column(Text, primary_key=True)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=FetchedValue())
    span: Mapped[dict[str, Any]] = mapped_column(JSONB)
