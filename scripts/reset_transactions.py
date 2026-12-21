#!/usr/bin/env python3
"""Reset local Compose transaction data directly."""

import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TABLES = (
    "order_event", "order_request", "order_idempotency", "activation_operation",
    "outbox_event", "simulator_operation",
    "service_order", "service_instance", "reconciliation_action", "reconciliation_evidence",
    "reconciliation_snapshot", "reconciliation_run", "trace_span",
)
ORDER_TOPICS = frozenset({
    "orders", "orders.orchestrator", "orders.submissions.v1",
    "orders.events", "orders.dlq.v1",
})
LOG_NAME = re.compile(r"oss-[A-Za-z0-9_.-]+(?:\.log(?:\.[A-Za-z0-9_.-]+)?|\.pre-collector\.gz)\Z")
TRACE_NAME = re.compile(r"traces-\d{4}-\d{2}-\d{2}\.jsonl\Z")
PG_PORT = "5436"


class ResetError(Exception):
    pass


def command(*args: str, input_text: str | None = None) -> str:
    try:
        result = subprocess.run(
            ["docker", "compose", *args], cwd=ROOT, input=input_text, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        detail = exc.stderr.strip() if isinstance(exc, subprocess.CalledProcessError) and exc.stderr else str(exc)
        raise ResetError(f"Docker Compose command failed: {detail}") from exc
    return result.stdout


def psql(sql: str) -> str:
    return command("exec", "-T", "postgres", "psql", "-X", "-p", PG_PORT, "-U", "postgres", "-d", "oss",
                   "-v", "ON_ERROR_STOP=1", "-A", "-t", input_text=sql).strip()


def compose_config() -> dict:
    config = json.loads(command("config", "--format", "json"))
    if config.get("name") != "oss":
        raise ResetError("This reset only targets the local Compose project named 'oss'.")
    services = config["services"]
    api_env = services["backend"]["environment"]
    if (api_env.get("OSS_DB_HOST") != "postgres"
            or api_env.get("OSS_DB_NAME") != "oss"
            or str(api_env.get("OSS_DB_PORT")) != PG_PORT):
        raise ResetError(f"The API database is not the expected Compose postgres:{PG_PORT}/oss database.")
    for service in ("order-orchestrator", "order-relay"):
        bootstrap = services[service]["environment"].get("KAFKA_BOOTSTRAP_SERVERS", "")
        if "kafka:9092" not in bootstrap:
            raise ResetError(f"{service} does not use the expected local Kafka bootstrap server (kafka:9092).")
    return config


def running_services() -> set[str]:
    output = command("ps", "--all", "--format", "json").strip()
    if not output:
        return set()
    entries = json.loads(output) if output.startswith("[") else [json.loads(line) for line in output.splitlines()]
    return {
        entry["Service"] if entry["State"] == "running" else f"{entry['Service']} ({entry['State']})"
        for entry in entries if entry.get("State") in {"running", "paused", "restarting"}
    }


def database_snapshot() -> dict:
    counts = ", ".join(f"'{name}', (SELECT count(*) FROM oss.{name})" for name in TABLES)
    regclasses = ", ".join(f"'oss.{name}'::regclass" for name in TABLES)
    sql = f"""
        SELECT json_build_object(
            'database', current_database(),
            'counts', json_build_object({counts}),
            'other_connections', (SELECT count(*) FROM pg_stat_activity
                WHERE datname = current_database() AND pid <> pg_backend_pid()
                    AND backend_type = 'client backend'),
            'outside_references', COALESCE((
                SELECT json_agg(conrelid::regclass::text || ' -> ' || confrelid::regclass::text)
                FROM pg_constraint WHERE contype = 'f' AND confrelid IN ({regclasses})
                    AND conrelid NOT IN ({regclasses})
            ), '[]'::json)
        );
    """
    return json.loads(psql(sql))


def list_kafka_topics(_config: dict | None = None) -> list[str]:
    output = command("exec", "-T", "kafka", "/opt/kafka/bin/kafka-topics.sh",
                     "--bootstrap-server", "localhost:9092", "--list")
    existing = {line.strip() for line in output.splitlines() if line.strip()}
    return sorted(existing & ORDER_TOPICS)


def active_consumer_groups() -> list[str]:
    output = command("exec", "-T", "kafka", "/opt/kafka/bin/kafka-consumer-groups.sh",
                     "--bootstrap-server", "localhost:9092", "--list")
    return [line.strip() for line in output.splitlines() if line.strip()]


def reset_kafka_topics(topics: list[str]) -> None:
    """Recreate order topics and delete old consumer groups for a clean Kafka reset."""
    for topic in topics:
        command("exec", "-T", "kafka", "/opt/kafka/bin/kafka-topics.sh",
                "--bootstrap-server", "localhost:9092", "--delete", "--if-exists", "--topic", topic)
        command("exec", "-T", "kafka", "/opt/kafka/bin/kafka-topics.sh",
                "--bootstrap-server", "localhost:9092", "--create", "--if-not-exists",
                "--topic", topic, "--partitions", "3", "--replication-factor", "1")
        print(f"Recreated Kafka topic: {topic}", flush=True)
    for group in active_consumer_groups():
        try:
            command("exec", "-T", "kafka", "/opt/kafka/bin/kafka-consumer-groups.sh",
                    "--bootstrap-server", "localhost:9092", "--delete", "--group", group)
            print(f"Deleted consumer group: {group}", flush=True)
        except ResetError:
            pass


def _list_safe_files(directory: str, pattern: re.Pattern[str]) -> list[tuple[str, int, int, int, int]]:
    path = ROOT / directory
    if not path.exists() and not path.is_symlink():
        return []
    if path.is_symlink() or not path.is_dir():
        raise ResetError(f"The {directory} path must be a real directory, not a symlink or another file.")
    result = []
    with os.scandir(path) as entries:
        for entry in entries:
            if entry.name == ".DS_Store":
                continue
            info = entry.stat(follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode) or not pattern.fullmatch(entry.name):
                raise ResetError(
                    f"Unexpected entry in {directory} directory; inspect it before resetting: {entry.name!r}"
                )
            result.append((entry.name, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns))
    return sorted(result)


def _clear_safe_files(directory: str, pattern: re.Pattern[str], label: str,
                      files: list[tuple[str, int, int, int, int]]) -> None:
    if _list_safe_files(directory, pattern) != files:
        raise ResetError(f"{label} files changed since the preview; inspect them before retrying.")
    if not files:
        return
    path = ROOT / directory
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for name, device, inode, size, modified in files:
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode) or (
                info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns
            ) != (device, inode, size, modified):
                raise ResetError(f"{label} file changed since the preview: {name!r}")
            os.unlink(name, dir_fd=fd)
            print(f"Removed {label.lower()}: {name}", flush=True)
    finally:
        os.close(fd)


