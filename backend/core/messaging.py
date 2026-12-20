"""
Apache Kafka messaging module for OSS.

Provides connection management, topic creation, message publishing and consumption
with full-ISR acknowledgements, W3C trace context header propagation, and manual
offset commits for reliability.
"""

import json
import logging
import os
from typing import Any, Callable, Dict, Optional

from kafka import KafkaAdminClient, KafkaConsumer, KafkaProducer
from kafka.admin import NewTopic
from kafka.errors import KafkaError, TopicAlreadyExistsError
from opentelemetry import propagate, trace
from opentelemetry.trace import SpanKind, Status, StatusCode

logger = logging.getLogger(__name__)


def _default_bootstrap_servers() -> str:
    return os.environ.get("KAFKA_BOOTSTRAP_SERVERS", "localhost:9092")


def _encode_headers(headers: Optional[Dict[str, Any]]) -> list[tuple[str, bytes]]:
    if not headers:
        return []
    encoded: list[tuple[str, bytes]] = []
    for key, value in headers.items():
        if value is None:
            continue
        encoded.append((str(key), value if isinstance(value, bytes) else str(value).encode("utf-8")))
    return encoded


def _decode_headers(headers: Any) -> Dict[str, str]:
    if not headers:
        return {}
    decoded: Dict[str, str] = {}
    for key, value in headers:
        if value is None:
            continue
        decoded[key] = value.decode("utf-8", errors="replace") if isinstance(value, (bytes, bytearray)) else str(value)
    return decoded


class KafkaConnection:
    """Manages Apache Kafka producer/admin connections and messaging operations."""

    def __init__(
        self,
        bootstrap_servers: Optional[str | list[str]] = None,
        client_id: str = "oss-api",
    ):
        raw = bootstrap_servers or _default_bootstrap_servers()
        if isinstance(raw, str):
            self.bootstrap_servers = [s.strip() for s in raw.split(",") if s.strip()]
        else:
            self.bootstrap_servers = list(raw)
        self.client_id = client_id
        self.producer: Optional[KafkaProducer] = None
        self.admin: Optional[KafkaAdminClient] = None

    def connect(self) -> None:
        """Establish Kafka producer and admin client connections."""
        self.producer = KafkaProducer(
            bootstrap_servers=self.bootstrap_servers,
            client_id=self.client_id,
            acks="all",
            retries=5,
            linger_ms=0,
            max_block_ms=10000,
            request_timeout_ms=10000,
        )
        self.admin = KafkaAdminClient(
            bootstrap_servers=self.bootstrap_servers,
            client_id=f"{self.client_id}-admin",
            request_timeout_ms=10000,
        )
        logger.info("Connected to Kafka at %s", ",".join(self.bootstrap_servers))

    def ensure_topic(
        self,
        topic_name: str,
        num_partitions: int = 3,
        replication_factor: int = 1,
    ) -> None:
        """Idempotently create a Kafka topic."""
        if self.admin is None:
            raise RuntimeError("Kafka admin client is not connected")
        existing = set(self.admin.list_topics())
        if topic_name in existing:
            return
        try:
            self.admin.create_topics(
                new_topics=[
                    NewTopic(
                        name=topic_name,
                        num_partitions=num_partitions,
                        replication_factor=replication_factor,
                    )
                ],
                validate_only=False,
            )
            logger.info("Created Kafka topic '%s' (%d partitions)", topic_name, num_partitions)
        except TopicAlreadyExistsError:
            pass

    def publish_message(
        self,
        topic: str,
        message: str,
        key: Optional[str] = None,
        headers: Optional[Dict[str, str]] = None,
        timeout: int = 10,
    ) -> bool:
        """Publish a message to a Kafka topic with W3C trace context headers."""
        if self.producer is None:
            logger.error("Kafka producer is not connected")
            return False
        tracer = trace.get_tracer(__name__)
        with tracer.start_as_current_span("kafka.publish", kind=SpanKind.PRODUCER) as span:
            span.set_attribute("messaging.system", "kafka")
            span.set_attribute("messaging.destination.name", topic)
            msg_headers = dict(headers) if headers else {}
            propagate.inject(msg_headers)
            try:
                future = self.producer.send(
                    topic,
                    key=key.encode("utf-8") if key is not None else None,
                    value=message.encode("utf-8") if isinstance(message, str) else message,
                    headers=_encode_headers(msg_headers),
                )
                metadata = future.get(timeout=timeout)
                if metadata is not None:
                    span.set_attribute("messaging.kafka.destination.partition", getattr(metadata, "partition", 0))
                    span.set_attribute("messaging.kafka.message.offset", getattr(metadata, "offset", 0))
                return True
            except (KafkaError, OSError) as exc:
                span.record_exception(exc)
                span.set_status(Status(StatusCode.ERROR, "Kafka publish failed"))
                logger.error("Failed to publish message to Kafka topic '%s': %s", topic, exc)
                return False

    def consume_messages(
        self,
        topic: str,
        group_id: str,
        callback: Callable[[str, Dict[str, str], Any], None],
        poll_timeout_ms: int = 1000,
    ) -> None:
        """Consume messages from a Kafka topic with manual offset commits."""
        consumer = KafkaConsumer(
            topic,
            bootstrap_servers=self.bootstrap_servers,
            group_id=group_id,
            enable_auto_commit=False,
            auto_offset_reset="earliest",
            max_poll_records=1,
        )
        try:
            while True:
                records = consumer.poll(timeout_ms=poll_timeout_ms, max_records=1)
                for _tp, messages in records.items():
                    for record in messages:
                        headers = _decode_headers(record.headers)
                        payload = record.value.decode("utf-8") if isinstance(record.value, (bytes, bytearray)) else record.value
                        callback(payload, headers, record)
                        consumer.commit()
        finally:
            consumer.close()

    def close(self) -> None:
        """Close Kafka producer and admin connections."""
        if self.producer is not None:
            self.producer.close()
            self.producer = None
        if self.admin is not None:
            self.admin.close()
            self.admin = None
        logger.info("Kafka connection closed")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()


