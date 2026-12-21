"""Excel import for simulated NTN activation orders."""

from datetime import datetime, timezone
from io import BytesIO
import secrets
from typing import Annotated
from uuid import UUID, uuid4
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile, ZipFile

from defusedxml.common import DefusedXmlException
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from opentelemetry import trace
from opentelemetry.context import Context
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from openpyxl.utils.exceptions import InvalidFileException
from pydantic import ValidationError
from sqlalchemy import select

from backend.api.tmf_orders_inventory import TMFOrder, create_service_order, order_batch_scope
from backend.core.auth import AuthContext, get_auth_context, require_partner_scope, require_permission
from backend.core.orm import Partner
from backend.core.session import api_session as connect
from backend.orders.service import generate_batch_id

router = APIRouter(prefix="/activation-orders/bulk", tags=["activation-orders"])
CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_ROWS = 500
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_EXPANDED_BYTES = 16 * 1024 * 1024
HEADERS = (
    "Partner ID", "Client order reference", "Service specification ID", "Service specification name",
    "IMSI", "MSISDN", "IMSI type", "Subscriber state", "Data mode", "APN name",
    "Allowed regions", "QoS tier", "Priority", "Roaming routes",
)


def _build_template_workbook() -> Workbook:
    workbook = Workbook()
    sheet = workbook["Sheet"]
    sheet.title = "Orders"
    sheet.append(HEADERS)
    sheet.freeze_panes = "A2"
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for column in range(1, len(HEADERS) + 1):
        sheet.column_dimensions[get_column_letter(column)].width = 23
    for row in sheet.iter_rows(min_row=2, max_row=MAX_ROWS + 1, max_col=len(HEADERS)):
        for cell in row:
            cell.number_format = "@"
    instructions = workbook.create_sheet("Instructions")
    for line in (
        "Fill the Orders sheet, one activation order per row; do not change the headers.",
        "Maximum 500 orders. Only .xlsx files are accepted.",
        "Partner ID is the partner UUID shown on the order form.",
        "Client order reference must be supplied and unique per partner. Keep it unchanged when retrying.",
        "Enter IMSI and MSISDN as text to preserve leading zeroes; numeric or formula cells are rejected.",
        "IMSI: 5-15 digits. MSISDN: E.164 (7-15 digits, optional leading +).",
        "IMSI type: OSS_LOCAL or MNO_ROAMING. Subscriber state: ACTIVE or PARKED.",
        "Data mode: IP or NIDD. Separate allowed regions with commas, e.g. US,CA.",
        "For MNO_ROAMING, enter distinct roaming routes separated by commas — 4G/NB-IoT NTN: S6a,S8,SGd,S6c,T6a,T6b; 5G NR-NTN: N8,N12,N13,N9,N20,N21,N29,N33.",
        "Leave roaming routes blank for OSS_LOCAL. Specification name is optional.",
        "All other columns are required. No orders are created until the file is imported.",
        "Valid rows are submitted independently; rejected rows include a reason.",
    ):
        instructions.append([line])
    instructions.column_dimensions["A"].width = 110
    return workbook


def _workbook_response(workbook: Workbook, filename: str) -> Response:
    stream = BytesIO()
    workbook.save(stream)
    workbook.close()
    return Response(content=stream.getvalue(), media_type=CONTENT_TYPE, headers={
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Cache-Control": "no-store",
    })


_SAMPLE_PROFILES = (
    ("NTN_IoT_Connectivity_CFS", "NTN IoT Connectivity", "OSS_LOCAL", "ACTIVE", "NIDD", "oss.iot.nidd", "US,CA", "STANDARD", "2", ""),
    ("NTN_IoT_IP_CFS", "NTN IoT IP Connectivity", "OSS_LOCAL", "ACTIVE", "IP", "oss.iot.ip", "CA,IN", "PRIORITY", "2", ""),
    ("NTN_D2D_Connectivity_CFS", "NTN D2D Connectivity", "OSS_LOCAL", "ACTIVE", "IP", "oss.d2d.ip", "US,CA,IN", "PRIORITY", "1", ""),
    ("NTN_Roaming_Connectivity_CFS", "NTN Roaming Connectivity", "MNO_ROAMING", "ACTIVE", "IP", "oss.roaming.ip", "US,CA", "PREMIUM", "2", "S6a,S8,SGd"),
    ("NTN_5G_NR_Roaming_CFS", "NTN 5G NR Roaming Connectivity", "MNO_ROAMING", "ACTIVE", "NIDD", "oss.iot.nidd", "US,EU", "PRIORITY", "1", "N8,N12,N13,N9,N20,N21"),
)


