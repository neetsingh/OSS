"""
Tests for Service Assurance and Observability Module

Tests metrics collection, health monitoring, SLO compliance,
incident management, and partner dashboards.
"""

import pytest
from datetime import datetime, timedelta
from backend.assurance.service import (
    MetricsCollector,
    HealthMonitor,
    ServiceHealthStatus,
    HealthCheckResult,
    ServiceHealthTarget,
    Incident,
    IncidentSeverity,
    AlertingEngine,
    PartnerHealthDashboard,
    initialize_assurance_subsystem
)
from backend.core.observability import (
    StructuredLogger,
    MetricsExporter,
    TraceCollector,
    initialize_observability
)
from backend.inventory.service import (
    InventoryDatabase,
    InventoryRecord,
    ResourceType,
    ResourceState,
    ReconciliationEngine,
    initialize_inventory_subsystem
)


class TestMetricsCollector:
    """Test suite for MetricsCollector."""

    def test_collect_single_metric(self):
        """Test collecting a single metric."""
        collector = MetricsCollector()
        collector.collect_metric("test_metric", 42.5)
        
        history = collector.get_metric_history("test_metric")
        assert len(history) == 1
        assert history[0].value == 42.5

    def test_collect_multiple_metrics(self):
        """Test collecting multiple metrics at once."""
        collector = MetricsCollector()
        metrics = [
            ("metric_1", 10.0, {"label1": "value1"}, "source1"),
            ("metric_2", 20.0, {"label2": "value2"}, "source2"),
            ("metric_1", 15.0, {"label1": "value1"}, "source1"),
        ]
        collector.collect_metrics_batch(metrics)
        
        assert len(collector.get_metric_history("metric_1")) == 2
        assert len(collector.get_metric_history("metric_2")) == 1

    def test_device_id_filtering(self):
        """Test that device IDs are filtered from metric labels."""
        collector = MetricsCollector()
        labels = {"device_id": "device_123", "region": "US"}
        
        # Suppress logging warning
        collector.collect_metric("test", 1.0, labels)
        
        history = collector.get_metric_history("test")
        assert "device_id" not in history[0].labels
        assert history[0].labels.get("region") == "US"

    def test_metric_retention(self):
        """Test that old metrics are cleaned up."""
        collector = MetricsCollector(retention_days=7)
        old_time = datetime.utcnow() - timedelta(days=10)
        
        collector.collect_metric("old_metric", 1.0, timestamp=old_time)
        collector.collect_metric("new_metric", 2.0)
        
        old_history = collector.get_metric_history("old_metric")
        assert len(old_history) == 0

    def test_calculate_slo_compliance(self):
        """Test SLO compliance calculation."""
        from backend.assurance.service import MetricPoint
        
        collector = MetricsCollector()
        slo = ServiceHealthTarget(
            name="test_slo",
            description="Test SLO",
            metric_name="test_metric",
            target_percentage=99.5,
            measurement_window=timedelta(days=30)
        )
        
        # Create metric history with mostly compliant values
        metrics = [MetricPoint(datetime.utcnow(), 99.8) for _ in range(5)]
        metrics.append(MetricPoint(datetime.utcnow(), 99.6))
        metrics.append(MetricPoint(datetime.utcnow(), 99.7))
        
        compliance = collector.calculate_slo_compliance(slo, metrics)
        
        assert compliance["compliant"] is True
        assert compliance["compliance_percentage"] >= 99.5

    def test_metric_filtering_by_labels(self):
        """Test filtering metrics by labels."""
        collector = MetricsCollector()
        
        collector.collect_metric("service_latency", 100.0, {"service": "api", "region": "us-west"})
        collector.collect_metric("service_latency", 150.0, {"service": "db", "region": "us-west"})
        collector.collect_metric("service_latency", 120.0, {"service": "api", "region": "us-east"})
        
        filtered = collector.get_metric_history(
            "service_latency",
            labels_filter={"service": "api"}
        )
        
        assert len(filtered) == 2
        assert all(m.labels["service"] == "api" for m in filtered)


