import os
from typing import Any
import psycopg
from psycopg.rows import dict_row

from backend.core.config import load_workflow_environment

load_workflow_environment()


def connect() -> psycopg.Connection[dict[str, Any]]:
    host = os.environ.get("OSS_DB_HOST")
    port = os.environ.get("OSS_DB_PORT")
    user = os.environ.get("OSS_DB_USER")
    password = os.environ.get("OSS_DB_PASSWORD")
    dbname = os.environ.get("OSS_DB_NAME", "oss")

    if not host:
        raise RuntimeError("Database host not configured. Set OSS_DB_HOST")

    return psycopg.Connection[dict[str, Any]].connect(
        host=host,
        port=int(port or 5436),
        user=user,
        password=password,
        dbname=dbname,
        row_factory=dict_row,
        connect_timeout=5,
    )

