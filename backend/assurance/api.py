"""
Service Assurance API Endpoints

Provides REST API for health monitoring, SLO tracking, incident management,
and partner health dashboards.
"""

from fastapi import APIRouter, Query, HTTPException
from fastapi.responses import JSONResponse
from datetime import datetime, timedelta
from typing import Optional, List
from pydantic import BaseModel

# These would be injected from the application
assurance_subsystem = None
observability_subsystem = None
inventory_subsystem = None

router = APIRouter(prefix="/api/assurance", tags=["assurance"])


# ============================================================================
# Pydantic Models for Request/Response
# ============================================================================

class MetricCollectionRequest(BaseModel):
    """Request to collect a metric."""
    metric_name: str
    value: float
    labels: Optional[dict] = None
    source: str = "unknown"


class HealthCheckRequest(BaseModel):
    """Request to perform a health check."""
    service_name: str
    timeout_ms: float = 5000


class IncidentReportRequest(BaseModel):
    """Request to report an incident."""
    severity: str  # critical, high, medium, low
    title: str
    description: str
    affected_partners: List[str] = []
    affected_customers: List[str] = []
    root_cause: Optional[str] = None


class SLOComplianceResponse(BaseModel):
    """SLO compliance status."""
    slo_name: str
    target_percentage: float
    compliance_percentage: float
    compliant: bool
    data_points: int


class HealthStatusResponse(BaseModel):
    """Service health status."""
    service_name: str
    status: str
    latency_ms: float
    timestamp: str
    message: str


class PartnerHealthResponse(BaseModel):
    """Partner health summary."""
    partner_id: str
    overall_status: str
    services: dict
    recent_incidents: List[dict]
    summary_30d: dict


# ============================================================================
# Metrics Endpoints
# ============================================================================

@router.post("/metrics/collect")
async def collect_metric(request: MetricCollectionRequest):
    """
    Collect a single metric.
    
    Request body:
    ```json
    {
        "metric_name": "iot_session_success_rate",
        "value": 99.8,
        "labels": {
            "partner_id": "partner_1",
            "region": "US"
        },
        "source": "network"
    }
    ```
    """
    if not assurance_subsystem:
        raise HTTPException(status_code=503, detail="Assurance subsystem not initialized")

    try:
        metrics = assurance_subsystem.get("metrics_collector")
        metrics.collect_metric(
            metric_name=request.metric_name,
            value=request.value,
            labels=request.labels,
            source=request.source
        )
        return {"status": "collected", "metric": request.metric_name}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/metrics/{metric_name}")