def _resolve_sample_partner_id(partner_id: UUID | None, ctx: AuthContext) -> str:
    if partner_id is not None:
        require_partner_scope(partner_id, ctx)
        return str(partner_id)
    with connect() as conn:
        query = select(Partner.partner_id).where(Partner.status == "active").order_by(Partner.external_partner_id).limit(1)
        if not ctx.is_admin:
            query = query.where(Partner.partner_id.in_(ctx.partner_ids))
        resolved = conn.execute(query).scalar_one_or_none()
    if resolved is None:
        raise HTTPException(status_code=404, detail="No active partner available for sample generation.")
    return str(resolved)


@router.get("/template")
def download_bulk_order_template(_ctx: AuthContext = Depends(require_permission("bulk:template"))):
    return _workbook_response(_build_template_workbook(), "activation-orders-template.xlsx")


@router.get("/sample")
def download_bulk_order_sample(
    count: Annotated[int, Query(ge=1, le=MAX_ROWS)] = 10,
    partner_id: UUID | None = None,
    ctx: AuthContext = Depends(require_permission("bulk:template")),
):
    resolved_partner = _resolve_sample_partner_id(partner_id, ctx)
    with connect() as conn:
        batch_id = generate_batch_id("MB", conn)
    workbook = _build_template_workbook()
    sheet = workbook["Orders"]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    imsi_prefix = f"{900000 + secrets.randbelow(99999):06d}"
    msisdn_prefix = f"{10000 + secrets.randbelow(89999):05d}"
    for index in range(1, count + 1):
        spec_id, spec_name, imsi_type, sub_state, data_mode, apn, regions, qos, priority, routes = (
            _SAMPLE_PROFILES[(index - 1) % len(_SAMPLE_PROFILES)]
        )
        row_values = (
            resolved_partner,
            f"SMP-{stamp}-{index:04d}",
            spec_id,
            spec_name,
            f"999{imsi_prefix}{index:06d}",
            f"1555{msisdn_prefix}{index:05d}",
            imsi_type,
            sub_state,
            data_mode,
            apn,
            regions,
            qos,
            priority,
            routes,
        )
        for col, value in enumerate(row_values, start=1):
            cell = sheet.cell(row=index + 1, column=col, value=value)
            cell.number_format = "@"
    return _workbook_response(workbook, f"{batch_id}_activation-orders-sample-{count}.xlsx")


def _read_workbook(data: bytes):
    try:
        with ZipFile(BytesIO(data)) as archive:
            entries = archive.infolist()
            names = [entry.filename for entry in entries]
            if (len(entries) > 200 or len(set(names)) != len(names)
                    or sum(entry.file_size for entry in entries) > MAX_EXPANDED_BYTES
                    or any(entry.flag_bits & 1 for entry in entries)
                    or any(name.startswith("xl/externalLinks/") or name.endswith("vbaProject.bin") for name in names)):
                raise HTTPException(status_code=400, detail="Unsupported or oversized Excel workbook.")
        return load_workbook(BytesIO(data), data_only=False, keep_links=False)
    except (BadZipFile, InvalidFileException, ParseError, DefusedXmlException, OSError, ValueError, KeyError) as exc:
        raise HTTPException(status_code=400, detail="Invalid Excel workbook. Use the provided .xlsx template.") from exc


def _row_order(cells):
    values = []
    for index, cell in enumerate(cells):
        if cell.data_type in ("f", "e"):
            raise ValueError(f"{HEADERS[index]} must be a value, not a formula or error.")
        value = cell.value
        if value is None:
            values.append("")
        elif isinstance(value, str):
            values.append(value)
        elif index == 12 and isinstance(value, (int, float)) and not isinstance(value, bool):
            values.append(str(value))
        else:
            raise ValueError(f"{HEADERS[index]} must be entered as text.")
    for index, value in enumerate(values):
        if index not in (3, 13) and not value.strip():
            raise ValueError(f"{HEADERS[index]} is required.")
    (partner, reference, specification, name, imsi, msisdn, imsi_type, subscriber_state,
     data_mode, apn, regions, qos, priority, routes) = values
    region_values = [value.strip() for value in regions.split(",")]
    if not regions or any(not value for value in region_values):
        raise ValueError("Allowed regions must be comma-separated non-empty values.")
    route_values = [value.strip() for value in routes.split(",")] if routes else None
    characteristics = [
        {"name": key, "value": value} for key, value in (
            ("imsi", imsi), ("msisdn", msisdn), ("imsiType", imsi_type),
            ("subscriberState", subscriber_state), ("dataMode", data_mode),
            ("apnName", apn), ("allowedRegions", region_values), ("qosTier", qos),
        )
    ]
    if route_values is not None:
        characteristics.append({"name": "roamingRoutes", "value": route_values})
    return TMFOrder.model_validate({
        "partnerId": partner, "externalId": reference, "category": "NTN_ACTIVATION", "priority": priority,
        "serviceOrderItem": [{"id": "1", "action": "add", "service": {
            "serviceSpecification": {"id": specification, **({"name": name} if name.strip() else {})},
            "serviceCharacteristic": characteristics,
        }}],
    })


