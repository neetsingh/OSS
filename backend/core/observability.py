"""
Telemetry and Observability Integration

Integrates OpenTelemetry for metrics, logging, tracing and event collection.
Supports Prometheus for metrics, OTLP traces, and structured logging.
"""

import logging
import json
import os
from typing import Dict, Any, Optional, Callable
from datetime import datetime
from functools import wraps
from contextlib import contextmanager

# In production, these would be installed via requirements
# from opentelemetry import metrics, trace, logs
# from opentelemetry.exporter.prometheus import PrometheusMetricReader
# from opentelemetry.sdk.metrics import MeterProvider
# from opentelemetry.sdk.trace import TracerProvider
# from opentelemetry.sdk.trace.export import BatchSpanProcessor

logger = logging.getLogger(__name__)


class StructuredLogger:
    """Structured logging for event and observability data."""

    def __init__(self, name: str):
        """Initialize structured logger."""
        self.logger = logging.getLogger(name)

    def log_event(
        self,
        event_type: str,
        level: str = "INFO",
        **fields
    ) -> None:
        """
        Log a structured event.
        
        Args:
            event_type: Type of event (order_created, incident_detected, etc)
            level: Log level (DEBUG, INFO, WARNING, ERROR, CRITICAL)
            **fields: Additional fields to include in log
        """
        event = {
            "timestamp": datetime.utcnow().isoformat(),
            "event_type": event_type,
            **fields
        }

        log_method = getattr(self.logger, level.lower(), self.logger.info)
        log_method(json.dumps(event))

    def log_order_event(
        self,
        order_id: str,
        event: str,
        partner_id: str,
        **details
    ) -> None:
        """Log an order-related event."""
        self.log_event(
            "order_event",
            order_id=order_id,
            event=event,
            partner_id=partner_id,
            **details
        )

    def log_health_event(
        self,
        service_name: str,
        status: str,
        latency_ms: float,
        **details
    ) -> None:
        """Log a health check event."""
        self.log_event(
            "health_check",
            service_name=service_name,
            status=status,
            latency_ms=latency_ms,
            **details
        )

    def log_metric_event(
        self,
        metric_name: str,
        value: float,
        region: Optional[str] = None,
        partner_id: Optional[str] = None,
        **labels
    ) -> None:
        """Log a metric collection event."""
        self.log_event(
            "metric_collected",
            metric_name=metric_name,
            value=value,
            region=region,
            partner_id=partner_id,
            **labels
        )

    def log_incident(
        self,
        incident_id: str,
        severity: str,
        title: str,
        affected_partners: list,
        **details
    ) -> None:
        """Log an incident event."""
        self.log_event(
            "incident_detected",
            level="ERROR" if severity == "critical" else "WARNING",
            incident_id=incident_id,
            severity=severity,
            title=title,
            affected_partners=affected_partners,
            **details
        )


class MetricsExporter:
    """Exports metrics to Prometheus format."""

    def __init__(self):
        """Initialize metrics exporter."""
        self.metrics: Dict[str, Any] = {}

    def export_gauge(
        self,
        name: str,
        value: float,
        labels: Optional[Dict[str, str]] = None,
        help_text: str = ""
    ) -> None:
        """
        Export a gauge metric (can go up and down).
        
        Args:
            name: Metric name
            value: Current value
            labels: Optional metric labels
            help_text: Help text for the metric
        """
        if name not in self.metrics:
            self.metrics[name] = {
                "type": "gauge",
                "help": help_text,
                "samples": []
            }
        
        self.metrics[name]["samples"].append({
            "name": name,
            "labels": labels or {},
            "value": value,
            "timestamp": datetime.utcnow().timestamp()
        })

    def export_counter(
        self,
        name: str,
        value: float,
        labels: Optional[Dict[str, str]] = None,
        help_text: str = ""
    ) -> None:
        """
        Export a counter metric (always increases).
        
        Args:
            name: Metric name
            value: Increment value
            labels: Optional metric labels
            help_text: Help text for the metric
        """
        if name not in self.metrics:
            self.metrics[name] = {
                "type": "counter",
                "help": help_text,
                "total": 0,
                "samples": []
            }
        
        self.metrics[name]["total"] += value
        self.metrics[name]["samples"].append({
            "name": name,
            "labels": labels or {},
            "value": self.metrics[name]["total"],
            "timestamp": datetime.utcnow().timestamp()
        })

    def export_histogram(
        self,
        name: str,
        value: float,
        buckets: Optional[list] = None,
        labels: Optional[Dict[str, str]] = None,
        help_text: str = ""
    ) -> None:
        """
        Export a histogram metric (distribution of values).
        
        Args:
            name: Metric name
            value: Observation value
            buckets: Bucket boundaries
            labels: Optional metric labels
            help_text: Help text for the metric
        """
        if name not in self.metrics:
            self.metrics[name] = {
                "type": "histogram",
                "help": help_text,
                "buckets": buckets or [0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0],
                "observations": []
            }
        
        self.metrics[name]["observations"].append({
            "value": value,
            "labels": labels or {},
            "timestamp": datetime.utcnow().timestamp()
        })

    def get_prometheus_format(self) -> str:
        """
        Export metrics in Prometheus text format.
        
        Returns:
            Prometheus format string
        """
        lines = []
        
        for metric_name, metric_data in self.metrics.items():
            lines.append(f"# HELP {metric_name} {metric_data.get('help', '')}")
            lines.append(f"# TYPE {metric_name} {metric_data['type']}")
            
            for sample in metric_data.get("samples", []):
                labels_str = ",".join(
                    f'{k}="{v}"' for k, v in sample.get("labels", {}).items()
                ) if sample.get("labels") else ""
                
                if labels_str:
                    lines.append(f'{metric_name}{{{labels_str}}} {sample["value"]}')
                else:
                    lines.append(f'{metric_name} {sample["value"]}')
        
        return "\n".join(lines)


