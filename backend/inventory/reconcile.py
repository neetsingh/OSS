"""Report drift between the live order inventory and simulator records."""

import argparse
import json
import time
from collections import Counter

from sqlalchemy import String, cast, literal, or_, select, union_all

from backend.core.connection_compat import statement_executor
from backend.core.config import load_workflow_environment
from backend.core.orm import ActivationOperation, OrderRequest, ServiceInstance, ServiceOrder, SimulatorOperation
from backend.core.session import workflow_session as connect

load_workflow_environment()


def reconcile(conn, references: set[str] | None = None):
    """Compare terminal workflow records in the caller's transaction."""
    workflow = select(
        ServiceOrder.order_id, ServiceOrder.status.label("order_status"), ServiceOrder.partner_id,
        ServiceOrder.service_id, OrderRequest.product_ref, OrderRequest.device_ref,
        ActivationOperation.operation_id, SimulatorOperation.operation_id.label("simulator_id"),
        SimulatorOperation.product_ref.label("simulator_product"),
        SimulatorOperation.device_ref.label("simulator_device"),
        ServiceInstance.service_id.label("inventory_id"),
        ServiceInstance.partner_id.label("inventory_partner"),
        ServiceInstance.product_ref.label("inventory_product"),
        ServiceInstance.protected_device_ref.label("inventory_device"),
        ServiceInstance.configuration_state,
    ).outerjoin(OrderRequest, OrderRequest.order_id == ServiceOrder.order_id).outerjoin(
        ActivationOperation, (ActivationOperation.order_id == ServiceOrder.order_id)
        & (ActivationOperation.operation_kind == "activate"),
    ).outerjoin(SimulatorOperation, SimulatorOperation.operation_id == ActivationOperation.operation_id).outerjoin(
        ServiceInstance, ServiceInstance.service_id == ServiceOrder.service_id,
    ).where(ServiceOrder.status.in_(("completed", "manual_review", "failed"))).cte("workflow")
    w = workflow.c

    def finding(category, condition):
        return select(literal(category).label("category"), cast(w.order_id, String).label("reference")).where(condition)

    drift = union_all(
        finding("completed_missing_simulator", (w.order_status == "completed") & w.simulator_id.is_(None)),
        finding("completed_missing_inventory", (w.order_status == "completed") & w.inventory_id.is_(None)),
        finding("activation_without_completed_order", w.order_status.in_(("manual_review", "failed")) & w.simulator_id.is_not(None)),
        finding("record_mismatch", (w.order_status == "completed") & w.simulator_id.is_not(None)
                & w.inventory_id.is_not(None) & or_(
                    w.product_ref.is_distinct_from(w.simulator_product),
                    w.device_ref.is_distinct_from(w.simulator_device),
                    w.product_ref.is_distinct_from(w.inventory_product),
                    w.device_ref.is_distinct_from(w.inventory_device),
                    w.partner_id.is_distinct_from(w.inventory_partner),
                    w.configuration_state.is_distinct_from("configured"),
                )),
        select(literal("orphan_simulator_operation").label("category"),
               cast(SimulatorOperation.operation_id, String).label("reference")).outerjoin(
            ActivationOperation, ActivationOperation.operation_id == SimulatorOperation.operation_id,
        ).where(ActivationOperation.operation_id.is_(None)),
        select(literal("unlinked_inventory").label("category"),
               cast(ServiceInstance.service_id, String).label("reference")).outerjoin(
            ServiceOrder, ServiceOrder.service_id == ServiceInstance.service_id,
        ).where(ServiceOrder.order_id.is_(None)),
    ).subquery()
    query = select(drift.c.category, drift.c.reference)
    if references is not None:
        query = query.where(drift.c.reference.in_(references))
    findings = [dict(row) for row in statement_executor(conn).execute(
        query.order_by(drift.c.category, drift.c.reference)
    ).mappings()]
    return {"counts": dict(Counter(item["category"] for item in findings)), "findings": findings}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Run once instead of every 60 seconds")
    args = parser.parse_args()
    while True:
        with connect() as conn:
            conn.connection(execution_options={
                "isolation_level": "REPEATABLE READ", "postgresql_readonly": True,
            })
            result = reconcile(conn)
        print(json.dumps({"job": "inventory_reconciliation", **result}), flush=True)
        if args.once:
            return
        time.sleep(60)


if __name__ == "__main__":
    main()
