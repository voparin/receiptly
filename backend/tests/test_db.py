import pytest
import tempfile
import os
from lidl import db


@pytest.fixture
def tmp_db(tmp_path):
    path = str(tmp_path / "test.db")
    db.init(path)
    return path


RECEIPT_A = {
    "id": "receipt-001",
    "date": "2024-03-15T10:30:00",
    "store_name": "LIDL Budapest",
    "store_address": "Kossuth u. 1",
    "total": 4250.0,
    "currency": "HUF",
}

ITEMS_A = [
    {"name": "Banana", "quantity": 1.2, "unit_price": 599.0, "amount": 718.8, "tax_group": "27%", "discount": 0},
    {"name": "Tej 2.8%", "quantity": 2.0, "unit_price": 389.0, "amount": 778.0, "tax_group": "5%", "discount": 0},
    {"name": "Kenyér", "quantity": 1.0, "unit_price": 450.0, "amount": 450.0, "tax_group": "18%", "discount": 50.0},
]

RECEIPT_B = {
    "id": "receipt-002",
    "date": "2024-06-20T14:00:00",
    "store_name": "LIDL Miskolc",
    "store_address": "Bajcsy u. 5",
    "total": 1200.0,
    "currency": "HUF",
}

ITEMS_B = [
    {"name": "Banán", "quantity": 0.8, "unit_price": 599.0, "amount": 479.2, "tax_group": "27%", "discount": 0},
    {"name": "Alma", "quantity": 1.0, "unit_price": 720.0, "amount": 720.0, "tax_group": "27%", "discount": 0},
]


class TestInit:
    def test_creates_tables(self, tmp_db):
        import sqlite3
        conn = sqlite3.connect(tmp_db)
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert "receipts" in tables
        assert "line_items" in tables
        conn.close()

    def test_idempotent(self, tmp_db):
        # Calling init twice must not raise AND must leave tables intact
        db.init(tmp_db)
        db.init(tmp_db)
        import sqlite3
        conn = sqlite3.connect(tmp_db)
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()}
        conn.close()
        assert "receipts" in tables
        assert "line_items" in tables


class TestUpsert:
    def test_inserts_receipt_and_items(self, tmp_db):
        db.upsert_receipt(RECEIPT_A, ITEMS_A, tmp_db)
        assert db.receipt_count(tmp_db) == 1

    def test_upsert_replaces_items(self, tmp_db):
        db.upsert_receipt(RECEIPT_A, ITEMS_A, tmp_db)
        updated_items = [{"name": "Orange", "quantity": 1.0, "unit_price": 300.0, "amount": 300.0, "tax_group": "27%", "discount": 0}]
        db.upsert_receipt(RECEIPT_A, updated_items, tmp_db)

        import sqlite3
        conn = sqlite3.connect(tmp_db)
        count = conn.execute("SELECT COUNT(*) FROM line_items WHERE receipt_id = 'receipt-001'").fetchone()[0]
        conn.close()
        assert count == 1

    def test_multiple_receipts(self, tmp_db):
        db.upsert_receipt(RECEIPT_A, ITEMS_A, tmp_db)
        db.upsert_receipt(RECEIPT_B, ITEMS_B, tmp_db)
        assert db.receipt_count(tmp_db) == 2


class TestSearch:
    def setup_method(self):
        pass

    def test_exact_match(self, tmp_db):
        db.upsert_receipt(RECEIPT_A, ITEMS_A, tmp_db)
        results = db.search_items("Banana", tmp_db)
        assert len(results) == 1
        assert results[0]["name"] == "Banana"

    def test_case_insensitive(self, tmp_db):
        db.upsert_receipt(RECEIPT_A, ITEMS_A, tmp_db)
        results = db.search_items("banana", tmp_db)
        assert len(results) == 1

    def test_partial_match(self, tmp_db):
        db.upsert_receipt(RECEIPT_A, ITEMS_A, tmp_db)
        db.upsert_receipt(RECEIPT_B, ITEMS_B, tmp_db)
        results = db.search_items("ban", tmp_db)
        assert len(results) == 2

    def test_no_match(self, tmp_db):
        db.upsert_receipt(RECEIPT_A, ITEMS_A, tmp_db)
        results = db.search_items("zzznomatch", tmp_db)
        assert results == []

    def test_results_ordered_by_date_desc(self, tmp_db):
        db.upsert_receipt(RECEIPT_A, ITEMS_A, tmp_db)
        db.upsert_receipt(RECEIPT_B, ITEMS_B, tmp_db)
        results = db.search_items("ban", tmp_db)
        assert results[0]["date"] > results[1]["date"]

    def test_result_has_receipt_fields(self, tmp_db):
        db.upsert_receipt(RECEIPT_A, ITEMS_A, tmp_db)
        results = db.search_items("Banana", tmp_db)
        r = results[0]
        assert r["receipt_id"] == "receipt-001"
        assert r["store_name"] == "LIDL Budapest"
        assert r["currency"] == "HUF"


class TestGetReceipt:
    def test_returns_receipt_and_items(self, tmp_db):
        db.upsert_receipt(RECEIPT_A, ITEMS_A, tmp_db)
        receipt, items = db.get_receipt("receipt-001", tmp_db)
        assert receipt is not None
        assert receipt["store_name"] == "LIDL Budapest"
        assert len(items) == 3

    def test_unknown_id_returns_none(self, tmp_db):
        receipt, items = db.get_receipt("nonexistent", tmp_db)
        assert receipt is None
        assert items == []


class TestStats:
    def test_empty_db(self, tmp_db):
        s = db.stats(tmp_db)
        assert s["total_receipts"] == 0
        assert s["total_spend"] == 0

    def test_with_data(self, tmp_db):
        db.upsert_receipt(RECEIPT_A, ITEMS_A, tmp_db)
        db.upsert_receipt(RECEIPT_B, ITEMS_B, tmp_db)
        s = db.stats(tmp_db)
        assert s["total_receipts"] == 2
        assert s["total_spend"] == pytest.approx(5450.0)
        assert s["earliest"] == "2024-03-15T10:30:00"
        assert s["latest"] == "2024-06-20T14:00:00"
        assert len(s["top_items"]) > 0
