"""Integration checks for the SQLAlchemy workflow against a disposable database."""

import os
from unittest.mock import Mock
from uuid import uuid4

import psycopg
import pytest
from sqlalchemy import insert, select

from backend.core.db import connect as psycopg_connect
from backend.core.orm import ActivationOperation, Partner, ServiceOrder
from backend.core.session import workflow_session
from backend.inventory import queries as inventory_queries
from backend.inventory.reconcile import reconcile
from backend.orders import activation_stub as simulator, orchestrator, queries, relay, service
from backend.orders.events import record_order_event

pytestmark = pytest.mark.skipif(os.getenv("OSS_ORM_TEST") != "1", reason="requires disposable PostgreSQL")


def test_session_rolls_back_on_error():
    partner_id = uuid4()
    with pytest.raises(RuntimeError, match="abort transaction"):
        with workflow_session() as session:
            session.execute(insert(Partner).values(
                partner_id=partner_id, external_partner_id=str(partner_id), status="active",
            ))
            raise RuntimeError("abort transaction")
    with workflow_session() as session:
        assert session.execute(select(Partner.partner_id).where(
            Partner.partner_id == partner_id,
        )).scalar_one_or_none() is None


def test_psycopg_connection_preserves_caller_transaction_and_query_results():
    partner_id = uuid4()
    with psycopg_connect() as conn:
        conn.execute(
            "INSERT INTO oss.partner (partner_id, external_partner_id, status) VALUES (%s, %s, 'active')",
            (partner_id, str(partner_id)),
        )
        order, created = service.submit(conn, partner_id, "ref", "key", "product", "device", commit=False)
        assert created
        repeated, created = service.submit(conn, partner_id, "ref", "key", "product", "device", commit=False)
        assert not created and repeated["order_id"] == order["order_id"]
        assert service.get_order(conn, order["order_id"])["status"] == "accepted"
        assert queries.order_exists(conn, order["order_id"])
        assert queries.list_order_rows(conn, partner_id, None, None, 10)[0]["order_id"] == order["order_id"]
        assert queries.list_order_rows(
            conn, partner_id, order["created_at"], order["order_id"], 10,
        ) == []
        assert any(row["partner_id"] == partner_id for row in queries.active_partner_rows(conn))
        record_order_event(conn, order["order_id"], "TEST", "test.event", "Test event")
        assert any(row["code"] == "test.event" for row in queries.order_event_rows(conn, order["order_id"]))
        assert inventory_queries.service_rows(conn, partner_id, None, None) == []
        assert reconcile(conn)["findings"] == []
        assert conn.execute(
            "SELECT payload FROM oss.outbox_event WHERE order_id = %s", (order["order_id"],),
        ).fetchone()["payload"] == {"order_id": str(order["order_id"])}
        conn.rollback()
        assert not conn.closed
    with workflow_session() as session:
        assert session.execute(select(Partner.partner_id).where(
            Partner.partner_id == partner_id,
        )).scalar_one_or_none() is None


def test_psycopg_submit_commits_and_rolls_back_on_failure():
    partner_id = uuid4()
    with psycopg_connect() as conn:
        conn.execute(
            "INSERT INTO oss.partner (partner_id, external_partner_id, status) VALUES (%s, %s, 'active')",
            (partner_id, str(partner_id)),
        )
        try:
            order, created = service.submit(conn, partner_id, "ref", "key", "product", "device")
            assert created
            with workflow_session() as session:
                assert session.execute(select(ServiceOrder.order_id).where(
                    ServiceOrder.order_id == order["order_id"],
                )).scalar_one() == order["order_id"]
            with pytest.raises(psycopg.errors.NotNullViolation):
                service.submit(conn, partner_id, "bad", "bad", None, "device")
            assert not conn.closed
            assert service.get_order(conn, order["order_id"]) is not None
            assert conn.execute(
                "SELECT count(*) AS n FROM oss.service_order WHERE partner_id=%s", (partner_id,),
            ).fetchone()["n"] == 1
        finally:
            conn.rollback()
            for table in ("order_event", "outbox_event", "activation_operation", "order_request"):
                conn.execute(
                    f"DELETE FROM oss.{table} WHERE order_id IN "
                    "(SELECT order_id FROM oss.service_order WHERE partner_id=%s)", (partner_id,),
                )
            conn.execute("DELETE FROM oss.order_idempotency WHERE partner_id=%s", (partner_id,))
            conn.execute("DELETE FROM oss.service_order WHERE partner_id=%s", (partner_id,))
            conn.execute("DELETE FROM oss.partner WHERE partner_id=%s", (partner_id,))


def test_order_outbox_activation_and_inventory(monkeypatch):
    partner_id = uuid4()
    with workflow_session() as session:
        session.execute(insert(Partner).values(
            partner_id=partner_id, external_partner_id=str(partner_id), status="active",
        ))
    with workflow_session() as session:
        order, created = service.submit(session, partner_id, "ref", "key", "product", "device")
        repeated, repeated_created = service.submit(session, partner_id, "ref", "key", "product", "device")
        assert created and not repeated_created
        assert order["order_id"] == repeated["order_id"]
    channel = Mock()
    assert relay.publish_one(channel)
    channel.basic_publish.assert_called_once()
    row, fresh = orchestrator.claim(order["order_id"])
    assert fresh
    monkeypatch.setattr(simulator.random, "random", lambda: 0.5)
    result = simulator.activate_operation(
        str(row["operation_id"]), simulator.OperationRequest(product_ref="product", device_ref="device"),
    )
    assert result["status"] == "completed"
    monkeypatch.setattr(orchestrator, "INVENTORY_URL", None)
    orchestrator.finish(order["order_id"], row, True)
    with workflow_session() as session:
        result = session.execute(select(ServiceOrder.status, ServiceOrder.service_id).where(
            ServiceOrder.order_id == order["order_id"],
        )).one()
        assert result.status == "completed"
        assert result.service_id is not None
        assert not reconcile(session)["findings"]
        operation = session.execute(select(ActivationOperation.status).where(
            ActivationOperation.order_id == order["order_id"],
        )).scalar_one()
        assert operation == "completed"
