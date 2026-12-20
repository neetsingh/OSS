"""Test order submission and state transitions."""
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, insert, select

import backend.orders.service as orders
from backend.core.db import connect as psycopg_connect
from backend.core.orm import ActivationOperation, OrderEvent, OrderIdempotency, OrderRequest, OutboxEvent, Partner, ServiceOrder
from backend.core.session import workflow_session


@pytest.fixture
def partner_id():
    return uuid4()


@pytest.fixture(params=("session", "psycopg"))
def db_conn(partner_id, request):
    """Test both connection types with a unique partner."""
    with workflow_session() as session:
        session.execute(insert(Partner).values(
            partner_id=partner_id, external_partner_id=str(partner_id), status="active",
        ))
        session.commit()
        try:
            if request.param == "session":
                yield session
            else:
                with psycopg_connect() as conn:
                    yield conn
        finally:
            session.rollback()
            order_ids = select(ServiceOrder.order_id).where(ServiceOrder.partner_id == partner_id)
            for model in (OrderEvent, OutboxEvent, ActivationOperation, OrderRequest, OrderIdempotency):
                session.execute(delete(model).where(model.order_id.in_(order_ids)))
            session.execute(delete(ServiceOrder).where(ServiceOrder.partner_id == partner_id))
            session.execute(delete(Partner).where(Partner.partner_id == partner_id))


def test_submit_order_creates_accepted_order(db_conn, partner_id):
    """Test that submitting a new order creates it in accepted state."""
    order, created = orders.submit(
        db_conn, partner_id, "ref-001", "key-001", "product-a", "device-001"
    )
    assert created is True
    assert order["status"] == "accepted"
    assert order["partner_order_ref"] == "ref-001"


def test_submit_order_duplicate_reference_returns_existing(db_conn, partner_id):
    """Test that resubmitting with the same reference returns the existing order (idempotency by reference)."""
    order1, created1 = orders.submit(
        db_conn, partner_id, "ref-002", "key-002", "product-a", "device-002"
    )
    # Same reference but different key - should return existing order
    order2, created2 = orders.submit(
        db_conn, partner_id, "ref-002", "key-003", "product-a", "device-002"
    )
    assert created1 is True
    assert created2 is False  # Idempotent - reference already exists
    assert order1["order_id"] == order2["order_id"]


def test_submit_order_duplicate_key_returns_existing(db_conn, partner_id):
    """Test that resubmitting with the same key and details returns the existing order."""
    order1, created1 = orders.submit(
        db_conn, partner_id, "ref-003", "key-004", "product-a", "device-003"
    )
    # Same details (ref, key, product, device) = idempotent
    order2, created2 = orders.submit(
        db_conn, partner_id, "ref-003", "key-004", "product-a", "device-003"
    )
    assert created1 is True
    assert created2 is False
    assert order1["order_id"] == order2["order_id"]


def test_replay_key_is_reserved_for_the_same_order(db_conn, partner_id):
    order, _ = orders.submit(db_conn, partner_id, "ref-alias", "key-first", "product", "device")
    replay, created = orders.submit(db_conn, partner_id, "ref-alias", "key-alias", "product", "device")
    assert not created
    assert replay["order_id"] == order["order_id"]
    with pytest.raises(orders.Conflict):
        orders.submit(db_conn, partner_id, "different-ref", "key-alias", "product", "device")


def test_same_key_cannot_change_reference(db_conn, partner_id):
    orders.submit(db_conn, partner_id, "ref-original", "key-ref", "product", "device")
    with pytest.raises(orders.Conflict):
        orders.submit(db_conn, partner_id, "ref-changed", "key-ref", "product", "device")


def test_submit_order_conflict_reference_changed(db_conn, partner_id):
    """Test that reusing a reference with different product/device raises Conflict."""
    orders.submit(db_conn, partner_id, "ref-005", "key-005", "product-a", "device-005")
    with pytest.raises(orders.Conflict):
        # Different key AND different product/device = conflict
        orders.submit(
            db_conn, partner_id, "ref-005", "key-006", "product-b", "device-006"
        )


def test_submit_order_unknown_partner(db_conn):
    """Test that submitting for a non-existent partner raises UnknownPartner."""
    unknown_id = UUID("00000000-0000-0000-0000-000000000000")
    with pytest.raises(orders.UnknownPartner):
        orders.submit(db_conn, unknown_id, "ref-x", "key-x", "product-x", "device-x")


def test_get_order_retrieves_order_and_request(db_conn, partner_id):
    """Test that get_order returns order fields."""
    order, _ = orders.submit(
        db_conn, partner_id, "ref-007", "key-007", "product-c", "device-007"
    )
    retrieved = orders.get_order(db_conn, order["order_id"])
    assert retrieved is not None
    assert retrieved["order_id"] == order["order_id"]
    assert retrieved["partner_order_ref"] == "ref-007"
    assert retrieved["idempotency_key"] == "key-007"
    assert retrieved["status"] == "accepted"