class TraceCollector:
    """Records process-local legacy spans; distributed OTLP tracing is configured separately."""

    def __init__(self, service_name: str):
        """
        Initialize trace collector.
        
        Args:
            service_name: Name of the service generating traces
        """
        self.service_name = service_name
        self.traces: Dict[str, Dict[str, Any]] = {}
        self.span_stack: list = []

    @contextmanager
    def trace_span(
        self,
        operation_name: str,
        attributes: Optional[Dict[str, str]] = None,
        parent_span_id: Optional[str] = None
    ):
        """
        Create a trace span context.
        
        Args:
            operation_name: Name of the operation
            attributes: Additional span attributes
            parent_span_id: Parent span ID for correlation
        
        Yields:
            Span context manager
        """
        import uuid
        import time

        span_id = str(uuid.uuid4())
        start_time = time.time()

        span = {
            "span_id": span_id,
            "operation_name": operation_name,
            "start_time": start_time,
            "attributes": attributes or {},
            "parent_span_id": parent_span_id
        }

        self.span_stack.append(span)

        try:
            yield span
        except Exception as e:
            span["error"] = True
            span["error_message"] = str(e)
            raise
        finally:
            span["duration_ms"] = (time.time() - start_time) * 1000
            self.span_stack.pop()
            self._record_span(span)

    def _record_span(self, span: Dict[str, Any]) -> None:
        """Record a completed span."""
        self.traces[span["span_id"]] = span

    def get_trace_summary(self, span_id: str) -> Dict[str, Any]:
        """Get summary of a trace and its spans."""
        if span_id not in self.traces:
            return {}

        span = self.traces[span_id]
        return {
            "span_id": span_id,
            "operation": span["operation_name"],
            "duration_ms": span.get("duration_ms", 0),
            "error": span.get("error", False),
            "attributes": span.get("attributes", {})
        }


class ObservabilityMiddleware:
    """Middleware for automatic observability instrumentation."""

    def __init__(
        self,
        metrics_exporter: MetricsExporter,
        trace_collector: TraceCollector,
        structured_logger: StructuredLogger
    ):
        """Initialize observability middleware."""
        self.metrics = metrics_exporter
        self.traces = trace_collector
        self.logger = structured_logger

    def instrument_function(
        self,
        operation_name: str = None,
        record_args: bool = False,
        record_result: bool = False
    ):
        """
        Decorator to instrument a function for observability.
        
        Args:
            operation_name: Name for traces (defaults to function name)
            record_args: Whether to include function arguments
            record_result: Whether to include function result
        
        Returns:
            Decorated function
        """
        def decorator(func: Callable):
            @wraps(func)
            def wrapper(*args, **kwargs):
                op_name = operation_name or func.__name__
                attributes = {}

                if record_args:
                    attributes["args_count"] = len(args)
                    attributes["kwargs_keys"] = list(kwargs.keys())

                with self.traces.trace_span(op_name, attributes=attributes):
                    start_time = datetime.utcnow()
                    result = func(*args, **kwargs)
                    duration_ms = (datetime.utcnow() - start_time).total_seconds() * 1000

                    # Record metrics
                    self.metrics.export_histogram(
                        f"{op_name}_duration_ms",
                        duration_ms,
                        labels={"function": func.__name__}
                    )
                    self.metrics.export_counter(
                        f"{op_name}_calls_total",
                        1,
                        labels={"function": func.__name__}
                    )

                    # Log event
                    self.logger.log_event(
                        "function_executed",
                        function=func.__name__,
                        duration_ms=round(duration_ms, 2),
                        success=True
                    )

                    if record_result:
                        self.logger.log_event(
                            "function_result",
                            function=func.__name__,
                            result_type=type(result).__name__
                        )

                    return result

            return wrapper
        return decorator


