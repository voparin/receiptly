import pytest
from lidl import db
from lidl.search import search

RECEIPT = {
    "id": "r-001",
    "date": "2024-05-10T09:00:00",
    "store_name": "LIDL Test",
    "store_address": "Test u. 1",
    "total": 2000.0,
    "currency": "HUF",
}

ITEMS = [
    {"name": "Banana", "quantity": 1.0, "unit_price": 600.0, "amount": 600.0, "tax_group": "27%", "discount": 0},
    {"name": "Apple Juice", "quantity": 1.0, "unit_price": 400.0, "amount": 400.0, "tax_group": "27%", "discount": 0},
    {"name": "Whole Milk", "quantity": 2.0, "unit_price": 400.0, "amount": 800.0, "tax_group": "5%", "discount": 0},
]


@pytest.fixture
def tmp_db(tmp_path):
    path = str(tmp_path / "test.db")
    db.init(path)
    db.upsert_receipt(RECEIPT, ITEMS, path)
    return path


class TestExactSearch:
    def test_finds_by_substring(self, tmp_db):
        results = search("Banana", tmp_db)
        assert len(results) == 1
        assert results[0]["name"] == "Banana"

    def test_case_insensitive(self, tmp_db):
        results = search("banana", tmp_db)
        assert len(results) == 1

    def test_partial_substring(self, tmp_db):
        results = search("milk", tmp_db)
        assert len(results) == 1
        assert "Milk" in results[0]["name"]


class TestFuzzyFallback:
    def test_typo_is_corrected(self, tmp_db):
        # "Bananaa" should fuzzy-match "Banana"
        results = search("Bananaa", tmp_db)
        assert len(results) >= 1
        assert any("Banana" in r["name"] for r in results)

    def test_no_match_returns_empty(self, tmp_db):
        results = search("zzznomatch", tmp_db)
        assert results == []

    def test_empty_db_returns_empty(self, tmp_path):
        path = str(tmp_path / "empty.db")
        db.init(path)
        results = search("banana", path)
        assert results == []
