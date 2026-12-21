import os
import unittest
from contextlib import nullcontext
from io import BytesIO
import re
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import insert

from backend.api.bulk_orders import CONTENT_TYPE, HEADERS, _row_order
from backend.core.auth import get_auth_context
from backend.core.orm import Partner
from backend.core.session import workflow_session
from backend.main import app


class BulkOrdersTest(unittest.TestCase):
    def setUp(self):
        self.ctx = SimpleNamespace(
            is_admin=True,
            partner_ids=frozenset(),
            permissions=frozenset({"bulk:template", "orders:write"}),
        )
        app.dependency_overrides[get_auth_context] = lambda: self.ctx
        self.addCleanup(app.dependency_overrides.clear)
        self.client = TestClient(app)
        self.partner = str(uuid4())

    def workbook(self, rows):
        response = self.client.get("/activation-orders/bulk/template")
        self.assertEqual(response.status_code, 200)
        workbook = load_workbook(BytesIO(response.content))
        for row_number, values in enumerate(rows, start=2):
            for column, value in enumerate(values, start=1):
                workbook["Orders"].cell(row_number, column, value)
        data = BytesIO()
        workbook.save(data)
        return data.getvalue()

    def row(self, reference="ref", msisdn="15551234567", partner=None):
        return [partner or self.partner, reference, "spec", "", "012345678901234", msisdn, "OSS_LOCAL",
                "ACTIVE", "NIDD", "example.apn", "US,CA", "STANDARD", "1", ""]

    def post(self, data):
        return self.client.post("/activation-orders/bulk/import", content=data, headers={"Content-Type": CONTENT_TYPE})

    def test_template_and_partial_row_results(self):
        data = self.workbook([self.row(), self.row("numeric", msisdn=15551234567), self.row("formula")])
        workbook = load_workbook(BytesIO(data))
        self.assertEqual(tuple(cell.value for cell in workbook["Orders"][1]), HEADERS)
        self.assertEqual(workbook["Orders"]["E2"].number_format, "@")
        workbook["Orders"]["E4"] = "=1+2"
        stream = BytesIO()
        workbook.save(stream)
        with patch("backend.api.bulk_orders.connect", return_value=nullcontext(None)), \
                patch("backend.api.bulk_orders.generate_batch_id", return_value="MB202612201253_1234"), \
                patch("backend.api.bulk_orders.create_service_order", return_value={"id": "test-order"}) as create:
            response = self.post(stream.getvalue())
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["batchId"], "MB202612201253_1234")
        self.assertEqual(response.json()["results"][0]["batchId"], "MB202612201253_1234")
        self.assertEqual(response.json()["results"][0]["message"], "New activation order created.")
        self.assertEqual((response.json()["created"], response.json()["replayed"]), (1, 0))
        self.assertEqual((response.json()["accepted"], response.json()["rejected"]), (1, 2))
        self.assertEqual(create.call_args.args[0].serviceOrderItem[0].service.serviceCharacteristic[0].value,
                         "012345678901234")
        self.assertIn("entered as text", response.json()["results"][1]["message"])
        self.assertIn("formula", response.json()["results"][2]["message"])

    def test_rejects_bad_workbooks_and_oversized_input(self):
        self.assertEqual(self.post(b"not an excel file").status_code, 400)
        workbook = load_workbook(BytesIO(self.workbook([self.row()])))
        workbook["Orders"]["A1"] = "wrong"
        stream = BytesIO()
        workbook.save(stream)
        self.assertEqual(self.post(stream.getvalue()).status_code, 400)
        self.assertEqual(self.post(b"x" * (2 * 1024 * 1024 + 1)).status_code, 413)
        self.assertEqual(self.client.post("/activation-orders/bulk/import", content=b"x").status_code, 415)

    def test_rejects_more_than_500_rows_before_submitting(self):
        workbook = load_workbook(BytesIO(self.workbook([self.row()])))
        workbook["Orders"]["A502"] = self.partner
        stream = BytesIO()
        workbook.save(stream)
        with patch("backend.api.bulk_orders.create_service_order") as create:
            self.assertEqual(self.post(stream.getvalue()).status_code, 400)
        create.assert_not_called()

    def test_accepts_500_rows(self):
        data = self.workbook([self.row(f"reference-{index}") for index in range(500)])
        with patch("backend.api.bulk_orders.connect", return_value=nullcontext(None)), \
                patch("backend.api.bulk_orders.generate_batch_id", return_value="MB202612201253_5678"), \
                patch("backend.api.bulk_orders.create_service_order", return_value={"id": "test-order"}) as create:
            response = self.post(data)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertRegex(response.json()["batchId"], r"^MB\d{12}_\d{4}$")
        self.assertEqual(response.json()["accepted"], 500)
        self.assertEqual(create.call_count, 500)

    def test_requires_authentication(self):
        app.dependency_overrides.clear()
        self.assertEqual(self.client.get("/activation-orders/bulk/template").status_code, 401)
        self.assertEqual(self.client.get("/activation-orders/bulk/sample").status_code, 401)
        self.assertEqual(self.post(b"anything").status_code, 401)

    def test_sample_workbook_download_is_valid_for_import(self):
        response = self.client.get(f"/activation-orders/bulk/sample?count=5&partner_id={self.partner}")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["content-type"], CONTENT_TYPE)
        self.assertRegex(
            response.headers["content-disposition"],
            r'filename="MB\d{12}_\d{4}_activation-orders-sample-5\.xlsx"',
        )
        workbook = load_workbook(BytesIO(response.content))
        sheet = workbook["Orders"]
        self.assertEqual(tuple(cell.value for cell in sheet[1]), HEADERS)
        rows = list(sheet.iter_rows(min_row=2, max_row=6, max_col=len(HEADERS)))
        self.assertEqual(len(rows), 5)
        for cells in rows:
            order = _row_order(cells)
            self.assertEqual(str(order.partnerId), self.partner)
        self.assertEqual(self.client.get("/activation-orders/bulk/sample?count=0").status_code, 422)
        self.assertEqual(self.client.get("/activation-orders/bulk/sample?count=501").status_code, 422)


    @unittest.skipUnless(os.getenv("OSS_DUPLICATE_TEST") == "1", "requires a disposable PostgreSQL database")
    def test_partial_import_uses_authorization_idempotency_and_duplicate_checks(self):
        with workflow_session() as session:
            session.execute(insert(Partner).values(
                partner_id=self.partner, external_partner_id=self.partner, status="active",
            ))
        self.ctx.is_admin = False
        self.ctx.partner_ids = frozenset({UUID(self.partner)})
        data = self.workbook([self.row("first"), self.row("second"), self.row("foreign", partner=str(uuid4()))])
        result = self.post(data)
        self.assertEqual(result.status_code, 200, result.text)
        rows = result.json()["results"]
        self.assertEqual([row["status"] for row in rows], ["accepted", "rejected", "rejected"])
        self.assertIn("partner, device and subscription", rows[1]["message"])
        self.assertIn("forbidden", rows[2]["message"].lower())
        retry = self.post(data)
        self.assertEqual(retry.json()["results"][0]["orderId"], rows[0]["orderId"])


if __name__ == "__main__":
    unittest.main()
