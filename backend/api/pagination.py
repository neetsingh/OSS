"""Shared cursor pagination helpers for API list endpoints."""

from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import HTTPException


def validate_cursor(
    before_timestamp: datetime | None,
    before_id: UUID | None,
    *,
    label: str = "Cursor",
) -> None:
    """Validate that cursor fields are provided together and timezone-aware."""
    if (before_timestamp is None) != (before_id is None):
        raise HTTPException(status_code=422, detail=f"Both {label.lower()} fields are required.")
    if before_timestamp is not None and before_timestamp.utcoffset() is None:
        raise HTTPException(status_code=422, detail=f"{label} timestamp must include a timezone.")


def paginate(
    rows: list[dict[str, Any]],
    limit: int,
    *,
    timestamp_key: str,
    id_key: str,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Slice a limit+1 result set and build the next cursor when more rows exist."""
    page = rows[:limit]
    next_cursor = (
        {timestamp_key: page[-1][timestamp_key], id_key: page[-1][id_key]}
        if len(rows) > limit else None
    )
    return page, next_cursor
