"""Reconciliation run history and report-only manual trigger."""

import logging
import json
from datetime import datetime, timedelta, timezone
from io import BytesIO
from typing import Annotated, Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from sqlalchemy import func, or_, select, tuple_

from backend.api.pagination import paginate, validate_cursor
from backend.core.auth import require_permission
from backend.core.orm import ReconciliationAction, ReconciliationEvidence, ReconciliationRun, ReconciliationSnapshot
from backend.core.session import api_session as connect

router = APIRouter(prefix="/reconciliation", tags=["reconciliation"])
log = logging.getLogger(__name__)
URL = "http://inventory-reconciliation:8004"


@router.get("/history", dependencies=[Depends(require_permission("reconciliation:read"))])
def get_reconciliation_history(
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    before_requested_at: datetime | None = None,
    before_run_id: UUID | None = None,
    only_fixed: bool = False,
):
    validate_cursor(before_requested_at, before_run_id, label="History cursor")
    query = (
        select(
            *ReconciliationRun.__table__.columns,
            func.jsonb_array_length(ReconciliationSnapshot.devices).label("device_count"),
        )
        .select_from(
            ReconciliationRun.__table__
            .outerjoin(ReconciliationEvidence.__table__, ReconciliationEvidence.run_id == ReconciliationRun.run_id)
            .outerjoin(ReconciliationSnapshot.__table__, ReconciliationSnapshot.snapshot_hash == ReconciliationEvidence.snapshot_hash)
        )
    )
    if only_fixed:
        query = query.where(or_(
            ReconciliationRun.fix_count > 0,
            ReconciliationRun.counts["MISSING_IN_STUB"].as_integer() > 0,
            ReconciliationRun.counts["MISSING_IN_INVENTORY"].as_integer() > 0,
            ReconciliationRun.counts["STATE_MISMATCH"].as_integer() > 0,
        ))
    if before_requested_at is not None:
        query = query.where(tuple_(ReconciliationRun.requested_at, ReconciliationRun.run_id)
                            < tuple_(before_requested_at, before_run_id))
    with connect() as conn:
        if conn.execute(select(func.to_regclass("oss.reconciliation_run"))).scalar_one() is None:
            raise HTTPException(status_code=503, detail="Reconciliation history migration is not installed.")
        rows = [dict(row) for row in conn.execute(query.order_by(
            ReconciliationRun.requested_at.desc(), ReconciliationRun.run_id.desc(),
        ).limit(limit + 1)).mappings()]
    page, cursor = paginate(rows, limit, timestamp_key="requested_at", id_key="run_id")
    return {"runs": page, "next_cursor": cursor}


def _append_text(sheet, values):
    cells = []
    for value in values:
        text = "" if value is None else str(value)
        if len(text) > 32767:
            raise HTTPException(status_code=413, detail="A value exceeds the Excel cell limit; export cannot be generated without loss.")
        cell = WriteOnlyCell(sheet, value=text)
        cell.data_type = "s"
        cells.append(cell)
    sheet.append(cells)