def log_files() -> list[tuple[str, int, int, int, int]]:
    return _list_safe_files("logs", LOG_NAME)


def clear_logs(files: list[tuple[str, int, int, int, int]]) -> None:
    _clear_safe_files("logs", LOG_NAME, "Log", files)


def trace_files() -> list[tuple[str, int, int, int, int]]:
    return _list_safe_files("traces", TRACE_NAME)


def clear_traces(files: list[tuple[str, int, int, int, int]]) -> None:
    _clear_safe_files("traces", TRACE_NAME, "Trace", files)


def validate(snapshot: dict, running: set[str]) -> None:
    if running != {"postgres", "kafka"}:
        raise ResetError("Only postgres and kafka may be running. Stop all other Compose services first.")
    if snapshot["database"] != "oss":
        raise ResetError("Connected to an unexpected database.")
    if snapshot["other_connections"]:
        raise ResetError("Other clients are connected to the database; disconnect them before resetting.")
    if snapshot["outside_references"]:
        raise ResetError(f"Unlisted tables reference reset tables: {snapshot['outside_references']}")


def reset_sql() -> str:
    targets = ", ".join(f"oss.{name}" for name in TABLES)
    return f"""
        BEGIN;
        SET LOCAL lock_timeout = '5s';
        DO $reset$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_stat_activity WHERE datname = current_database()
                AND pid <> pg_backend_pid() AND backend_type = 'client backend') THEN
                RAISE EXCEPTION 'Another database client is connected';
            END IF;
        END
        $reset$;
        TRUNCATE TABLE {targets} RESTRICT;
        COMMIT;
    """