class TestHealthMonitor:
    """Test suite for HealthMonitor."""

    def test_perform_health_check_success(self):
        """Test successful health check."""
        collector = MetricsCollector()
        monitor = HealthMonitor(collector)
        
        def check_func():
            return True
        
        result = monitor.perform_health_check("test_service", check_func)
        
        assert result.status == ServiceHealthStatus.HEALTHY
        assert result.service_name == "test_service"
        assert result.latency_ms >= 0

    def test_perform_health_check_failure(self):
        """Test failed health check."""
        collector = MetricsCollector()
        monitor = HealthMonitor(collector)
        
        def check_func():
            raise Exception("Service is down")
        
        result = monitor.perform_health_check("failing_service", check_func)
        
        assert result.status == ServiceHealthStatus.UNHEALTHY
        assert "error" in result.message.lower()

    def test_register_and_evaluate_slo(self):
        """Test SLO registration and evaluation."""
        collector = MetricsCollector()
        monitor = HealthMonitor(collector)
        
        slo = ServiceHealthTarget(
            name="test_slo",
            description="Test SLO",
            metric_name="test_metric",
            target_percentage=99.0,
            measurement_window=timedelta(days=30)
        )
        
        monitor.register_slo_target(slo)
        assert len(monitor.slo_targets) == 1

    def test_overall_health_status_healthy(self):
        """Test overall health status when all services are healthy."""
        collector = MetricsCollector()
        monitor = HealthMonitor(collector)
        
        def check_func():
            return True
        
        monitor.perform_health_check("service1", check_func)
        monitor.perform_health_check("service2", check_func)
        
        status = monitor.get_overall_health_status()
        assert status == ServiceHealthStatus.HEALTHY

    def test_overall_health_status_unhealthy(self):
        """Test overall health status when any service is unhealthy."""
        collector = MetricsCollector()
        monitor = HealthMonitor(collector)
        
        def healthy():
            return True
        
        def unhealthy():
            raise Exception("Service down")
        
        monitor.perform_health_check("service1", healthy)
        monitor.perform_health_check("service2", unhealthy)
        
        status = monitor.get_overall_health_status()
        assert status == ServiceHealthStatus.UNHEALTHY


class TestAlertingEngine:
    """Test suite for AlertingEngine."""

    def test_register_alert_rule(self):
        """Test registering an alert rule."""
        engine = AlertingEngine()
        
        def condition(ctx):
            return ctx.get("error_rate", 0) > 0.05
        
        engine.register_alert_rule(
            "high_error_rate",
            condition,
            IncidentSeverity.HIGH,
            ["slack", "email"]
        )
        
        assert len(engine.alert_rules) == 1

    def test_evaluate_alert_rule_triggers(self):
        """Test that alert rule triggers when condition is met."""
        engine = AlertingEngine()
        
        def condition(ctx):
            return ctx.get("cpu_usage", 0) > 90
        
        engine.register_alert_rule(
            "high_cpu",
            condition,
            IncidentSeverity.CRITICAL,
            ["pagerduty"]
        )
        
        context = {"cpu_usage": 95}
        incidents = engine.evaluate_all_rules(context)
        
        assert len(incidents) == 1
        assert incidents[0].severity == IncidentSeverity.CRITICAL

    def test_evaluate_alert_rule_does_not_trigger(self):
        """Test that alert rule doesn't trigger when condition is not met."""
        engine = AlertingEngine()
        
        def condition(ctx):
            return ctx.get("cpu_usage", 0) > 90
        
        engine.register_alert_rule(
            "high_cpu",
            condition,
            IncidentSeverity.HIGH,
            ["slack"]
        )
        
        context = {"cpu_usage": 50}
        incidents = engine.evaluate_all_rules(context)
        
        assert len(incidents) == 0

    def test_close_incident(self):
        """Test closing an active incident."""
        engine = AlertingEngine()
        
        incident = Incident(
            id="test-incident-1",
            created_at=datetime.utcnow(),
            severity=IncidentSeverity.HIGH,
            title="Test Incident",
            description="Test incident description"
        )
        
        engine.active_alerts[incident.id] = incident
        
        result = engine.close_incident(incident.id, "Issue resolved")
        
        assert result is True
        assert incident.id not in engine.active_alerts
        assert len(engine.alert_history) == 1


