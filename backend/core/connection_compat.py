"""Execute SQLAlchemy statements on caller-owned psycopg connections."""

from collections.abc import Iterator
from typing import Any

import psycopg
from psycopg.rows import dict_row
from sqlalchemy.dialects.postgresql.psycopg import dialect as psycopg_dialect
from sqlalchemy.engine import Connection
from sqlalchemy.exc import MultipleResultsFound
from sqlalchemy.orm import Session
from sqlalchemy.sql import ClauseElement


_dialect = psycopg_dialect()


class _PsycopgResult:
    def __init__(self, cursor: psycopg.Cursor[dict[str, Any]]) -> None:
        self._cursor = cursor

    def mappings(self) -> "_PsycopgResult":
        return self

    def first(self) -> dict[str, Any] | None:
        try:
            return self._cursor.fetchone()
        finally:
            self._cursor.close()

    def one_or_none(self) -> dict[str, Any] | None:
        try:
            rows = self._cursor.fetchmany(2)
            if len(rows) > 1:
                raise MultipleResultsFound("Multiple rows were found when one or none was required")
            return rows[0] if rows else None
        finally:
            self._cursor.close()

    def all(self) -> list[dict[str, Any]]:
        try:
            return self._cursor.fetchall()
        finally:
            self._cursor.close()

    def __iter__(self) -> Iterator[dict[str, Any]]:
        try:
            yield from self._cursor
        finally:
            self._cursor.close()


class _PsycopgExecutor:
    def __init__(self, connection: psycopg.Connection[Any]) -> None:
        self._connection = connection

    def execute(self, statement: ClauseElement) -> _PsycopgResult:
        compiled = statement.compile(dialect=_dialect)
        expanded = compiled.construct_expanded_state()
        parameters: dict[str, Any] = dict(expanded.parameters)
        processors = dict(expanded.processors)
        for bind, name in compiled.bind_names.items():
            if name in parameters and name not in processors:
                processor = bind.type.dialect_impl(_dialect).bind_processor(_dialect)
                if processor is not None:
                    processors[name] = processor
        for name, processor in processors.items():
            parameters[name] = processor(parameters[name])
        cursor = self._connection.cursor(row_factory=dict_row)
        try:
            cursor.execute(expanded.statement, parameters)
        except BaseException:
            cursor.close()
            raise
        return _PsycopgResult(cursor)

    def commit(self) -> None:
        self._connection.commit()

    def rollback(self) -> None:
        self._connection.rollback()


ConnectionLike = Session | Connection | psycopg.Connection[Any] | _PsycopgExecutor


def statement_executor(connection: ConnectionLike) -> Session | Connection | _PsycopgExecutor:
    """Adapt psycopg without taking ownership of its transaction or lifetime."""
    if isinstance(connection, psycopg.Connection):
        return _PsycopgExecutor(connection)
    return connection
