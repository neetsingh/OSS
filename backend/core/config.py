"""Environment loading shared by the API and order workflow."""

import os
from pathlib import Path

from dotenv import load_dotenv


def load_workflow_environment() -> None:
    """Load the project .env file if present (Docker passes env vars directly)."""
    env_path = Path(__file__).resolve().parents[2] / ".env"
    load_dotenv(env_path)


def load_oss_config() -> dict[str, object]:
    """Read the OSS subsystem settings with their defaults."""
    return {
        "db_host": os.getenv("OSS_DB_HOST", "localhost"),
        "db_port": int(os.getenv("OSS_DB_PORT", "5432")),
        "db_name": os.getenv("OSS_DB_NAME", "oss"),
        "db_user": os.getenv("OSS_DB_USER", "postgres"),
        "db_password": os.getenv("OSS_DB_PASSWORD", "postgres"),
        "kafka_bootstrap_servers": os.getenv("KAFKA_BOOTSTRAP_SERVERS", "localhost:9092"),
    }
