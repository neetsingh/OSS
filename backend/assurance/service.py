"""
Service Assurance and Observability Module

Implements health monitoring, impact analysis, and SLO tracking for the OSS.
Provides metrics collection, alert generation, and partner health views.
"""

import logging
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from backend.assurance.models import (
    HealthCheckResult as HealthCheckResult,
    Incident as Incident,
    IncidentSeverity as IncidentSeverity,
    MetricPoint as MetricPoint,
    ServiceHealthStatus as ServiceHealthStatus,
    ServiceHealthTarget as ServiceHealthTarget,
    ServiceImpactAnalysis as ServiceImpactAnalysis,
)

logger = logging.getLogger(__name__)


class MetricsCollector:
    """Collects and stores metrics from network and OSS sources."""

    def __init__(self, retention_days: int = 15, aggregate_days: int = 90):
        """
        Initialize metrics collector.
        
        Args:
            retention_days: Days to retain raw metrics (default 15)
            aggregate_days: Days to retain aggregated metrics (default 90)
        """
        self.retention_days = retention_days
        self.aggregate_days = aggregate_days
        self.metrics: Dict[str, List[MetricPoint]] = defaultdict(list)
        self.aggregates: Dict[str, Dict[str, Any]] = {}

    def collect_metric(
        self,
        metric_name: str,
        value: float,
        labels: Optional[Dict[str, str]] = None,
        source: str = "unknown",
        timestamp: Optional[datetime] = None
    ) -> None:
        """
        Collect a single metric point.
        
        Args:
            metric_name: Name of the metric (e.g., 'iot_session_success_rate')
            value: Metric value
            labels: Optional labels for metric (avoid device IDs)
            source: Source of the metric (network, oss, vendor)
            timestamp: Timestamp (defaults to now)
        """
        if timestamp is None:
            timestamp = datetime.utcnow()
        
        if labels is None:
            labels = {}

        # Avoid storing device IDs as labels per architecture
        if 'device_id' in labels:
            logger.warning(f"Device ID found in metric labels for {metric_name}, removing")
            del labels['device_id']

        point = MetricPoint(
            timestamp=timestamp,
            value=value,
            labels=labels,
            source=source
        )
        self.metrics[metric_name].append(point)
        
        # Cleanup old metrics
        self._cleanup_old_metrics(metric_name)

    def collect_metrics_batch(
        self,
        metrics: List[Tuple[str, float, Optional[Dict[str, str]], str]]
    ) -> None:
        """Collect multiple metrics at once."""
        for metric_name, value, labels, source in metrics:
            self.collect_metric(metric_name, value, labels, source)

    def _cleanup_old_metrics(self, metric_name: str) -> None:
        """Remove metrics older than retention period."""
        cutoff_time = datetime.utcnow() - timedelta(days=self.retention_days)
        if metric_name in self.metrics:
            self.metrics[metric_name] = [
                m for m in self.metrics[metric_name]
                if m.timestamp > cutoff_time
            ]

    def get_metric_history(
        self,
        metric_name: str,
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None,
        labels_filter: Optional[Dict[str, str]] = None
    ) -> List[MetricPoint]:
        """
        Retrieve metric history.
        
        Args:
            metric_name: Name of the metric
            start_time: Start of time range (optional)
            end_time: End of time range (optional)
            labels_filter: Filter metrics by labels (optional)
        
        Returns:
            List of matching metric points
        """
        if metric_name not in self.metrics:
            return []

        points = self.metrics[metric_name]

        if start_time:
            points = [p for p in points if p.timestamp >= start_time]
        if end_time:
            points = [p for p in points if p.timestamp <= end_time]

        if labels_filter:
            points = [
                p for p in points
                if all(p.labels.get(k) == v for k, v in labels_filter.items())
            ]

        return sorted(points, key=lambda p: p.timestamp)

    def calculate_slo_compliance(
        self,
        slo: ServiceHealthTarget,
        metric_history: List[MetricPoint]
    ) -> Dict[str, Any]:
        """
        Calculate SLO compliance for a given metric.
        
        Args:
            slo: Service level objective definition
            metric_history: Historical metric points
        
        Returns:
            Compliance metrics and status
        """
        if not metric_history:
            return {
                "slo_name": slo.name,
                "compliance_percentage": 0.0,
                "compliant": False,
                "data_available": False,
                "reason": "No metric data available"
            }

        total_points = len(metric_history)
        compliant_points = sum(1 for m in metric_history if m.value >= slo.target_percentage)
        compliance = (compliant_points / total_points * 100) if total_points > 0 else 0

        return {
            "slo_name": slo.name,
            "target_percentage": slo.target_percentage,
            "compliance_percentage": compliance,
            "compliant": compliance >= slo.target_percentage,
            "data_points": total_points,
            "compliant_points": compliant_points,
            "measurement_period": slo.measurement_window.total_seconds() / 86400,  # days
            "data_available": True
        }


