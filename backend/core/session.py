"""SQLAlchemy sessions for the API and order workflow."""

import os
from contextlib import contextmanager
from functools import lru_cache
from typing import Iterator

from sqlalchemy import URL, create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from backend.core.config import load_workflow_environment

load_workflow_environment()


@lru_cache(maxsize=8)
def _engine(url: URL, connect_timeout: int | None) -> Engine:
    options = {"connect_timeout": connect_timeout} if connect_timeout is not None else {}
    return create_engine(url, poolclass=NullPool, connect_args=options)


@contextmanager
def session_for(url: URL, connect_timeout: int | None = None) -> Iterator[Session]:
    with Session(_engine(url, connect_timeout), expire_on_commit=False) as session:
        try:
            yield session
            session.commit()
        except BaseException:
            session.rollback()
            raise


def api_session():
    """Open a transactional session using OSS_DB_* settings."""
    host = os.environ.get("OSS_DB_HOST")
    if not host:
        raise RuntimeError("Database host not configured. Set OSS_DB_HOST")
    port = os.environ.get("OSS_DB_PORT")
    url = URL.create(
        "postgresql+psycopg",
        host=host,
        port=int(port or 5436),
        username=os.environ.get("OSS_DB_USER"),
        password=os.environ.get("OSS_DB_PASSWORD"),
        database=os.environ.get("OSS_DB_NAME", "oss"),
    )
    return session_for(url, 5)


def workflow_session():
    """Open a transactional session using OSS_DB_* settings."""
    url = URL.create(
        "postgresql+psycopg",
        host=os.environ["OSS_DB_HOST"],
        port=int(os.environ.get("OSS_DB_PORT", "5436")),
        username=os.environ["OSS_DB_USER"],
        password=os.environ["OSS_DB_PASSWORD"],
        database=os.environ.get("OSS_DB_NAME", "oss"),
    )
    return session_for(url)