def _process_workbook(data: bytes, ctx: AuthContext):
    workbook = _read_workbook(data)
    try:
        if "Orders" not in workbook.sheetnames:
            raise HTTPException(status_code=400, detail="The workbook must contain an Orders sheet.")
        sheet = workbook["Orders"]
        if sheet.max_row > MAX_ROWS + 1 or sheet.max_column != len(HEADERS):
            raise HTTPException(status_code=400, detail="Use the template columns and at most 500 order rows.")
        if tuple(cell.value for cell in sheet[1]) != HEADERS:
            raise HTTPException(status_code=400, detail="The Orders sheet headers do not match the template.")
        rows = [row for row in sheet.iter_rows(min_row=2, max_col=len(HEADERS))
                if any(cell.value is not None and cell.value != "" for cell in row)]
        if not rows:
            raise HTTPException(status_code=400, detail="The workbook contains no orders.")
        with connect() as conn:
            batch_id = generate_batch_id("MB", conn)
        results = []
        with order_batch_scope(batch_id):
            for cells in rows:
                row_number = cells[0].row
                reference = cells[1].value if isinstance(cells[1].value, str) else ""
                try:
                    order = _row_order(cells)
                except ValidationError as exc:
                    message = exc.errors(include_url=False, include_input=False)[0]["msg"]
                    results.append({"row": row_number, "reference": reference, "status": "rejected", "message": message})
                    continue
                except ValueError as exc:
                    results.append({"row": row_number, "reference": reference, "status": "rejected", "message": str(exc)})
                    continue
                row_response = Response()
                parent_span = trace.get_current_span()
                parent_ctx = parent_span.get_span_context()
                links = [trace.Link(parent_ctx)] if parent_ctx and parent_ctx.is_valid else []
                tracer = trace.get_tracer("oss-bulk-orders")
                try:
                    # Start an independent root trace per order so each row has its own trace_id.
                    with tracer.start_as_current_span(
                        "bulk_order.submit",
                        context=Context(),
                        links=links,
                        attributes={"oss.batch_id": batch_id, "oss.bulk_row": row_number},
                    ):
                        result = create_service_order(order, row_response, correlation_id=uuid4().hex, ctx=ctx)
                except HTTPException as exc:
                    if exc.status_code >= 500:
                        raise
                    message = exc.detail.get("message", exc.detail.get("code", "Order rejected")) if isinstance(exc.detail, dict) else str(exc.detail)
                    results.append({"row": row_number, "reference": reference, "status": "rejected", "message": message})
                else:
                    created_header = row_response.headers.get("X-Order-Created")
                    if created_header == "false":
                        message = "Existing identical order returned (idempotent replay)."
                        created_flag = False
                    else:
                        message = "New activation order created."
                        created_flag = True
                    results.append({"row": row_number, "reference": reference, "status": "accepted",
                                    "created": created_flag,
                                    "orderId": str(result["id"]),
                                    "batchId": result.get("batchId") or batch_id,
                                    "message": message})
        created_count = sum(row["status"] == "accepted" and row.get("created", True) for row in results)
        replayed_count = sum(row["status"] == "accepted" and not row.get("created", True) for row in results)
        if created_count > 0:
            summary_batch_id = batch_id
        else:
            existing_batches = {row["batchId"] for row in results if row.get("batchId")}
            summary_batch_id = next(iter(existing_batches)) if len(existing_batches) == 1 else None
        return {"batchId": summary_batch_id, "results": results,
                "accepted": created_count + replayed_count,
                "created": created_count,
                "replayed": replayed_count,
                "rejected": sum(row["status"] == "rejected" for row in results)}
    finally:
        workbook.close()


@router.post("/import")
async def import_bulk_orders(request: Request, ctx: AuthContext = Depends(require_permission("orders:write"))):
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != CONTENT_TYPE:
        raise HTTPException(status_code=415, detail="Upload an .xlsx workbook using the Excel content type.")
    data = bytearray()
    async for chunk in request.stream():
        if len(chunk) > MAX_FILE_BYTES - len(data):
            raise HTTPException(status_code=413, detail="The workbook exceeds the 2 MB upload limit.")
        data.extend(chunk)
    return await run_in_threadpool(_process_workbook, bytes(data), ctx)