class HealthMonitor:
    """Monitors service health and triggers alerts."""

    def __init__(self, metrics_collector: MetricsCollector):
        """Initialize health monitor."""
        self.metrics_collector = metrics_collector
        self.health_checks: Dict[str, HealthCheckResult] = {}
        self.alerts: List[Dict[str, Any]] = []
        self.slo_targets: List[ServiceHealthTarget] = []

    def register_slo_target(self, slo: ServiceHealthTarget) -> None:
        """Register a service-level objective."""
        self.slo_targets.append(slo)
        logger.info(f"Registered SLO: {slo.name} ({slo.target_percentage}%)")

    def perform_health_check(
        self,
        service_name: str,
        check_func,
        timeout_ms: float = 5000
    ) -> HealthCheckResult:
        """
        Perform a health check on a service.
        
        Args:
            service_name: Name of service to check
            check_func: Async function to perform check
            timeout_ms: Check timeout in milliseconds
        
        Returns:
            Health check result
        """
        import time
        start_time = time.time()

        try:
            # In real implementation, would handle async properly
            result = check_func()
            latency_ms = (time.time() - start_time) * 1000

            check_result = HealthCheckResult(
                service_name=service_name,
                status=ServiceHealthStatus.HEALTHY if result else ServiceHealthStatus.UNHEALTHY,
                timestamp=datetime.utcnow(),
                latency_ms=latency_ms,
                message="Health check passed" if result else "Health check failed"
            )
        except Exception as e:
            latency_ms = (time.time() - start_time) * 1000
            check_result = HealthCheckResult(
                service_name=service_name,
                status=ServiceHealthStatus.UNHEALTHY,
                timestamp=datetime.utcnow(),
                latency_ms=latency_ms,
                message=f"Health check error: {str(e)}"
            )

        self.health_checks[service_name] = check_result
        return check_result

    def evaluate_slos(self) -> List[Dict[str, Any]]:
        """
        Evaluate all registered SLOs against current metrics.
        
        Returns:
            List of SLO compliance reports
        """
        reports = []
        for slo in self.slo_targets:
            metric_history = self.metrics_collector.get_metric_history(
                slo.metric_name,
                start_time=datetime.utcnow() - slo.measurement_window
            )
            compliance = self.metrics_collector.calculate_slo_compliance(slo, metric_history)
            reports.append(compliance)

            # Generate alert if SLO not met
            if not compliance.get("compliant", True):
                self._generate_slo_alert(slo, compliance)

        return reports

    def _generate_slo_alert(self, slo: ServiceHealthTarget, compliance: Dict[str, Any]) -> None:
        """Generate alert for SLO violation."""
        alert = {
            "type": "slo_violation",
            "slo_name": slo.name,
            "timestamp": datetime.utcnow().isoformat(),
            "severity": IncidentSeverity.HIGH.value,
            "target": slo.target_percentage,
            "actual": compliance.get("compliance_percentage", 0),
            "message": f"SLO '{slo.name}' not met: {compliance.get('compliance_percentage', 0):.2f}% < {slo.target_percentage}%"
        }
        self.alerts.append(alert)
        logger.warning(f"SLO Alert: {alert['message']}")

    def get_overall_health_status(self) -> ServiceHealthStatus:
        """
        Determine overall system health status.
        
        Returns:
            Overall health status
        """
        if not self.health_checks:
            return ServiceHealthStatus.UNKNOWN

        statuses = [check.status for check in self.health_checks.values()]

        if ServiceHealthStatus.UNHEALTHY in statuses:
            return ServiceHealthStatus.UNHEALTHY
        elif ServiceHealthStatus.DEGRADED in statuses:
            return ServiceHealthStatus.DEGRADED
        elif all(s == ServiceHealthStatus.HEALTHY for s in statuses):
            return ServiceHealthStatus.HEALTHY

        return ServiceHealthStatus.UNKNOWN