async def get_metric_history(
    metric_name: str,
    days: int = Query(1, ge=1, le=90),
    region: Optional[str] = None,
    partner_id: Optional[str] = None
):
    """
    Retrieve metric history.
    
    Query parameters:
    - days: Number of days to retrieve (1-90)
    - region: Filter by region (optional)
    - partner_id: Filter by partner (optional)
    """
    if not assurance_subsystem:
        raise HTTPException(status_code=503, detail="Assurance subsystem not initialized")

    try:
        metrics = assurance_subsystem.get("metrics_collector")
        start_time = datetime.utcnow() - timedelta(days=days)
        
        labels_filter = {}
        if region:
            labels_filter["region"] = region
        if partner_id:
            labels_filter["partner_id"] = partner_id

        history = metrics.get_metric_history(
            metric_name,
            start_time=start_time,
            labels_filter=labels_filter if labels_filter else None
        )

        return {
            "metric": metric_name,
            "period_days": days,
            "data_points": len(history),
            "points": [
                {
                    "timestamp": p.timestamp.isoformat(),
                    "value": p.value,
                    "labels": p.labels,
                    "source": p.source
                }
                for p in history
            ]
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


# ============================================================================
# Health Check Endpoints
# ============================================================================

@router.get("/health")
async def system_health():
    """
    Get overall system health status.
    
    Returns:
    ```json
    {
        "status": "healthy",
        "components": {
            "api": {"status": "healthy", "latency_ms": 1.5},
            "database": {"status": "healthy", "latency_ms": 3.2},
            "queue": {"status": "healthy", "latency_ms": 2.1}
        },
        "timestamp": "2024-01-15T10:30:00Z"
    }
    ```
    """
    if not assurance_subsystem:
        raise HTTPException(status_code=503, detail="Assurance subsystem not initialized")

    try:
        health = assurance_subsystem.get("health_monitor")
        status = health.get_overall_health_status()

        return {
            "status": status.value,
            "components": {
                name: {
                    "status": check.status.value,
                    "latency_ms": round(check.latency_ms, 2),
                    "timestamp": check.timestamp.isoformat()
                }
                for name, check in health.health_checks.items()
            },
            "timestamp": datetime.utcnow().isoformat()
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/health/check")
async def perform_health_check(request: HealthCheckRequest):
    """
    Perform a health check on a specific service.
    
    Request body:
    ```json
    {
        "service_name": "database",
        "timeout_ms": 5000
    }
    ```
    """
    if not assurance_subsystem:
        raise HTTPException(status_code=503, detail="Assurance subsystem not initialized")

    try:
        health = assurance_subsystem.get("health_monitor")
        
        # Mock health check function (would call actual service)
        def check_func():
            return True
        
        result = health.perform_health_check(request.service_name, check_func)

        return {
            "service": request.service_name,
            "status": result.status.value,
            "latency_ms": round(result.latency_ms, 2),
            "message": result.message,
            "timestamp": result.timestamp.isoformat()
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


# ============================================================================
# SLO Endpoints
# ============================================================================

@router.get("/slos/compliance")
async def get_slo_compliance(days: int = Query(30, ge=1, le=90)):
    """
    Get SLO compliance status for all registered SLOs.
    
    Query parameters:
    - days: Measurement period in days (1-90, default 30)
    
    Returns:
    ```json
    {
        "period_days": 30,
        "timestamp": "2024-01-15T10:30:00Z",
        "slos": [
            {
                "name": "IoT Session Success Rate",
                "target_percentage": 99.9,
                "compliance_percentage": 99.95,
                "compliant": true
            }
        ]
    }
    ```
    """
    if not assurance_subsystem:
        raise HTTPException(status_code=503, detail="Assurance subsystem not initialized")

    try:
        health = assurance_subsystem.get("health_monitor")
        reports = health.evaluate_slos()

        return {
            "period_days": days,
            "timestamp": datetime.utcnow().isoformat(),
            "total_slos": len(reports),
            "compliant_count": sum(1 for r in reports if r.get("compliant")),
            "slos": reports
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================================
# Incident Management Endpoints
# ============================================================================

@router.post("/incidents/report")
async def report_incident(request: IncidentReportRequest):
    """
    Report an infrastructure or service incident.
    
    Request body:
    ```json
    {
        "severity": "critical",
        "title": "Database connection pool exhausted",
        "description": "All database connections are in use",
        "affected_partners": ["partner_1", "partner_2"],
        "affected_customers": ["customer_1", "customer_2"],
        "root_cause": "Leaked connections in order service"
    }
    ```
    """
    if not assurance_subsystem:
        raise HTTPException(status_code=503, detail="Assurance subsystem not initialized")

    try:
        from backend.assurance.service import Incident, IncidentSeverity
        import uuid

        severity = IncidentSeverity[request.severity.upper()]
        incident = Incident(
            id=f"inc_{uuid.uuid4().hex[:8]}",
            created_at=datetime.utcnow(),
            severity=severity,
            title=request.title,
            description=request.description,
            affected_partners=request.affected_partners,
            affected_customers=request.affected_customers,
            root_cause=request.root_cause,
            detection_method="manual"
        )

        alerting = assurance_subsystem.get("alerting_engine")
        alerting.active_alerts[incident.id] = incident

        return {
            "incident_id": incident.id,
            "status": "reported",
            "severity": incident.severity.value,
            "created_at": incident.created_at.isoformat()
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/incidents/active")
async def get_active_incidents():
    """Get list of active incidents."""
    if not assurance_subsystem:
        raise HTTPException(status_code=503, detail="Assurance subsystem not initialized")

    try:
        alerting = assurance_subsystem.get("alerting_engine")

        return {
            "timestamp": datetime.utcnow().isoformat(),
            "total_active": len(alerting.active_alerts),
            "incidents": [
                {
                    "id": incident.id,
                    "severity": incident.severity.value,
                    "title": incident.title,
                    "created_at": incident.created_at.isoformat(),
                    "affected_partners": incident.affected_partners,
                    "affected_customers": len(incident.affected_customers)
                }
                for incident in alerting.active_alerts.values()
            ]
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/incidents/{incident_id}/resolve")
async def resolve_incident(incident_id: str, resolution: str = Query(...)):
    """Resolve an active incident."""
    if not assurance_subsystem:
        raise HTTPException(status_code=503, detail="Assurance subsystem not initialized")

    try:
        alerting = assurance_subsystem.get("alerting_engine")
        result = alerting.close_incident(incident_id, resolution)

        if result:
            return {
                "incident_id": incident_id,
                "status": "resolved",
                "resolution": resolution,
                "resolved_at": datetime.utcnow().isoformat()
            }
        else:
            raise HTTPException(status_code=404, detail=f"Incident {incident_id} not found")
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


# ============================================================================
# Partner Health Endpoints
# ============================================================================

@router.get("/partners/{partner_id}/health")
async def get_partner_health(partner_id: str):
    """
    Get health summary for a specific partner.
    
    Returns:
    ```json
    {
        "partner_id": "partner_1",
        "overall_status": "healthy",
        "services": {
            "iot_session_success": {"metric": "...", "current_status": "healthy"},
            "message_delivery": {"metric": "...", "current_status": "healthy"},
            "emergency_handoff": {"metric": "...", "current_status": "healthy"}
        },
        "recent_incidents": [],
        "30_day_summary": {
            "period_days": 30,
            "total_incidents": 0,
            "critical_incidents": 0,
            "total_downtime_minutes": 0
        }
    }
    ```
    """
    if not assurance_subsystem:
        raise HTTPException(status_code=503, detail="Assurance subsystem not initialized")

    try:
        dashboard = assurance_subsystem.get("partner_dashboard")
        summary = dashboard.get_partner_health_summary(partner_id)
        return summary
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/partners/{partner_id}/report")
async def get_partner_report(
    partner_id: str,
    days: int = Query(30, ge=1, le=90)
):
    """
    Get comprehensive health report for a partner.
    
    Query parameters:
    - days: Report period in days (1-90, default 30)
    """
    if not assurance_subsystem:
        raise HTTPException(status_code=503, detail="Assurance subsystem not initialized")

    try:
        dashboard = assurance_subsystem.get("partner_dashboard")
        end_date = datetime.utcnow()
        start_date = end_date - timedelta(days=days)

        report = dashboard.generate_partner_report(partner_id, start_date, end_date)
        return report
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


# ============================================================================
# Inventory Endpoints
# ============================================================================

@router.get("/inventory/reconciliation-report")
async def get_reconciliation_report():
    """
    Get inventory reconciliation report showing discrepancies.
    
    Returns:
    ```json
    {
        "generated_at": "2024-01-15T10:30:00Z",
        "findings_summary": {
            "total": 5,
            "by_type": {"missing": 2, "unexpected": 1, "mismatch": 2},
            "by_severity": {"error": 2, "warning": 3},
            "requiring_action": 4
        },
        "findings": [...]
    }
    ```
    """
    if not inventory_subsystem:
        raise HTTPException(status_code=503, detail="Inventory subsystem not initialized")

    try:
        engine = inventory_subsystem.get("reconciliation_engine")
        report = engine.generate_reconciliation_report()
        return report
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/inventory/completeness")
async def get_inventory_completeness():
    """Get inventory data completeness and consistency report."""
    if not inventory_subsystem:
        raise HTTPException(status_code=503, detail="Inventory subsystem not initialized")

    try:
        engine = inventory_subsystem.get("reconciliation_engine")
        report = engine.validate_completeness()
        return report
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/inventory/coverage/{region}")
async def get_coverage_summary(region: str):
    """Get satellite coverage summary for a region."""
    if not inventory_subsystem:
        raise HTTPException(status_code=503, detail="Inventory subsystem not initialized")

    try:
        db = inventory_subsystem.get("inventory_db")
        coverage = db.get_coverage_summary(region)
        return coverage
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


# ============================================================================
# Observability Endpoints
# ============================================================================

@router.get("/observability/metrics-export")
async def export_prometheus_metrics():
    """
    Export metrics in Prometheus text format.
    
    Can be scraped by Prometheus at this endpoint.
    """
    if not observability_subsystem:
        raise HTTPException(status_code=503, detail="Observability subsystem not initialized")

    try:
        metrics = observability_subsystem.get("metrics")
        if not metrics:
            return {"message": "No metrics available"}

        prometheus_format = metrics.get_prometheus_format()
        return JSONResponse(content=prometheus_format)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/observability/config")
async def get_observability_config():
    """Get observability configuration."""
    if not observability_subsystem:
        raise HTTPException(status_code=503, detail="Observability subsystem not initialized")

    try:
        config = observability_subsystem.get("config")
        return config.to_dict()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


def initialize_assurance_routes(
    assurance,
    observability,
    inventory
):
    """
    Initialize assurance routes with subsystem references.
    
    Args:
        assurance: Assurance subsystem
        observability: Observability subsystem
        inventory: Inventory subsystem
    """
    global assurance_subsystem, observability_subsystem, inventory_subsystem
    assurance_subsystem = assurance
    observability_subsystem = observability
    inventory_subsystem = inventory
