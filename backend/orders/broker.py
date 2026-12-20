"""Apache Kafka broker helpers for the OSS order workflow."""

import os
from typing import Any

from kafka import KafkaAdminClient, KafkaConsumer, KafkaProducer, TopicPartition
from kafka.admin import NewTopic
from kafka.errors import KafkaError, TopicAlreadyExistsError

TOPIC = "orders.submissions.v1"
EVENTS_TOPIC = "orders.events"
DLQ = "orders.dlq.v1"
ROUTING_KEY = "order.submitted.v1"
DLQ_ROUTING_KEY = "order.failed.dlq"
DEFAULT_CONSUMER_GROUP = "oss-order-orchestrator"
DEFAULT_NUM_PARTITIONS = 3
DEFAULT_REPLICATION_FACTOR = 1

# Keep legacy aliases for minimal churn across callers/tests.
QUEUE = TOPIC

ALL_TOPICS = (TOPIC, EVENTS_TOPIC, DLQ)

ROUTING_KEY_TOPICS = {
    "order.submitted.v1": TOPIC,
    "order.accepted": TOPIC,
    "order.completed": EVENTS_TOPIC,
    "order.failed.dlq": DLQ,
}


def bootstrap_servers() -> list[str]:
    """Parse Kafka bootstrap servers from the environment."""
    raw = os.environ.get("KAFKA_BOOTSTRAP_SERVERS", "127.0.0.1:9092")
    return [server.strip() for server in raw.split(",") if server.strip()]


def consumer_group() -> str:
    """Return the Kafka consumer group id for the order orchestrator."""
    return DEFAULT_CONSUMER_GROUP


def topic_for_routing_key(routing_key: str | None) -> str:
    """Map an outbox routing key or event type to its Kafka topic."""
    if not routing_key:
        return TOPIC
    return ROUTING_KEY_TOPICS.get(routing_key, TOPIC)


def encode_headers(headers: dict[str, Any] | None) -> list[tuple[str, bytes]]:
    """Encode string headers into Kafka byte-tuple header format."""
    if not headers:
        return []
    encoded: list[tuple[str, bytes]] = []
    for key, value in headers.items():
        if value is None:
            continue
        encoded.append((str(key), value if isinstance(value, bytes) else str(value).encode("utf-8")))
    return encoded


def decode_headers(headers: list[tuple[str, bytes | None]] | None) -> dict[str, str]:
    """Decode Kafka byte-tuple headers into a string dictionary."""
    if not headers:
        return {}
    decoded: dict[str, str] = {}
    for key, value in headers:
        if value is None:
            continue
        decoded[key] = value.decode("utf-8", errors="replace") if isinstance(value, (bytes, bytearray)) else str(value)
    return decoded


def create_producer(client_id: str | None = None) -> KafkaProducer:
    """Create a durable Kafka producer with full-ISR acknowledgements."""
    kwargs: dict[str, Any] = {
        "bootstrap_servers": bootstrap_servers(),
        "acks": "all",
        "retries": 5,
        "linger_ms": 0,
        "max_block_ms": 10000,
        "request_timeout_ms": 10000,
    }
    if client_id:
        kwargs["client_id"] = client_id
    return KafkaProducer(**kwargs)


def create_consumer(
    topic: str | None = None,
    group_id: str | None = None,
    client_id: str | None = None,
) -> KafkaConsumer:
    """Create a Kafka consumer configured for manual offset commits."""
    kwargs: dict[str, Any] = {
        "bootstrap_servers": bootstrap_servers(),
        "group_id": group_id or consumer_group(),
        "enable_auto_commit": False,
        "auto_offset_reset": "earliest",
        "max_poll_records": 1,
        "session_timeout_ms": 15000,
        "request_timeout_ms": 20000,
    }
    if client_id:
        kwargs["client_id"] = client_id
    return KafkaConsumer(topic or TOPIC, **kwargs)


def ensure_topics(
    topics: tuple[str, ...] = ALL_TOPICS,
    client_id: str = "oss-topic-init",
    num_partitions: int = DEFAULT_NUM_PARTITIONS,
    replication_factor: int = DEFAULT_REPLICATION_FACTOR,
) -> None:
    """Idempotently create the Kafka topics required for order processing."""
    admin = KafkaAdminClient(
        bootstrap_servers=bootstrap_servers(),
        client_id=client_id,
        request_timeout_ms=10000,
    )
    try:
        existing = set(admin.list_topics())
        missing = [
            NewTopic(name=name, num_partitions=num_partitions, replication_factor=replication_factor)
            for name in topics
            if name not in existing
        ]
        if missing:
            try:
                admin.create_topics(new_topics=missing, validate_only=False)
            except TopicAlreadyExistsError:
                pass
    finally:
        admin.close()


def topic_message_count(topic: str, timeout_ms: int = 2000) -> int:
    """Return total retained messages across all partitions of a Kafka topic."""
    consumer = KafkaConsumer(
        bootstrap_servers=bootstrap_servers(),
        enable_auto_commit=False,
        request_timeout_ms=max(timeout_ms, 2000),
        api_version_auto_timeout_ms=max(timeout_ms, 2000),
    )
    try:
        partitions = consumer.partitions_for_topic(topic)
        if not partitions:
            return 0
        tps = [TopicPartition(topic, p) for p in partitions]
        beginning = consumer.beginning_offsets(tps)
        end = consumer.end_offsets(tps)
        return sum(max(0, end.get(tp, 0) - beginning.get(tp, 0)) for tp in tps)
    finally:
        consumer.close()


def describe_broker_node(producer: Any = None, fallback: str | None = None) -> str | None:
    """Resolve the active Kafka broker identifier from cluster metadata, if available."""
    try:
        if producer is not None and hasattr(producer, "_metadata"):
            brokers = producer._metadata.brokers()
            if brokers:
                broker = next(iter(brokers))
                node_id = getattr(broker, "nodeId", None)
                host = getattr(broker, "host", None)
                if node_id is not None and host:
                    return f"kafka-{node_id}@{host}"
                if node_id is not None:
                    return f"kafka-{node_id}"
        admin = KafkaAdminClient(
            bootstrap_servers=bootstrap_servers(),
            client_id="oss-broker-lookup",
            request_timeout_ms=3000,
        )
        try:
            cluster = admin.describe_cluster()
            brokers = cluster.get("brokers") if isinstance(cluster, dict) else None
            if brokers:
                broker = brokers[0]
                node_id = broker.get("node_id")
                host = broker.get("host")
                if node_id is not None and host:
                    return f"kafka-{node_id}@{host}"
        finally:
            admin.close()
    except (KafkaError, OSError, ValueError, TypeError):
        return fallback
    return fallback