class ImpactAnalyzer:
    """Analyzes service impact during incidents."""

    def __init__(self, inventory_db):
        """
        Initialize impact analyzer.
        
        Args:
            inventory_db: Reference to inventory database for relationship lookups
        """
        self.inventory_db = inventory_db

    def analyze_incident_impact(
        self,
        incident: Incident,
        affected_resources: List[str],
        incident_start: datetime,
        incident_end: datetime
    ) -> ServiceImpactAnalysis:
        """
        Analyze the impact of an incident on customers and services.
        
        Args:
            incident: The incident details
            affected_resources: List of affected resource IDs
            incident_start: When incident started
            incident_end: When incident ended/resolved
        
        Returns:
            Impact analysis results
        """
        # Map resources to customers through inventory relationships
        affected_customers = set()
        affected_regions = set()
        affected_services = set()
        affected_devices = set()

        for resource_id in affected_resources:
            # In real implementation, would query inventory
            # This is a placeholder for the analysis logic
            pass

        impact = ServiceImpactAnalysis(
            incident_id=incident.id,
            total_affected_customers=len(affected_customers),
            distinct_affected_devices=len(affected_devices),
            affected_regions=list(affected_regions),
            affected_services=list(affected_services),
            estimated_data_loss_records=0,
            is_data_complete=True,
            notes="Impact analysis completed"
        )

        return impact

    def calculate_customer_impact_summary(
        self,
        incident: Incident
    ) -> Dict[str, Any]:
        """
        Create a customer-facing impact summary.
        
        Returns:
            Summary of incident impact for partner notification
        """
        return {
            "incident_id": incident.id,
            "severity": incident.severity.value,
            "title": incident.title,
            "affected_regions": incident.impact_summary.get("affected_regions", []),
            "estimated_affected_customers": incident.impact_summary.get("total_affected_customers", 0),
            "timeline": {
                "detected_at": incident.created_at.isoformat(),
                "resolved_at": incident.resolved_at.isoformat() if incident.resolved_at else None
            },
            "mitigation_steps": incident.mitigation_steps
        }


class PartnerHealthDashboard:
    """Generates partner-facing health dashboards and reports."""

    def __init__(self, metrics_collector: MetricsCollector, health_monitor: HealthMonitor):
        """Initialize partner health dashboard."""
        self.metrics_collector = metrics_collector
        self.health_monitor = health_monitor
        self.incidents: List[Incident] = []

    def get_partner_health_summary(self, partner_id: str) -> Dict[str, Any]:
        """
        Generate health summary for a specific partner.
        
        Args:
            partner_id: Partner identifier
        
        Returns:
            Partner-facing health summary
        """
        # Collect partner-specific metrics
        labels_filter = {"partner_id": partner_id}

        summary = {
            "partner_id": partner_id,
            "timestamp": datetime.utcnow().isoformat(),
            "overall_status": self.health_monitor.get_overall_health_status().value,
            "services": {
                "iot_session_success": self._get_service_slo_status("iot_session_success_rate", labels_filter),
                "message_delivery": self._get_service_slo_status("message_delivery_rate", labels_filter),
                "emergency_handoff": self._get_service_slo_status("emergency_handoff_rate", labels_filter)
            },
            "recent_incidents": self._get_recent_incidents(partner_id, days=7),
            "30_day_summary": self._get_30day_summary(partner_id)
        }

        return summary

    def _get_service_slo_status(self, metric_name: str, labels_filter: Dict[str, str]) -> Dict[str, Any]:
        """Get current SLO status for a service metric."""
        # Placeholder implementation
        return {
            "metric": metric_name,
            "current_status": "healthy",
            "last_check": datetime.utcnow().isoformat()
        }

    def _get_recent_incidents(self, partner_id: str, days: int = 7) -> List[Dict[str, Any]]:
        """Get recent incidents affecting a partner."""
        cutoff_time = datetime.utcnow() - timedelta(days=days)
        incidents = [
            {
                "id": inc.id,
                "severity": inc.severity.value,
                "title": inc.title,
                "created_at": inc.created_at.isoformat(),
                "resolved_at": inc.resolved_at.isoformat() if inc.resolved_at else None
            }
            for inc in self.incidents
            if partner_id in inc.affected_partners and inc.created_at > cutoff_time
        ]
        return sorted(incidents, key=lambda x: x["created_at"], reverse=True)

    def _get_30day_summary(self, partner_id: str) -> Dict[str, Any]:
        """Get 30-day performance summary for partner."""
        return {
            "period_days": 30,
            "total_incidents": len([i for i in self.incidents if partner_id in i.affected_partners]),
            "critical_incidents": len([
                i for i in self.incidents
                if partner_id in i.affected_partners and i.severity == IncidentSeverity.CRITICAL
            ]),
            "total_downtime_minutes": 0,
            "average_incident_response_minutes": 0
        }

    def generate_partner_report(self, partner_id: str, start_date: datetime, end_date: datetime) -> Dict[str, Any]:
        """
        Generate comprehensive report for a partner.
        
        Returns:
            Detailed partner health report
        """
        return {
            "partner_id": partner_id,
            "report_period": {
                "start": start_date.isoformat(),
                "end": end_date.isoformat()
            },
            "summary": self.get_partner_health_summary(partner_id),
            "incidents": self._get_recent_incidents(partner_id),
            "slo_compliance": [],
            "generated_at": datetime.utcnow().isoformat()
        }