class TestPartnerHealthDashboard:
    """Test suite for PartnerHealthDashboard."""

    def test_get_partner_health_summary(self):
        """Test generating partner health summary."""
        collector = MetricsCollector()
        monitor = HealthMonitor(collector)
        dashboard = PartnerHealthDashboard(collector, monitor)
        
        summary = dashboard.get_partner_health_summary("partner_123")
        
        assert summary["partner_id"] == "partner_123"
        assert "overall_status" in summary
        assert "services" in summary
        assert "recent_incidents" in summary

    def test_get_30day_summary(self):
        """Test 30-day performance summary."""
        collector = MetricsCollector()
        monitor = HealthMonitor(collector)
        dashboard = PartnerHealthDashboard(collector, monitor)
        
        summary_30d = dashboard._get_30day_summary("partner_123")
        
        assert summary_30d["period_days"] == 30
        assert "total_incidents" in summary_30d
        assert "critical_incidents" in summary_30d

    def test_generate_partner_report(self):
        """Test generating comprehensive partner report."""
        collector = MetricsCollector()
        monitor = HealthMonitor(collector)
        dashboard = PartnerHealthDashboard(collector, monitor)
        
        start = datetime.utcnow() - timedelta(days=30)
        end = datetime.utcnow()
        
        report = dashboard.generate_partner_report("partner_123", start, end)
        
        assert report["partner_id"] == "partner_123"
        assert report["report_period"]["start"] == start.isoformat()
        assert "summary" in report
        assert "incidents" in report


class TestInventoryAndReconciliation:
    """Test suite for inventory management and reconciliation."""

    def test_add_inventory_record(self):
        """Test adding inventory record."""
        db = InventoryDatabase()
        
        record = InventoryRecord(
            resource_id="sat_001",
            resource_type=ResourceType.SATELLITE,
            name="Satellite 1",
            state=ResourceState.ACTIVE
        )
        
        db.add_record(record)
        
        retrieved = db.get_record("sat_001")
        assert retrieved is not None
        assert retrieved.name == "Satellite 1"

    def test_get_records_by_type(self):
        """Test filtering records by type."""
        db = InventoryDatabase()
        
        db.add_record(InventoryRecord(
            resource_id="sat_001",
            resource_type=ResourceType.SATELLITE,
            name="Satellite 1"
        ))
        db.add_record(InventoryRecord(
            resource_id="beam_001",
            resource_type=ResourceType.BEAM,
            name="Beam 1"
        ))
        
        satellites = db.get_records_by_type(ResourceType.SATELLITE)
        assert len(satellites) == 1
        assert satellites[0].resource_id == "sat_001"

    def test_reconciliation_find_missing_resource(self):
        """Test reconciliation finds missing resources."""
        db = InventoryDatabase()
        engine = ReconciliationEngine(db)
        
        intended = {
            "sat_001": {"type": "SATELLITE", "state": "active"},
            "beam_001": {"type": "BEAM", "state": "active"}
        }
        observed = {
            "sat_001": {"type": "SATELLITE", "state": "active"}
        }
        
        findings = engine.reconcile_state(observed, intended)
        
        missing = [f for f in findings if f.finding_type == "missing"]
        assert len(missing) == 1
        assert missing[0].resource_id == "beam_001"

    def test_reconciliation_find_unexpected_resource(self):
        """Test reconciliation finds unexpected resources."""
        db = InventoryDatabase()
        engine = ReconciliationEngine(db)
        
        intended = {
            "sat_001": {"type": "SATELLITE", "state": "active"}
        }
        observed = {
            "sat_001": {"type": "SATELLITE", "state": "active"},
            "sat_002": {"type": "SATELLITE", "state": "active"}
        }
        
        findings = engine.reconcile_state(observed, intended)
        
        unexpected = [f for f in findings if f.finding_type == "unexpected"]
        assert len(unexpected) == 1
        assert unexpected[0].resource_id == "sat_002"

    def test_reconciliation_find_state_mismatch(self):
        """Test reconciliation finds state mismatches."""
        db = InventoryDatabase()
        engine = ReconciliationEngine(db)
        
        intended = {
            "sat_001": {"type": "SATELLITE", "state": "active"}
        }
        observed = {
            "sat_001": {"type": "SATELLITE", "state": "degraded"}
        }
        
        findings = engine.reconcile_state(observed, intended)
        
        mismatches = [f for f in findings if f.finding_type == "mismatch"]
        assert len(mismatches) == 1
        assert mismatches[0].expected_state == "active"
        assert mismatches[0].observed_state == "degraded"