class MessageBroker:
    """High-level messaging abstraction over KafkaConnection."""

    def __init__(self, connection: KafkaConnection):
        self.connection = connection

    def publish_order(self, order_id: str, order_data: Dict[str, Any], topic: str = "orders.submissions.v1") -> bool:
        """Publish an order event keyed by order_id."""
        payload = {"order_id": order_id, **order_data}
        return self.connection.publish_message(topic, json.dumps(payload), key=order_id)

    def publish_telemetry(self, event_type: str, source: str, data: Dict[str, Any], topic: str = "telemetry") -> bool:
        """Publish a telemetry event."""
        message = {
            "event_type": event_type,
            "source": source,
            "timestamp": None,
            "data": data,
        }
        return self.connection.publish_message(topic, json.dumps(message), key=source)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.connection.close()


_mq_connection: Optional[KafkaConnection] = None


def get_mq_connection(
    bootstrap_servers: Optional[str | list[str]] = None,
    client_id: Optional[str] = None,
) -> KafkaConnection:
    """Get or create the Kafka connection singleton."""
    global _mq_connection
    if _mq_connection is None:
        _mq_connection = KafkaConnection(
            bootstrap_servers=bootstrap_servers or _default_bootstrap_servers(),
            client_id=client_id or "oss-api",
        )
        _mq_connection.connect()
    return _mq_connection


def initialize_messaging() -> MessageBroker:
    """Initialize Kafka messaging subsystem and ensure required topics exist."""
    mq = get_mq_connection()
    for topic in (
        "orders.submissions.v1",
        "orders.events",
        "orders.dlq.v1",
        "orders",
        "telemetry",
        "incidents",
        "telemetry.events",
    ):
        mq.ensure_topic(topic)
    logger.info("Kafka messaging subsystem initialized")
    return MessageBroker(mq)
