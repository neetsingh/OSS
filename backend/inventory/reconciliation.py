"""Scheduled and on-demand comparison against the activation source of truth."""

import asyncio
import hashlib
import json
import logging
import math
import os
import time
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timedelta, timezone
from threading import Lock
from typing import Literal
from uuid import UUID

import httpx
from fastapi import FastAPI, Response
from opentelemetry import trace
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.trace import SpanKind
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter as MetricCounter, Gauge, generate_latest
from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from backend.core.orm import OrderEvent, ReconciliationAction, ReconciliationEvidence, ReconciliationRun, ReconciliationSnapshot
from backend.core.session import workflow_session as connect
from backend.core.tracing import configure_tracing, inject_trace_headers
from backend.core.logging_json import configure_json_logging
from backend.inventory.drift import TYPES, classify, evidence

configure_json_logging()
INVENTORY_URL = os.getenv("INVENTORY_URL", "http://inventory-api:8003").rstrip("/")
STUB_URL = os.getenv("ACTIVATION_STUB_URL", "http://activation_stub:8001").rstrip("/")
INTERVAL = float(os.getenv("RECONCILIATION_INTERVAL_SECONDS", "60"))
MODE = os.getenv("RECONCILIATION_MODE", "AUTO_FIX")
SCHEDULE_ENABLED = os.getenv("RECONCILIATION_SCHEDULE_ENABLED", "true").lower() == "true"
if not math.isfinite(INTERVAL) or INTERVAL <= 0 or MODE not in ("REPORT_ONLY", "AUTO_FIX"):
    raise ValueError("Invalid reconciliation interval or mode")

registry = CollectorRegistry()
drift_total = MetricCounter("reconciliation_drift_total", "Drift findings across scans", ["drift_type"], registry=registry)
drift_current = Gauge("reconciliation_current_drift", "Drift findings in the last scan", ["drift_type"], registry=registry)
last_run = Gauge("reconciliation_last_run_timestamp", "Last successful scan timestamp", registry=registry)
for drift_type in TYPES:
    drift_total.labels(drift_type)
    drift_current.labels(drift_type)
run_lock = Lock()
log = logging.getLogger("oss.reconciliation")


def request(client, method, url, **kwargs):
    with trace.get_tracer(__name__).start_as_current_span(
        "reconciliation.request", kind=SpanKind.CLIENT, attributes={"http.request.method": method},
    ):
        headers = inject_trace_headers()
        return client.request(method, url, headers=headers, **kwargs)


def scan(client):
    inventory = request(client, "GET", f"{INVENTORY_URL}/internal/reconciliation/inventory")
    inventory.raise_for_status()
    activations = request(client, "GET", f"{STUB_URL}/stub/activations")
    activations.raise_for_status()
    inventory_rows, activation_rows = inventory.json(), activations.json()
    report = classify(inventory_rows, activation_rows)
    report["devices"] = evidence(inventory_rows, activation_rows, report["findings"])
    return report


def run_once(client, mode):
    with run_lock:
        return _run_once(client, mode)


def _run_once(client, mode, on_progress=None, *, source=None, run_id=None):
    report = scan(client)
    for kind, count in report["counts"].items():
        drift_total.labels(kind).inc(count)
        drift_current.labels(kind).set(count)
    report["mode"] = mode
    if on_progress:
        on_progress(report)
    if mode == "AUTO_FIX":
        fixes = []
        report["fixes"] = fixes
        for finding in report["findings"]:
            if finding.get("reason") in ("AMBIGUOUS_DEVICE", "SUBSCRIBER_PARKED"):
                msg = (
                    "Subscriber is PARKED in activation stub while inventory expects ACTIVE; manual review required"
                    if finding.get("reason") == "SUBSCRIBER_PARKED"
                    else "Ambiguous device; manual review required"
                )
                fixes.append({"finding": finding, "error": msg})
            else:
                try:
                    payload = {**finding, "mode": mode}
                    if source is not None:
                        payload["source"] = source
                    if run_id is not None:
                        payload["runId"] = str(run_id)
                    result = request(client, "POST", f"{INVENTORY_URL}/internal/reconciliation/resolve", json=payload)
                except httpx.HTTPError as exc:
                    fixes.append({"finding": finding, "error": f"Resolution outcome unknown: {type(exc).__name__}"})
                    if on_progress:
                        on_progress(report)
                    raise
                try:
                    result_body = result.json()
                except ValueError:
                    fixes.append({"finding": finding, "status": result.status_code,
                                  "error": "Resolution returned an invalid response; outcome requires review"})
                    if on_progress:
                        on_progress(report)
                    raise
                fixes.append({"finding": finding, "status": result.status_code, "result": result_body})
            if on_progress:
                on_progress(report)
        report["remaining"] = scan(client)
        if on_progress:
            on_progress(report)
    last_run.set(time.time())
    log.info("Reconciliation completed", extra={"counts": report["counts"], "mode": mode})
    return report


async def scheduler():
    while True:
        try:
            await asyncio.to_thread(execute, MODE, "scheduled")
        except Exception:
            log.exception("Reconciliation scan failed")
        await asyncio.sleep(INTERVAL)


@asynccontextmanager
async def lifespan(app):
    task = asyncio.create_task(scheduler()) if SCHEDULE_ENABLED else None
    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        provider.shutdown()