class TestObservability:
    """Test suite for observability components."""

    def test_structured_logger(self):
        """Test structured logging."""
        logger = StructuredLogger("test_service")
        # This would normally write to logging, so we just verify it doesn't raise
        logger.log_event("test_event", value=42, source="test")
        logger.log_order_event("order_123", "created", "partner_1")

    def test_metrics_exporter_gauge(self):
        """Test gauge metric export."""
        exporter = MetricsExporter()
        exporter.export_gauge("cpu_usage", 75.5, labels={"host": "server1"})
        
        prometheus_format = exporter.get_prometheus_format()
        assert "cpu_usage" in prometheus_format
        assert "75.5" in prometheus_format

    def test_metrics_exporter_counter(self):
        """Test counter metric export."""
        exporter = MetricsExporter()
        exporter.export_counter("requests_total", 1, labels={"endpoint": "/api/orders"})
        exporter.export_counter("requests_total", 1, labels={"endpoint": "/api/orders"})
        
        prometheus_format = exporter.get_prometheus_format()
        assert "requests_total" in prometheus_format
        assert "2" in prometheus_format

    def test_trace_collector(self):
        """Test distributed tracing."""
        collector = TraceCollector("test_service")
        
        with collector.trace_span("test_operation", attributes={"key": "value"}):
            pass  # Simulate some work
        
        spans = list(collector.traces.values())
        assert len(spans) == 1
        assert spans[0]["operation_name"] == "test_operation"

    def test_observability_initialization(self):
        """Test observability subsystem initialization."""
        components = initialize_observability(
            service_name="test_service",
            enable_prometheus=True,
            enable_traces=True,
            enable_structured_logging=True
        )
        
        assert "metrics" in components
        assert "traces" in components
        assert "logger" in components
        assert "middleware" in components
        assert "config" in components


class TestIntegration:
    """Integration tests combining multiple components."""

    def test_full_assurance_workflow(self):
        """Test complete assurance workflow."""
        # Initialize all subsystems
        assurance = initialize_assurance_subsystem()
        observability = initialize_observability("test_service")
        inventory = initialize_inventory_subsystem()
        
        # Collect some metrics
        metrics = assurance["metrics_collector"]
        metrics.collect_metric(
            "iot_session_success_rate",
            99.8,
            labels={"partner_id": "partner_1", "region": "US"}
        )
        
        # Register SLOs
        health = assurance["health_monitor"]
        health.evaluate_slos()
        
        # Verify subsystems are operational
        assert metrics is not None
        assert health is not None
        assert assurance["impact_analyzer"] is not None

    def test_incident_to_partner_view(self):
        """Test incident flow to partner dashboard."""
        # Create incident
        incident = Incident(
            id="inc_001",
            created_at=datetime.utcnow(),
            severity=IncidentSeverity.HIGH,
            title="Service degradation",
            description="Beam coverage issue",
            affected_partners=["partner_1"],
            affected_customers=["customer_1", "customer_2"]
        )
        
        # Add to dashboard
        collector = MetricsCollector()
        monitor = HealthMonitor(collector)
        dashboard = PartnerHealthDashboard(collector, monitor)
        dashboard.incidents.append(incident)
        
        # Get partner view
        summary = dashboard.get_partner_health_summary("partner_1")
        incidents = dashboard._get_recent_incidents("partner_1")
        
        assert len(incidents) >= 1


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
