"""Isolated metrics and traces for the browser-only service assurance view."""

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

router = APIRouter(tags=["service assurance"])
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
slo_compliance = Gauge("oss_assurance_demo_slo_compliance", "1 if simulated success meets 99% SLO target, else 0.", labels, registry=registry)
slo_credit_risk = Gauge("oss_assurance_demo_sla_credit_risk_pct", "Projected monthly SLA credit percentage based on current success.", labels, registry=registry)
burn_alert_slow = Gauge("oss_assurance_demo_slow_burn_alert", "1 if error budget burn >= 1x, else 0.", labels, registry=registry)
burn_alert_medium = Gauge("oss_assurance_demo_medium_burn_alert", "1 if error budget burn >= 5x, else 0.", labels, registry=registry)
burn_alert_fast = Gauge("oss_assurance_demo_fast_burn_alert", "1 if error budget burn >= 10x, else 0.", labels, registry=registry)
acc_ratio = Gauge("oss_assurance_demo_accessibility_ratio", "Simulated NTN accessibility ratio (attach/PDU setup).", labels, registry=registry)
acc_burn = Gauge("oss_assurance_demo_accessibility_burn_ratio", "Simulated accessibility error budget burn against 99% SLO.", labels, registry=registry)
mob_ratio = Gauge("oss_assurance_demo_mobility_ratio", "Simulated NTN mobility ratio (beam handover/steering).", labels, registry=registry)
mob_burn = Gauge("oss_assurance_demo_mobility_burn_ratio", "Simulated mobility error budget burn against 99% SLO.", labels, registry=registry)
ret_ratio = Gauge("oss_assurance_demo_retainability_ratio", "Simulated NTN retainability ratio (session retention).", labels, registry=registry)
ret_burn = Gauge("oss_assurance_demo_retainability_burn_ratio", "Simulated retainability error budget burn against 99% SLO.", labels, registry=registry)
hss_auth_ratio = Gauge("oss_assurance_demo_hss_udm_auth_success_ratio", "Simulated HSS/UDM S6a/N8 auth and ULR success ratio.", labels, registry=registry)
hss_sync_pending = Gauge("oss_assurance_demo_udm_hss_sync_pending_records", "Simulated pending UDM-to-HSS subscriber sync records.", labels, registry=registry)
udm_api_latency = Gauge("oss_assurance_demo_udm_api_latency_ms", "Simulated Nudm_SDM / Nudm_UECM API p99 latency in ms.", labels, registry=registry)

provider = TracerProvider(resource=Resource.create({"service.name": "oss-assurance-simulation", "simulation": True}))
provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(
    endpoint=os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "http://localhost:4318/v1/traces"),
    timeout=5,
)))
tracer = provider.get_tracer(__name__)

Text = Annotated[str, Field(min_length=1, max_length=400)]
Scenario = Literal["a", "b", "loop", "rollback"]
Severity = Literal["normal", "warning", "critical", "resolved"]
MAX_STEPS = {"a": 8, "b": 5, "loop": 4, "rollback": 4}
ALARM_LEVELS = {"normal": 0, "warning": 1, "critical": 2, "resolved": 3}


def _sla_credit_pct(success_pct: float) -> float:
    if success_pct >= 99.5:
        return 0.0
    if success_pct >= 99.0:
        return 10.0
    if success_pct >= 98.0:
        return 25.0
    if success_pct >= 95.0:
        return 50.0
    return 100.0


def _amr_ratios(scenario: Scenario, success_pct: float, severity: Severity) -> tuple[float, float, float]:
    ratio = success_pct / 100.0
    if scenario == "a":
        return ratio, 0.998, 0.996 if severity != "critical" else 0.992
    if scenario == "b":
        return ratio, 0.992 if severity != "critical" else 0.985, ratio
    return 0.994, ratio, ratio


def _hss_udm_kpis(scenario: Scenario, success_pct: float, affected_cnt: int, severity: Severity) -> tuple[float, int, float]:
    if scenario == "a":
        if severity in ("warning", "critical"):
            return success_pct / 100.0, affected_cnt, round(180.0 + (100.0 - success_pct) * 7.5, 1)
        return 0.999, 0, 52.0
    return 0.999, 0, 48.0 if severity != "critical" else 74.0


class DemoEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scenario: Scenario
    step: int = Field(ge=1, le=8)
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
    burn_val = (100 - event.success) / 1
    acc_val, mob_val, ret_val = _amr_ratios(event.scenario, event.success, event.severity)
    hss_auth, hss_pend, udm_lat = _hss_udm_kpis(event.scenario, event.success, event.affected, event.severity)
    with metrics_lock:
        success.labels(**sample_labels).set(event.success / 100)
        latency.labels(**sample_labels).set(event.latency / 1000)
        affected.labels(**sample_labels).set(event.affected)
        burn.labels(**sample_labels).set(burn_val)
        step.labels(**sample_labels).set(event.step)
        alarm.labels(**sample_labels).set(ALARM_LEVELS[event.severity])
        updated.labels(**sample_labels).set(time.time())
        slo_compliance.labels(**sample_labels).set(1.0 if event.success >= 99.0 else 0.0)
        slo_credit_risk.labels(**sample_labels).set(_sla_credit_pct(event.success))
        burn_alert_slow.labels(**sample_labels).set(1.0 if burn_val >= 1.0 else 0.0)
        burn_alert_medium.labels(**sample_labels).set(1.0 if burn_val >= 5.0 else 0.0)
        burn_alert_fast.labels(**sample_labels).set(1.0 if burn_val >= 10.0 else 0.0)
        acc_ratio.labels(**sample_labels).set(acc_val)
        acc_burn.labels(**sample_labels).set(round((1.0 - acc_val) / 0.01, 4))
        mob_ratio.labels(**sample_labels).set(mob_val)
        mob_burn.labels(**sample_labels).set(round((1.0 - mob_val) / 0.01, 4))
        ret_ratio.labels(**sample_labels).set(ret_val)
        ret_burn.labels(**sample_labels).set(round((1.0 - ret_val) / 0.01, 4))
        hss_auth_ratio.labels(**sample_labels).set(hss_auth)
        hss_sync_pending.labels(**sample_labels).set(hss_pend)
        udm_api_latency.labels(**sample_labels).set(udm_lat)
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
