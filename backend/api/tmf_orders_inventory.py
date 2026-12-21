"""Small TMF-inspired order and inventory contracts over the existing workflow."""

from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select

from backend.api.models import Text
from backend.core.auth import AuthContext, get_auth_context, require_partner_scope, require_permission
from backend.core.orm import ActivationOperation, OrderEvent, OrderRequest, ServiceInstance, ServiceOrder
from backend.core.session import api_session as connect
from backend.core.workflow_metrics import bounded_partner_label, orders_received
from backend.orders.service import Conflict, UnknownPartner, submit
from backend.orders.ntn import ActivationIntent

router = APIRouter(dependencies=[Depends(get_auth_context)])
inventory_router = APIRouter(dependencies=[Depends(get_auth_context)])

_batch_id_override: ContextVar[str | None] = ContextVar("order_batch_id_override", default=None)


@contextmanager
def order_batch_scope(batch_id: str):
    """Apply a batch ID to orders created within the current execution context."""
    token = _batch_id_override.set(batch_id)
    try:
        yield
    finally:
        _batch_id_override.reset(token)


class NTNCharacteristic(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Text
    value: Text | list[Text]


class ServiceSpecification(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: Text
    name: Text | None = None


class NTNService(BaseModel):
    model_config = ConfigDict(extra="forbid")
    serviceSpecification: ServiceSpecification
    serviceCharacteristic: list[NTNCharacteristic]

    @model_validator(mode="after")
    def validate_characteristics(self):
        characteristics = {item.name: item.value for item in self.serviceCharacteristic}
        required = {"imsi", "msisdn", "imsiType", "dataMode", "apnName", "allowedRegions", "qosTier",
                    "subscriberState"}
        optional = {"roamingRoutes"}
        if (len(characteristics) != len(self.serviceCharacteristic)
                or not required <= set(characteristics) or set(characteristics) - required - optional):
            raise ValueError("serviceCharacteristic must contain each required NTN characteristic exactly once")
        for name in required - {"allowedRegions"}:
            if not isinstance(characteristics[name], str):
                raise ValueError(f"{name} must be a string")
        imsi = characteristics["imsi"]
        if (not isinstance(imsi, str) or not 5 <= len(imsi) <= 15
                or not imsi.isascii() or not imsi.isdigit()):
            raise ValueError("imsi must contain 5 to 15 ASCII digits")
        msisdn = characteristics["msisdn"]
        msisdn_digits = msisdn[1:] if isinstance(msisdn, str) and msisdn.startswith("+") else msisdn
        if (not isinstance(msisdn_digits, str) or not 7 <= len(msisdn_digits) <= 15
                or not msisdn_digits.isascii() or not msisdn_digits.isdigit() or msisdn_digits.startswith("0")):
            raise ValueError("msisdn must be a valid E.164 number (7 to 15 ASCII digits, optional leading +)")
        regions = characteristics["allowedRegions"]
        if not isinstance(regions, list) or not regions:
            raise ValueError("allowedRegions must be a non-empty array")
        if characteristics["imsiType"] not in ("OSS_LOCAL", "MNO_ROAMING"):
            raise ValueError("imsiType must be OSS_LOCAL or MNO_ROAMING")
        if characteristics["dataMode"] not in ("IP", "NIDD"):
            raise ValueError("dataMode must be IP or NIDD")
        ActivationIntent.model_validate(characteristics)
        return self


class NTNOrderItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: Text
    action: Literal["add"]
    service: NTNService


class TMFOrder(BaseModel):
    model_config = ConfigDict(extra="forbid")
    batchId: str | None = Field(default=None, pattern=r"^(SB|MB)\d{12}_\d{4}$")
    externalId: Text
    partnerId: UUID
    category: Literal["NTN_ACTIVATION"]
    priority: Text | None = None
    serviceOrderItem: list[NTNOrderItem] = Field(min_length=1, max_length=1)
INVENTORY_STATES = {
    "configured": "ACTIVE",
    "parked": "PARKED",
    "terminated": "TERMINATED",
    "failed": "FAILED",
    "drifted": "DRIFTED",
}


def order_result(row):
    result = {
        "batchId": row.get("batch_id"),
        "id": row["order_id"], "orderId": row["order_id"],
        "externalId": row["partner_order_ref"], "partnerId": row["partner_id"],
        "state": {
            "accepted": "acknowledged", "processing": "inProgress", "pending_retry": "inProgress",
            "completed": "completed", "failed": "failed", "manual_review": "held",
        }[row["status"]], "correlationId": row["correlation_id"],
        "createdAt": row["created_at"], "updatedAt": row["updated_at"],
    }
    payload = row["ntn_payload"]
    if payload is None:
        raise RuntimeError("Order is missing its NTN activation intent")
    result.update(category=payload["category"], priority=payload.get("priority"),
                  serviceOrderItem=payload["serviceOrderItem"], simulation=True,
                  simulationScope="ntn-intent-simulation")
    return result


def find_order(conn, order_id):
    return conn.execute(select(
        *ServiceOrder.__table__.columns, OrderRequest.product_ref, OrderRequest.device_ref, OrderRequest.iccid,
        OrderRequest.ntn_payload,
    ).join(OrderRequest, OrderRequest.order_id == ServiceOrder.order_id).where(
        ServiceOrder.order_id == order_id,
    )).mappings().one_or_none()


@router.post("/tmf-api/serviceOrdering/v4/serviceOrder", status_code=202)
def create_service_order(
    request: TMFOrder,
    response: Response,
    correlation_id: Annotated[str, Header(alias="X-Correlation-ID", min_length=1, max_length=200,
                                          pattern=r".*\S.*")],
    idempotency_key: Annotated[str | None, Header(min_length=1, max_length=200, pattern=r".*\S.*")] = None,
    ctx: AuthContext = Depends(require_permission("orders:write")),
):
    require_partner_scope(request.partnerId, ctx)
    item = request.serviceOrderItem[0]
    characteristics = {entry.name: entry.value for entry in item.service.serviceCharacteristic}
    product = item.service.serviceSpecification.id
    device = characteristics["imsi"]
    assert isinstance(device, str)
    ntn_payload = request.model_dump(mode="json", exclude_none=True)
    ntn_payload["serviceOrderItem"][0]["service"]["serviceCharacteristic"].sort(key=lambda entry: entry["name"])
    for characteristic in ntn_payload["serviceOrderItem"][0]["service"]["serviceCharacteristic"]:
        if characteristic["name"] == "roamingRoutes":
            characteristic["value"].sort()
    key = idempotency_key or "tmf:" + hashlib.sha256(
        f"{request.partnerId}\0{request.externalId}".encode()
    ).hexdigest()
    try:
        with connect() as conn:
            order, created = submit(
                conn, request.partnerId, request.externalId, key, product,
                device, ntn_payload=ntn_payload, correlation_id=correlation_id,
                batch_id=_batch_id_override.get() or request.batchId,
                commit=False,
            )
            result = order_result(find_order(conn, order["order_id"]))
    except Conflict as exc:
        raise HTTPException(status_code=409, detail={"code": "ORDER_CONFLICT", "message": str(exc)}) from exc
    except UnknownPartner as exc:
        raise HTTPException(status_code=404, detail={"code": "UNKNOWN_PARTNER", "message": str(exc)}) from exc
    response.headers["X-Correlation-ID"] = result["correlationId"] or correlation_id
    response.headers["X-Order-Created"] = "true" if created else "false"
    orders_received.labels(bounded_partner_label(str(request.partnerId)), str(not created).lower()).inc()
    return result


@router.get("/tmf-api/serviceOrdering/v4/serviceOrder/{order_id}")
def get_tmf_order(order_id: UUID, ctx: AuthContext = Depends(get_auth_context)):
    with connect() as conn:
        row = find_order(conn, order_id)
        if row is None or (not ctx.is_admin and row["partner_id"] not in ctx.partner_ids):
            raise HTTPException(status_code=404, detail={"code": "ORDER_NOT_FOUND"})
        return order_result(row)


def inventory_result(row):
    reconciled = bool(row.get("reconciled"))
    return {
        "batchId": row.get("batch_id"),
        "id": row["service_id"], "partnerId": row["partner_id"], "deviceId": row["protected_device_ref"],
        "state": INVENTORY_STATES.get(row["configuration_state"], row["configuration_state"].upper()),
        "serviceSpec": row["product_ref"],
        "orderId": row["order_id"], "externalId": row["partner_order_ref"],
        "activationRef": row["operation_id"], "updatedAt": row["updated_at"],
        "reconciled": reconciled,
        "driftType": "MISSING_IN_INVENTORY" if reconciled else None,
    }


def inventory_query():
    reconciled = (
        select(OrderEvent.event_id)
        .where(OrderEvent.order_id == ServiceOrder.order_id, OrderEvent.code == "reconciliation.fixed")
        .exists()
        .label("reconciled")
    )
    return select(
        ServiceOrder.batch_id,
        *ServiceInstance.__table__.columns, ServiceOrder.order_id, ServiceOrder.partner_order_ref,
        ActivationOperation.operation_id,
        reconciled,
    ).outerjoin(ServiceOrder, ServiceOrder.service_id == ServiceInstance.service_id).outerjoin(
        ActivationOperation, (ActivationOperation.order_id == ServiceOrder.order_id)
        & (ActivationOperation.operation_kind == "activate"),
    )


@inventory_router.get("/tmf-api/serviceInventory/v4/service")
def list_tmf_inventory(
    deviceId: str | None = None,
    partnerId: UUID | None = None,
    state: Literal["ACTIVE", "PARKED", "TERMINATED", "FAILED", "DRIFTED"] | None = None,
    ctx: AuthContext = Depends(get_auth_context),
):
    query = inventory_query()
    if not ctx.is_admin:
        query = query.where(ServiceInstance.partner_id.in_(ctx.partner_ids))
    if deviceId is not None:
        query = query.where(ServiceInstance.protected_device_ref == deviceId)
    if partnerId is not None:
        require_partner_scope(partnerId, ctx)
        query = query.where(ServiceInstance.partner_id == partnerId)
    if state is not None:
        query = query.where(ServiceInstance.configuration_state == next(
            name for name, value in INVENTORY_STATES.items() if value == state
        ))
    with connect() as conn:
        return [inventory_result(row) for row in conn.execute(
            query.order_by(ServiceInstance.service_id)
        ).mappings()]


@inventory_router.get("/tmf-api/serviceInventory/v4/service/{service_id}")
def get_tmf_inventory(service_id: UUID, ctx: AuthContext = Depends(get_auth_context)):
    with connect() as conn:
        row = conn.execute(inventory_query().where(ServiceInstance.service_id == service_id)).mappings().one_or_none()
        if row is None or (not ctx.is_admin and row["partner_id"] not in ctx.partner_ids):
            raise HTTPException(status_code=404, detail={"code": "SERVICE_NOT_FOUND"})
        return inventory_result(row)