def prometheus_volume(config: dict) -> str | None:
    """Return the configured Docker volume backing the Prometheus TSDB, if any."""
    try:
        volumes = config.get("volumes") or {}
        prom = volumes.get("prometheus_data")
        if isinstance(prom, dict) and prom.get("name"):
            return str(prom["name"])
        return None
    except (AttributeError, TypeError):
        return None


def clear_prometheus(volume: str | None) -> None:
    """Remove the stopped Prometheus container and wipe its TSDB volume."""
    if not volume:
        print("Prometheus volume not found; skipping TSDB cleanup.", flush=True)
        return
    command("rm", "-f", "prometheus")
    try:
        subprocess.run(
            ["docker", "volume", "rm", volume],
            cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True,
        )
        print(f"Cleared Prometheus TSDB volume: {volume}", flush=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        detail = exc.stderr.strip() if isinstance(exc, subprocess.CalledProcessError) and exc.stderr else str(exc)
        raise ResetError(f"Could not remove Prometheus volume {volume!r}: {detail}") from exc


def stop_other_services(running: set[str]) -> list[str]:
    """Stop all running Compose services except postgres and kafka."""
    to_stop = sorted({name.split(" ", 1)[0] for name in running} - {"postgres", "kafka"})
    if to_stop:
        print(f"Stopping services: {', '.join(to_stop)}", flush=True)
        command("stop", *to_stop)
    return to_stop


def ensure_infra_services(running: set[str]) -> None:
    """Start postgres and kafka if they are not currently running."""
    missing = sorted({"postgres", "kafka"} - {name.split(" ", 1)[0] for name in running if "(" not in name})
    if missing:
        print(f"Starting required services: {', '.join(missing)}", flush=True)
        command("up", "-d", "--wait", *missing)


def main() -> int:
    phase = "preflight"
    try:
        config = compose_config()
        running = running_services()
        phase = "service stop"
        stop_other_services(running)
        ensure_infra_services(running_services())
        running = running_services()
        phase = "preflight"
        snapshot = database_snapshot()
        topics = list_kafka_topics(config)
        files = log_files()
        tfiles = trace_files()
        prom_vol = prometheus_volume(config)
        print("Database rows to clear:")
        for name in TABLES:
            print(f"  oss.{name}: {snapshot['counts'][name]}")
        print("Kafka topics to recreate:")
        for name in topics:
            print(f"  {name}")
        print("Log files to remove:")
        for name, *_ in files:
            print(f"  {name}")
        print("Trace files to remove:")
        for name, *_ in tfiles:
            print(f"  {name}")
        print(f"Prometheus TSDB volume to clear: {prom_vol or '(not found)'}")
        print(f"Running services: {', '.join(sorted(running)) or '(none)'}")
        print(f"Other database connections: {snapshot['other_connections']}")
        if snapshot["outside_references"]:
            print(f"Unexpected foreign-key references: {snapshot['outside_references']}")

        validate(snapshot, running)
        print("Resetting Kafka topics...", flush=True)
        phase = "topic reset"
        reset_kafka_topics(topics)
        if running_services() != {"postgres", "kafka"}:
            raise ResetError("Compose services changed during reset; stop all application services.")
        print("Clearing transaction, reconciliation and trace tables...", flush=True)
        phase = "database reset"
        psql(reset_sql())
        print("Database reset committed.", flush=True)
        phase = "log removal"
        clear_logs(files)
        phase = "trace removal"
        clear_traces(tfiles)
        phase = "prometheus cleanup"
        clear_prometheus(prom_vol)
        print("Reset complete. Restart the application with: docker compose up -d --wait")
        return 0
    except (ResetError, OSError, ValueError, KeyError, TypeError) as exc:
        print(f"Reset failed during {phase}: {exc}", file=sys.stderr)
        if phase != "preflight":
            print("The reset may be partial. Keep services stopped, resolve the error, and rerun it.",
                  file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
