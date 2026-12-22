"""Internal OTLP/HTTP trace receiver with durable, bounded retention."""

import asyncio
import json
import logging
import os
import threading
from urllib.error import URLError
from urllib.request import Request as UrlRequest, urlopen
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response
from google.protobuf.json_format import MessageToDict
from google.protobuf.message import DecodeError
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest, ExportTraceServiceResponse
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from backend.core.logging_json import configure_json_logging
from backend.core.orm import TraceCollectionSettings, TraceSpan
from backend.core.session import workflow_session as connect

configure_json_logging()
log = logging.getLogger("oss.trace_collector")
MAX_BATCH_BYTES = 16 * 1024 * 1024
RETENTION_DAYS = 7
TRACES_DIR = Path(os.getenv("TRACES_DIR", str(Path(__file__).resolve().parents[2] / "traces")))
TEMPO_OTLP_ENDPOINT = os.getenv("TEMPO_OTLP_ENDPOINT", "").strip()
_write_lock = threading.Lock()


def _forward_to_tempo(payload: bytes) -> None:
    """Best-effort forward of OTLP protobuf trace batch to Grafana Tempo."""
    if not TEMPO_OTLP_ENDPOINT:
        return
    req = UrlRequest(
        TEMPO_OTLP_ENDPOINT,
        data=payload,
        headers={"Content-Type": "application/x-protobuf"},
        method="POST",
    )
    try:
        with urlopen(req, timeout=2):
            pass
    except (URLError, OSError, ValueError) as exc:
        log.warning("Failed forwarding trace batch to Tempo (%s): %s", TEMPO_OTLP_ENDPOINT, exc)


def _write_spans_to_fs(records: list[dict]) -> None:
    """Append collected trace spans to a daily JSONL file under TRACES_DIR."""
    if not records:
        return
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    TRACES_DIR.mkdir(parents=True, exist_ok=True)
    path = TRACES_DIR / f"traces-{day}.jsonl"
    lines = "".join(json.dumps(record["span"], separators=(",", ":")) + "\n" for record in records)
    with _write_lock:
        with path.open("a", encoding="utf-8") as handle:
            handle.write(lines)


def collect(payload: bytes) -> int:
    request = ExportTraceServiceRequest()
    try:
        request.ParseFromString(payload)
    except DecodeError as exc:
        raise HTTPException(status_code=400, detail="Invalid OTLP trace payload.") from exc
    records = []
    for resource_spans in request.resource_spans:
        resource = MessageToDict(resource_spans.resource, preserving_proto_field_name=True)
        for scope_spans in resource_spans.scope_spans:
            scope = MessageToDict(scope_spans.scope, preserving_proto_field_name=True)
            for span in scope_spans.spans:
                if len(span.trace_id) != 16 or len(span.span_id) != 8:
                    raise HTTPException(status_code=400, detail="Invalid OTLP trace or span ID.")
                data = MessageToDict(span, preserving_proto_field_name=True)
                data["trace_id"], data["span_id"] = span.trace_id.hex(), span.span_id.hex()
                data["parent_span_id"] = span.parent_span_id.hex()
                data["resource"], data["scope"] = resource, scope
                records.append({"trace_id": span.trace_id.hex(), "span_id": span.span_id.hex(), "span": data})
    with connect() as conn:
        enabled = conn.execute(select(TraceCollectionSettings.enabled).where(
            TraceCollectionSettings.singleton.is_(True),
        ).with_for_update()).scalar_one()
        if not enabled:
            log.info("Trace collection disabled; discarded %s incoming spans", len(records))
            return 0
        for offset in range(0, len(records), 500):
            conn.execute(insert(TraceSpan).values(records[offset:offset + 500]).on_conflict_do_nothing())
    _write_spans_to_fs(records)
    _forward_to_tempo(payload)
    return len(records)


def purge_expired() -> None:
    cutoff = datetime.now(timezone.utc) - timedelta(days=RETENTION_DAYS)
    with connect() as conn:
        conn.execute(delete(TraceSpan).where(TraceSpan.captured_at < cutoff))
    if TRACES_DIR.exists():
        cutoff_date = cutoff.date()
        for path in TRACES_DIR.glob("traces-*.jsonl"):
            try:
                file_date = datetime.strptime(path.stem.removeprefix("traces-"), "%Y-%m-%d").date()
                if file_date < cutoff_date:
                    path.unlink(missing_ok=True)
            except ValueError:
                continue


async def cleanup() -> None:
    while True:
        try:
            await asyncio.to_thread(purge_expired)
        except Exception:
            log.exception("Trace retention cleanup failed")
        await asyncio.sleep(3600)


@asynccontextmanager
async def lifespan(app):
    task = asyncio.create_task(cleanup())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(title="OSS Trace Collector", lifespan=lifespan)


@app.post("/v1/traces")
async def receive(request: Request):
    if request.headers.get("content-type", "").split(";")[0] != "application/x-protobuf":
        raise HTTPException(status_code=415, detail="Expected OTLP protobuf.")
    content = bytearray()
    async for chunk in request.stream():
        content.extend(chunk)
        if len(content) > MAX_BATCH_BYTES:
            raise HTTPException(status_code=413, detail="Trace batch exceeds 16 MiB.")
    await asyncio.to_thread(collect, bytes(content))
    return Response(content=ExportTraceServiceResponse().SerializeToString(), media_type="application/x-protobuf")


@app.get("/health")
def health():
    with connect() as conn:
        conn.execute(select(1))
    return {"status": "ok"}
