import csv
import io
import re
from uuid import uuid4

import pytest

from backend.api.orders import CSV_COLUMNS, build_order_history_csv
from backend.api.tmf_orders_inventory import _batch_id_override, inventory_result, order_batch_scope, order_result
from backend.orders.service import generate_batch_id


def test_generate_batch_id_formats():
    sb = generate_batch_id("SB")
    mb = generate_batch_id("MB")
    assert re.fullmatch(r"SB\d{12}_\d{4}", sb)
    assert re.fullmatch(r"MB\d{12}_\d{4}", mb)


def test_generate_batch_id_rejects_unknown_prefix():
    with pytest.raises(ValueError):
        generate_batch_id("XX")  # type: ignore[arg-type]


def test_order_batch_scope_sets_and_resets():
    assert _batch_id_override.get() is None
    with order_batch_scope("MB202612201253_0001"):
        assert _batch_id_override.get() == "MB202612201253_0001"
    assert _batch_id_override.get() is None


def test_order_and_inventory_results_include_batch_id():
    order_id = uuid4()
    partner_id = uuid4()
    service_id = uuid4()
    order = order_result({
        "order_id": order_id,
        "partner_order_ref": "ORD-1",
        "partner_id": partner_id,
        "batch_id": "SB202612201253_0042",
        "status": "accepted",
        "correlation_id": "corr-1",
        "created_at": None,
        "updated_at": None,
        "ntn_payload": {"category": "NTN_ACTIVATION", "serviceOrderItem": []},
    })
    assert next(iter(order.keys())) == "batchId"
    assert order["batchId"] == "SB202612201253_0042"

    service = inventory_result({
        "service_id": service_id,
        "partner_id": partner_id,
        "protected_device_ref": "356938035643809",
        "configuration_state": "configured",
        "product_ref": "NTN_IoT_Connectivity_CFS",
        "order_id": order_id,
        "partner_order_ref": "ORD-1",
        "batch_id": "MB202612201253_9999",
        "operation_id": uuid4(),
        "updated_at": None,
    })
    assert next(iter(service.keys())) == "batchId"
    assert service["batchId"] == "MB202612201253_9999"


def test_order_history_csv_includes_batch_id():
    assert CSV_COLUMNS[0] == "batch_id"
    output = build_order_history_csv([{
        "order_id": str(uuid4()),
        "partner_order_ref": "ORD-2",
        "batch_id": "SB202612201253_1234",
        "external_partner_id": "demo-partner",
        "partner_id": str(uuid4()),
        "status": "completed",
    }])
    reader = list(csv.DictReader(io.StringIO(output)))
    assert len(reader) == 1
    assert reader[0]["batch_id"] == "SB202612201253_1234"