app = FastAPI(title="OSS Reconciliation", lifespan=lifespan)
provider = configure_tracing("oss-reconciliation")
FastAPIInstrumentor.instrument_app(app, tracer_provider=provider, excluded_urls="/health,/metrics")


def execute(mode, source="manual"):
    with connect() as conn:
        conn.execute(select(func.pg_advisory_xact_lock(918420641)))
        conn.execute(delete(ReconciliationEvidence).where(
            ReconciliationEvidence.captured_at < datetime.now(timezone.utc) - timedelta(days=7)
        ))
        conn.execute(delete(ReconciliationSnapshot).where(~select(ReconciliationEvidence.run_id).where(
            ReconciliationEvidence.snapshot_hash == ReconciliationSnapshot.snapshot_hash,
        ).exists()))
        run_id = conn.execute(insert(ReconciliationRun).values(
            source=source, mode=mode, status="queued",
        ).returning(ReconciliationRun.run_id)).scalar_one()
    try:
        with run_lock:
            with connect() as conn:
                conn.execute(update(ReconciliationRun).where(ReconciliationRun.run_id == run_id).values(
                    status="running", started_at=func.now(),
                ))
            with httpx.Client(timeout=5) as client:
                activation_events = None
                saved_actions = 0

                def save_evidence(progress):
                    nonlocal activation_events, saved_actions
                    if activation_events is None:
                        drifted_devices = [device for device in progress["devices"] if device.get("finding")]
                        order_ids = {
                            UUID(record["orderId"])
                            for device in drifted_devices
                            for record in device["inventory"] + device["activation"]
                            if record.get("orderId")
                        }
                        activation_events = {}
                        with connect() as conn:
                            ids = list(order_ids)
                            for offset in range(0, len(ids), 500):
                                rows = conn.execute(select(
                                    OrderEvent.order_id, OrderEvent.occurred_at, OrderEvent.level,
                                    OrderEvent.code, OrderEvent.message,
                                ).where(OrderEvent.order_id.in_(ids[offset:offset + 500]),
                                        OrderEvent.tier.in_(("activation_stub", "ACTIVATION"))).order_by(
                                            OrderEvent.occurred_at, OrderEvent.event_id)).mappings()
                                for event in rows:
                                    activation_events.setdefault(str(event["order_id"]), []).append({
                                        "time": event["occurred_at"].isoformat(), "level": event["level"],
                                        "code": event["code"], "message": event["message"],
                                    })
                        devices = []
                        for device in drifted_devices:
                            ids = {record.get("orderId") for record in device["inventory"] + device["activation"]}
                            devices.append({
                                **device,
                                "activationEvents": [event for order_id in sorted(ids - {None})
                                                     for event in activation_events.get(order_id, [])],
                            })
                        if devices:
                            snapshot_hash = hashlib.sha256(json.dumps(
                                devices, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                            ).encode("utf-8")).hexdigest()
                            with connect() as conn:
                                conn.execute(select(func.pg_advisory_xact_lock(918420641)))
                                conn.execute(pg_insert(ReconciliationSnapshot).values(
                                    snapshot_hash=snapshot_hash, devices=devices,
                                ).on_conflict_do_nothing())
                                conn.execute(insert(ReconciliationEvidence).values(
                                    run_id=run_id, snapshot_hash=snapshot_hash,
                                ))
                    fixes = progress.get("fixes", [])
                    if len(fixes) > saved_actions:
                        with connect() as conn:
                            for item in fixes[saved_actions:]:
                                conn.execute(insert(ReconciliationAction).values(
                                    run_id=run_id, device_id=item["finding"]["deviceId"], action=item,
                                ))
                        saved_actions = len(fixes)
                    if "remaining" in progress:
                        with connect() as conn:
                            conn.execute(update(ReconciliationEvidence).where(
                                ReconciliationEvidence.run_id == run_id,
                            ).values(remaining=progress["remaining"]["findings"]))

                report = _run_once(client, mode, save_evidence, source=source, run_id=run_id)
        with connect() as conn:
            conn.execute(update(ReconciliationRun).where(ReconciliationRun.run_id == run_id).values(
                status="completed", finished_at=func.now(), counts=report["counts"],
                remaining_counts=report.get("remaining", {}).get("counts"), fix_count=len(report.get("fixes", [])),
            ))
    except Exception as exc:
        log.exception("Reconciliation run %s failed", run_id)
        with connect() as conn:
            conn.execute(update(ReconciliationRun).where(ReconciliationRun.run_id == run_id).values(
                status="failed", finished_at=func.now(), error=type(exc).__name__,
            ))
        raise
    public = {key: value for key, value in report.items() if key != "devices"}
    if "remaining" in public:
        public["remaining"] = {key: value for key, value in public["remaining"].items() if key != "devices"}
    return {**public, "runId": str(run_id)}


@app.post("/reconciliation/run")
def trigger(mode: Literal["REPORT_ONLY", "AUTO_FIX"] | None = None):
    return execute(mode or MODE)


@app.get("/reconciliation/config")
def config():
    return {"mode": MODE, "intervalSeconds": INTERVAL, "scheduleEnabled": SCHEDULE_ENABLED}


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/metrics", include_in_schema=False)
def metrics():
    return Response(generate_latest(registry), headers={"Content-Type": CONTENT_TYPE_LATEST})