class ObservabilityConfig:
    """Configuration for the observability subsystem."""

    def __init__(
        self,
        service_name: str,
        prometheus_port: int = 9090,
        otlp_endpoint: str = "http://localhost:4318/v1/traces",
        log_level: str = "INFO"
    ):
        """
        Initialize observability configuration.
        
        Args:
            service_name: Name of the service
            prometheus_port: Port for Prometheus metrics export
            otlp_endpoint: OTLP HTTP trace receiver
            log_level: Logging level
        """
        self.service_name = service_name
        self.prometheus_port = prometheus_port
        self.otlp_endpoint = otlp_endpoint
        self.log_level = log_level

    def to_dict(self) -> Dict[str, Any]:
        """Export configuration as dictionary."""
        return {
            "service_name": self.service_name,
            "prometheus_port": self.prometheus_port,
            "otlp_endpoint": self.otlp_endpoint,
            "log_level": self.log_level
        }


def initialize_observability(
    service_name: str,
    enable_prometheus: bool = True,
    enable_traces: bool = True,
    enable_structured_logging: bool = True
) -> Dict[str, Any]:
    """
    Initialize the observability subsystem.
    
    Args:
        service_name: Name of the service
        enable_prometheus: Enable Prometheus metrics
        enable_traces: Enable distributed tracing
        enable_structured_logging: Enable structured logging
    
    Returns:
        Dictionary containing observability components
    """
    components = {}

    # Initialize structured logger
    if enable_structured_logging:
        components["logger"] = StructuredLogger(service_name)
        logger.info(f"Structured logging initialized for {service_name}")

    # Initialize metrics exporter
    if enable_prometheus:
        components["metrics"] = MetricsExporter()
        logger.info("Prometheus metrics exporter initialized")

    # Initialize trace collector
    if enable_traces:
        components["traces"] = TraceCollector(service_name)
        logger.info("Trace collector initialized")

    # Initialize middleware
    if enable_prometheus or enable_traces or enable_structured_logging:
        components["middleware"] = ObservabilityMiddleware(
            metrics_exporter=components.get("metrics", MetricsExporter()),
            trace_collector=components.get("traces", TraceCollector(service_name)),
            structured_logger=components.get("logger", StructuredLogger(service_name))
        )
        logger.info("Observability middleware initialized")

    # Store configuration
    components["config"] = ObservabilityConfig(
        service_name=service_name,
        prometheus_port=9090,
        otlp_endpoint=os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "http://localhost:4318/v1/traces"),
        log_level="INFO"
    )

    return components


# Example usage and common metrics definitions

class CommonMetrics:
    """Predefined metrics for common operations."""

    @staticmethod
    def define_order_metrics() -> Dict[str, Dict[str, str]]:
        """Define metrics for order processing."""
        return {
            "orders_received_total": {
                "type": "counter",
                "help": "Total number of orders received"
            },
            "orders_processed_total": {
                "type": "counter",
                "help": "Total number of orders successfully processed"
            },
            "order_processing_duration_ms": {
                "type": "histogram",
                "help": "Order processing latency in milliseconds"
            },
            "orders_failed_total": {
                "type": "counter",
                "help": "Total number of failed orders"
            },
            "pending_orders_gauge": {
                "type": "gauge",
                "help": "Number of pending orders in queue"
            }
        }

    @staticmethod
    def define_health_metrics() -> Dict[str, Dict[str, str]]:
        """Define metrics for service health."""
        return {
            "service_health_status": {
                "type": "gauge",
                "help": "Service health status (1=healthy, 0=unhealthy)"
            },
            "health_check_latency_ms": {
                "type": "histogram",
                "help": "Health check latency in milliseconds"
            },
            "slo_compliance_percentage": {
                "type": "gauge",
                "help": "SLO compliance percentage"
            },
            "incidents_active_total": {
                "type": "gauge",
                "help": "Number of active incidents"
            }
        }

    @staticmethod
    def define_database_metrics() -> Dict[str, Dict[str, str]]:
        """Define metrics for database operations."""
        return {
            "db_query_duration_ms": {
                "type": "histogram",
                "help": "Database query duration in milliseconds"
            },
            "db_connections_active": {
                "type": "gauge",
                "help": "Number of active database connections"
            },
            "db_connection_pool_waiting": {
                "type": "gauge",
                "help": "Connections waiting for a pool slot"
            },
            "db_errors_total": {
                "type": "counter",
                "help": "Total database errors"
            }
        }