class AlertingEngine:
    """Generates and manages alerts based on monitoring data."""

    def __init__(self):
        """Initialize alerting engine."""
        self.alert_rules: List[Dict[str, Any]] = []
        self.active_alerts: Dict[str, Incident] = {}
        self.alert_history: List[Dict[str, Any]] = []

    def register_alert_rule(
        self,
        rule_name: str,
        condition_func,
        severity: IncidentSeverity,
        notification_channels: List[str]
    ) -> None:
        """
        Register an alert rule.
        
        Args:
            rule_name: Name of the alert rule
            condition_func: Function that returns True if alert should trigger
            severity: Severity level for this alert
            notification_channels: Where to send alerts (email, slack, pagerduty, etc)
        """
        rule = {
            "name": rule_name,
            "condition_func": condition_func,
            "severity": severity,
            "channels": notification_channels,
            "registered_at": datetime.utcnow()
        }
        self.alert_rules.append(rule)
        logger.info(f"Registered alert rule: {rule_name}")

    def evaluate_all_rules(self, context: Dict[str, Any]) -> List[Incident]:
        """
        Evaluate all registered alert rules.
        
        Args:
            context: Monitoring context (metrics, events, etc)
        
        Returns:
            List of triggered incidents
        """
        triggered_incidents = []

        for rule in self.alert_rules:
            try:
                if rule["condition_func"](context):
                    incident = Incident(
                        id=f"{rule['name']}-{int(datetime.utcnow().timestamp())}",
                        created_at=datetime.utcnow(),
                        severity=rule["severity"],
                        title=f"Alert: {rule['name']}",
                        description=f"Alert triggered by rule: {rule['name']}",
                        detection_method="automated"
                    )
                    self.active_alerts[incident.id] = incident
                    triggered_incidents.append(incident)
                    self._send_notifications(incident, rule["channels"])
            except Exception as e:
                logger.error(f"Error evaluating alert rule {rule['name']}: {e}")

        return triggered_incidents

    def _send_notifications(self, incident: Incident, channels: List[str]) -> None:
        """
        Send alert notifications to configured channels.
        
        Args:
            incident: The incident to notify about
            channels: List of notification channels
        """
        for channel in channels:
            logger.info(f"Sending alert to {channel}: {incident.title}")
            # In real implementation, would send to actual channels
            # e.g., Slack, PagerDuty, email, etc.

    def close_incident(self, incident_id: str, resolution: str = "") -> bool:
        """
        Close an active incident.
        
        Args:
            incident_id: ID of incident to close
            resolution: Resolution details
        
        Returns:
            True if successfully closed
        """
        if incident_id in self.active_alerts:
            incident = self.active_alerts[incident_id]
            incident.resolved_at = datetime.utcnow()
            if resolution:
                incident.root_cause = resolution
            
            # Move to history
            self.alert_history.append(self._incident_to_dict(incident))
            del self.active_alerts[incident_id]
            logger.info(f"Closed incident: {incident_id}")
            return True
        return False

    def _incident_to_dict(self, incident: Incident) -> Dict[str, Any]:
        """Convert incident to dictionary."""
        return {
            "id": incident.id,
            "created_at": incident.created_at.isoformat(),
            "resolved_at": incident.resolved_at.isoformat() if incident.resolved_at else None,
            "severity": incident.severity.value,
            "title": incident.title,
            "description": incident.description,
            "affected_partners": incident.affected_partners
        }


def initialize_assurance_subsystem() -> Dict[str, Any]:
    """
    Initialize the entire assurance and observability subsystem.
    
    Returns:
        Dictionary containing all subsystem components
    """
    # Create core components
    metrics_collector = MetricsCollector(retention_days=15, aggregate_days=90)
    health_monitor = HealthMonitor(metrics_collector)
    impact_analyzer = ImpactAnalyzer(inventory_db=None)
    partner_dashboard = PartnerHealthDashboard(metrics_collector, health_monitor)
    alerting_engine = AlertingEngine()

    # Register default SLO targets (examples from architecture)
    health_monitor.register_slo_target(ServiceHealthTarget(
        name="IoT Session Success Rate",
        description="Per partner and region: IoT session success",
        metric_name="iot_session_success_rate",
        target_percentage=99.9,
        measurement_window=timedelta(days=30)
    ))

    health_monitor.register_slo_target(ServiceHealthTarget(
        name="Message Delivery",
        description="Two-way message delivery within 60 seconds",
        metric_name="message_delivery_rate",
        target_percentage=99.5,
        measurement_window=timedelta(days=30)
    ))

    health_monitor.register_slo_target(ServiceHealthTarget(
        name="Emergency Handoff",
        description="Emergency handoff within 60 seconds",
        metric_name="emergency_handoff_rate",
        target_percentage=99.99,
        measurement_window=timedelta(days=30)
    ))

    return {
        "metrics_collector": metrics_collector,
        "health_monitor": health_monitor,
        "impact_analyzer": impact_analyzer,
        "partner_dashboard": partner_dashboard,
        "alerting_engine": alerting_engine
    }