def _outcomes(devices, actions, remaining, mode):
    remaining_by_device = {item["deviceId"]: item for item in remaining or []}
    by_device = {item["deviceId"]: item for item in devices}
    device_ids = set(by_device) | set(actions) | set(remaining_by_device)
    fixes, manual = [], []
    for device_id in sorted(device_ids):
        device = by_device.get(device_id, {})
        finding = device.get("finding") or remaining_by_device.get(device_id) or {}
        action = actions.get(device_id) or {}
        result = action.get("result")
        status = action.get("status")
        action_name = result.get("action") if isinstance(result, dict) else None
        succeeded = isinstance(status, int) and 200 <= status < 300 and bool(action_name)
        if succeeded:
            verification = ("Not rescanned" if remaining is None else
                            "Drift remains" if device_id in remaining_by_device else "No remaining finding")
            fixes.append((device_id, finding.get("driftType"), action_name,
                          verification, json.dumps(action, ensure_ascii=False)))

        drifted = any(record.get("state") == "DRIFTED" for record in device.get("inventory", []))
        outstanding = remaining_by_device.get(device_id)
        if action_name == "MARK_DRIFTED" and succeeded:
            instruction = ("Inventory was marked DRIFTED, not reprovisioned. Verify the actual network and "
                           "activation records, then correct or reprovision through the approved workflow.")
        elif finding.get("reason") == "AMBIGUOUS_DEVICE" or (outstanding or {}).get("reason") == "AMBIGUOUS_DEVICE":
            instruction = ("Review multiple active inventory and simulator records, identify the authoritative "
                           "subscriptions and orders, resolve the discrepancy, and rerun reconciliation.")
        elif action.get("error"):
            instruction = ("Investigate the recorded error and verify the actual inventory and activation state "
                           "before retrying; the resolution outcome may be unknown.")
        elif action and not succeeded:
            instruction = ("Review the resolution response and reconcile conflicting, changed, or in-flight "
                           "inventory and activation records before retrying.")
        elif outstanding:
            instruction = ("Drift remains after the rescan. Compare the inventory, activation and order records, "
                           "resolve the discrepancy, and rerun reconciliation.")
        elif succeeded and remaining is None:
            instruction = "The post-fix scan did not complete. Verify the result and rerun reconciliation."
        elif drifted and not (succeeded and action_name == "RESTORE_ACTIVE"):
            instruction = ("Inventory remains DRIFTED. Verify the actual network and activation records, then "
                           "correct or reprovision through the approved workflow.")
        elif finding and not action:
            instruction = ("Review the finding and source records; this report-only scan did not apply a fix."
                           if mode == "REPORT_ONLY" else
                           "No resolution was recorded. Investigate the run failure and verify the records before retrying.")
        else:
            continue
        manual.append((device_id, finding.get("driftType"), finding.get("reason"), instruction,
                       json.dumps(action, ensure_ascii=False) if action else "",
                       json.dumps(outstanding, ensure_ascii=False) if outstanding else ""))
    return fixes, manual


