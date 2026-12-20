"""Isolated metrics and traces for the browser-only assurance simulation."""

import os
import time
from threading import Lock
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from backend.core.auth import require_admin
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Gauge, generate_latest
from pydantic import BaseModel, ConfigDict, Field

router = APIRouter(tags=["assurance simulation"])
registry = CollectorRegistry()
metrics_lock = Lock()
labels = ("scenario", "simulated")
success = Gauge("oss_assurance_demo_success_ratio", "Simulated success ratio for the latest event.", labels, registry=registry)
latency = Gauge("oss_assurance_demo_latency_seconds", "Simulated median uplink latency in seconds.", labels, registry=registry)
affected = Gauge("oss_assurance_demo_affected", "Simulated affected devices or failed attempts; see scenario.", labels, registry=registry)
burn = Gauge("oss_assurance_demo_burn_ratio", "Simulated error budget burn against a 99% target.", labels, registry=registry)
step = Gauge("oss_assurance_demo_step", "Latest simulated event number, starting at one.", labels, registry=registry)
alarm = Gauge("oss_assurance_demo_alarm_level", "Simulated alarm level: normal 0, warning 1, critical 2, resolved 3.", labels, registry=registry)
events = Counter("oss_assurance_demo_events_total", "Browser simulation event updates received.", labels, registry=registry)
updated = Gauge("oss_assurance_demo_last_update_seconds", "Unix time of the latest simulated event.", labels, registry=registry)

provider = TracerProvider(resource=Resource.create({"service.name": "oss-assurance-simulation", "simulation": True}))
provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(
    endpoint=os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "http://localhost:4318/v1/traces"),
    timeout=5,
)))
tracer = provider.get_tracer(__name__)

Text = Annotated[str, Field(min_length=1, max_length=400)]
Scenario = Literal["a", "b", "loop", "rollback"]
Severity = Literal["normal", "warning", "critical", "resolved"]
MAX_STEPS = {"a": 5, "b": 5, "loop": 4, "rollback": 4}
ALARM_LEVELS = {"normal": 0, "warning": 1, "critical": 2, "resolved": 3}


class DemoEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scenario: Scenario
    step: int = Field(ge=1, le=5)
    phase: Text
    title: Text
    success: float = Field(ge=0, le=100, allow_inf_nan=False)
    latency: float = Field(ge=0, le=60000, allow_inf_nan=False)
    affected: int = Field(ge=0, le=10000000)
    severity: Severity
    action_taken: Text
    next_action: Text
    evidence: list[Text] = Field(min_length=1, max_length=6)


@router.post("/assurance-demo/events", dependencies=[Depends(require_admin)])
def record_demo_event(event: DemoEvent):
    if event.step > MAX_STEPS[event.scenario]:
        raise HTTPException(status_code=422, detail="Step is outside the selected scenario.")

    sample_labels = {"scenario": event.scenario, "simulated": "true"}
    with metrics_lock:
        success.labels(**sample_labels).set(event.success / 100)
        latency.labels(**sample_labels).set(event.latency / 1000)
        affected.labels(**sample_labels).set(event.affected)
        burn.labels(**sample_labels).set((100 - event.success) / 1)
        step.labels(**sample_labels).set(event.step)
        alarm.labels(**sample_labels).set(ALARM_LEVELS[event.severity])
        updated.labels(**sample_labels).set(time.time())
        events.labels(**sample_labels).inc()

    with tracer.start_as_current_span("assurance.simulation.event") as span:
        span.set_attributes({
            "simulation": True,
            "simulation.scenario": event.scenario,
            "simulation.step": event.step,
            "simulation.phase": event.phase,
            "simulation.title": event.title,
            "simulation.severity": event.severity,
            "simulation.success_percent": event.success,
            "simulation.latency_ms": event.latency,
            "simulation.affected": event.affected,
            "simulation.action_taken": event.action_taken,
            "simulation.next_action": event.next_action,
        })
        for item in event.evidence:
            span.add_event("simulation.evidence", {"evidence": item, "simulation": True})
        trace_id = f"{span.get_span_context().trace_id:032x}"
    return {"accepted": True, "trace_id": trace_id}


@router.get("/metrics", include_in_schema=False)
def demo_metrics():
    from backend.core.workflow_metrics import registry as workflow_registry

    with metrics_lock:
        return Response(generate_latest(registry) + generate_latest(workflow_registry),
                        headers={"Content-Type": CONTENT_TYPE_LATEST})


def shutdown_demo_telemetry() -> None:
    provider.shutdown()
