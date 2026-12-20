"""Data models for the assurance subsystem."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from typing import Any, Dict, List, Optional


class ServiceHealthStatus(Enum):
    """Service health status enumeration."""
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNHEALTHY = "unhealthy"
    UNKNOWN = "unknown"


class IncidentSeverity(Enum):
    """Incident severity levels."""
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INFO = "info"


@dataclass
class MetricPoint:
    """Single metric data point."""
    timestamp: datetime
    value: float
    labels: Dict[str, str] = field(default_factory=dict)
    source: str = "unknown"


@dataclass
class ServiceHealthTarget:
    """Service-level objective (SLO) target."""
    name: str
    description: str
    metric_name: str
    target_percentage: float  # e.g., 99.9
    measurement_window: timedelta
    region: Optional[str] = None
    partner_id: Optional[str] = None


@dataclass
class HealthCheckResult:
    """Result of a health check operation."""
    service_name: str
    status: ServiceHealthStatus
    timestamp: datetime
    latency_ms: float
    message: str
    details: Dict[str, Any] = field(default_factory=dict)


@dataclass
class Incident:
    """Represents an infrastructure or service incident."""
    id: str
    created_at: datetime
    severity: IncidentSeverity
    title: str
    description: str
    affected_resources: List[str] = field(default_factory=list)
    affected_partners: List[str] = field(default_factory=list)
    affected_customers: List[str] = field(default_factory=list)
    root_cause: Optional[str] = None
    mitigation_steps: List[str] = field(default_factory=list)
    resolved_at: Optional[datetime] = None
    detection_method: str = "unknown"  # manual, automated, alert
    impact_summary: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ServiceImpactAnalysis:
    """Analysis of service impact during an incident."""
    incident_id: str
    total_affected_customers: int
    distinct_affected_devices: int
    affected_regions: List[str]
    affected_services: List[str]
    estimated_data_loss_records: int
    is_data_complete: bool
    analysis_time: datetime = field(default_factory=datetime.utcnow)
    notes: str = ""