@router.get("/history/export", dependencies=[Depends(require_permission("reconciliation:read"))])
def export_reconciliation_range(start_at: datetime, end_at: datetime):
    """Export a single-sheet Excel report of all device reconciliation records in a date range."""
    if start_at.utcoffset() is None or end_at.utcoffset() is None:
        raise HTTPException(status_code=422, detail="Start and end timestamps must include a timezone.")
    if start_at > end_at:
        raise HTTPException(status_code=422, detail="Start time must be before or equal to end time.")
    with connect() as conn:
        runs = list(conn.execute(
            select(
                *ReconciliationRun.__table__.columns,
                ReconciliationSnapshot.devices,
                ReconciliationEvidence.remaining,
            )
            .select_from(
                ReconciliationRun.__table__
                .outerjoin(ReconciliationEvidence.__table__, ReconciliationEvidence.run_id == ReconciliationRun.run_id)
                .outerjoin(ReconciliationSnapshot.__table__, ReconciliationSnapshot.snapshot_hash == ReconciliationEvidence.snapshot_hash)
            )
            .where(ReconciliationRun.requested_at >= start_at, ReconciliationRun.requested_at <= end_at)
            .order_by(ReconciliationRun.requested_at.desc(), ReconciliationRun.run_id.desc())
        ).mappings())
        run_ids = [r["run_id"] for r in runs]
        actions_by_run: dict[object, dict[str, object]] = {}
        if run_ids:
            for row in conn.execute(select(
                ReconciliationAction.run_id, ReconciliationAction.device_id, ReconciliationAction.action,
            ).where(ReconciliationAction.run_id.in_(run_ids))).mappings():
                actions_by_run.setdefault(row["run_id"], {})[row["device_id"]] = row["action"]

    book = Workbook(write_only=True)
    sheet = book.create_sheet("Reconciliation Report")
    _append_text(sheet, [
        "Run ID", "Requested At", "Source", "Mode", "Run Status", "Run Error",
        "Device ID", "Drift Type", "Reason", "Mismatched Fields",
        "Inventory State", "Stub State", "Partner ID", "IMSI", "Order ID", "Activation Ref",
        "Resolution Action", "Remaining Status",
    ])
    row_count = 1
    for run in runs:
        devices = run["devices"] or []
        remaining_by_device = {item["deviceId"]: item for item in (run["remaining"] or [])}
        run_actions = actions_by_run.get(run["run_id"], {})
        requested_at = run["requested_at"].isoformat() if run["requested_at"] else ""
        if not devices:
            continue
        for item in devices:
            row_count += 1
            if row_count > 1048576:
                raise HTTPException(status_code=413, detail="This range exceeds Excel's worksheet row limit.")
            device_id = item.get("deviceId", "")
            finding = item.get("finding") or {}
            inv = (item.get("inventory") or [{}])[0]
            act = (item.get("activation") or [{}])[0]
            action = run_actions.get(device_id) or {}
            result = action.get("result") if isinstance(action, dict) else None
            action_name = result.get("action") if isinstance(result, dict) else (action.get("error") if isinstance(action, dict) else "")
            if not finding:
                remaining_status = "IN_SYNC"
            elif run["remaining"] is None:
                remaining_status = "NOT_RESCANNED"
            elif device_id in remaining_by_device:
                remaining_status = "DRIFT_REMAINS"
            else:
                remaining_status = "RESOLVED"
            _append_text(sheet, [
                str(run["run_id"]), requested_at, run["source"], run["mode"], run["status"], run["error"] or "",
                device_id,
                finding.get("driftType") or "IN_SYNC",
                finding.get("reason") or "",
                ", ".join(finding.get("mismatchedFields") or []),
                inv.get("state") or "",
                act.get("state") or "",
                inv.get("partnerId") or act.get("partnerId") or "",
                inv.get("imsi") or act.get("imsi") or "",
                inv.get("orderId") or act.get("orderId") or "",
                inv.get("activationRef") or act.get("activationRef") or "",
                action_name or "",
                remaining_status,
            ])
    buffer = BytesIO()
    book.save(buffer)
    filename = f"reconciliation-report-{start_at.strftime('%Y-%m-%d')}-to-{end_at.strftime('%Y-%m-%d')}.xlsx"
    return Response(
        content=buffer.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/history/{run_id}/export", dependencies=[Depends(require_permission("reconciliation:read"))])
def export_reconciliation_history(run_id: UUID):
    with connect() as conn:
        run = conn.execute(select(*ReconciliationRun.__table__.columns).where(
            ReconciliationRun.run_id == run_id,
        )).mappings().one_or_none()
        if run is None:
            raise HTTPException(status_code=404, detail="Reconciliation run not found.")
        evidence = conn.execute(select(ReconciliationSnapshot.devices, ReconciliationEvidence.remaining).join(
            ReconciliationSnapshot, ReconciliationSnapshot.snapshot_hash == ReconciliationEvidence.snapshot_hash,
        ).where(
            ReconciliationEvidence.run_id == run_id,
            ReconciliationEvidence.captured_at >= datetime.now(timezone.utc) - timedelta(days=7),
        )).mappings().one_or_none()
        actions = {row["device_id"]: row["action"] for row in conn.execute(select(
            ReconciliationAction.device_id, ReconciliationAction.action,
        ).where(ReconciliationAction.run_id == run_id)).mappings()}
    if evidence is None and not (
        run["status"] == "failed"
        and run["requested_at"] >= datetime.now(timezone.utc) - timedelta(days=7)
    ):
        raise HTTPException(status_code=410, detail="Device evidence was not recorded or has expired; only the run summary remains.")
    devices = evidence["devices"] if evidence else []
    remaining = evidence["remaining"] if evidence else None
    remaining_by_device = {item["deviceId"]: item for item in remaining or []}
    fixes, manual = _outcomes(devices, actions, remaining, run["mode"])
    fields = ("state", "partnerId", "imsi", "orderId", "externalId", "activationRef", "serviceSpec")
    comparison_rows = sum(
        len(fields) if len(item["activation"]) <= 1 and len(item["inventory"]) <= 1 else 1
        for item in devices
    )
    if (len(devices) + 1 > 1048576 or comparison_rows + 1 > 1048576
            or sum(len(item["activation"]) + len(item["inventory"]) for item in devices) + 1 > 1048576
            or sum(len(item.get("activationEvents", [])) for item in devices) + 1 > 1048576
            or len(fixes) + 1 > 1048576 or len(manual) + 1 > 1048576):
        raise HTTPException(status_code=413, detail="This run exceeds Excel's worksheet row limit.")

    book = Workbook(write_only=True)
    sheet = book.create_sheet("Reconciliation Report")
    _append_text(sheet, [
        "Run ID", "Timestamp", "Mode", "Device ID", "Drift Type",
        "Reason", "Action Taken", "Result", "Remaining Drift", "Order ID",
    ])
    timestamp = (run["finished_at"] or run["started_at"] or run["requested_at"])
    timestamp_str = timestamp.isoformat() if hasattr(timestamp, "isoformat") else str(timestamp or "")
    for device in devices:
        device_id = device["deviceId"]
        finding = device.get("finding") or {}
        action = actions.get(device_id)
        rem = remaining_by_device.get(device_id)
        action_name = ""
        result_label = ""
        if isinstance(action, dict):
            res = action.get("result") or {}
            action_name = res.get("action") or action.get("error") or ""
            if action.get("error"):
                result_label = "Manual review"
            elif rem:
                result_label = "Unresolved"
            elif res.get("action"):
                result_label = "Fixed"
            else:
                result_label = "Recorded"
        elif run["mode"] == "REPORT_ONLY":
            action_name = "None"
            result_label = "Report only"
        else:
            action_name = "None"
            result_label = "No action"
        order_id = ""
        for rec in (device.get("activation") or []) + (device.get("inventory") or []):
            if rec.get("orderId"):
                order_id = rec["orderId"]
                break
        _append_text(sheet, [
            str(run["run_id"]),
            timestamp_str,
            run["mode"],
            device_id,
            finding.get("driftType", "NO FINDING"),
            finding.get("reason") or "",
            action_name,
            result_label,
            rem.get("driftType", "") if rem else "None",
            order_id,
        ])
    output = BytesIO()
    book.save(output)
    return Response(content=output.getvalue(),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="reconciliation-{run_id}.xlsx"'})


async def upstream(method: str, path: str):
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.request(method, f"{URL}{path}")
            response.raise_for_status()
            return response.json()
    except httpx.TimeoutException as exc:
        log.warning("Reconciliation service timed out: %s", path)
        raise HTTPException(status_code=504, detail="Reconciliation timed out; check history before retrying.") from exc
    except httpx.HTTPError as exc:
        log.warning("Reconciliation service unavailable: %s", exc)
        raise HTTPException(status_code=503, detail="Reconciliation service is unavailable.") from exc


@router.get("/config", dependencies=[Depends(require_permission("reconciliation:read"))])
async def get_reconciliation_config():
    return await upstream("GET", "/reconciliation/config")


@router.post("/run", dependencies=[Depends(require_permission("reconciliation:run"))])
async def run_report(mode: Literal["REPORT_ONLY", "AUTO_FIX"] = "REPORT_ONLY"):
    await upstream("GET", "/reconciliation/config")
    return await upstream("POST", f"/reconciliation/run?mode={mode}")
