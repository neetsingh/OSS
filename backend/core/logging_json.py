"""JSON application logs with current OpenTelemetry context."""

import json
import logging
import os
from datetime import datetime, timezone

from opentelemetry import trace


class JsonFormatter(logging.Formatter):
    def format(self, record):
        context = trace.get_current_span().get_span_context()
        data = {
            "timestamp": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
            "service": os.getenv("OTEL_SERVICE_NAME", "oss"),
            "level": record.levelname, "logger": record.name, "message": record.getMessage(),
            "order_id": getattr(record, "order_id", None), "device_id": getattr(record, "device_id", None),
            "partner_id": getattr(record, "partner_id", None), "state": getattr(record, "state", None),
            "trace_id": f"{context.trace_id:032x}" if context.is_valid else None,
            "span_id": f"{context.span_id:016x}" if context.is_valid else None,
            "error": record.getMessage() if record.levelno >= logging.ERROR else None,
        }
        if record.exc_info:
            data["exception"] = self.formatException(record.exc_info)
        if hasattr(record, "report"):
            data["report"] = record.report
        return json.dumps(data, default=str)


def configure_json_logging(level="INFO"):
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers = []
        logger.propagate = True
