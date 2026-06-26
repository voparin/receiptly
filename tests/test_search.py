"""
Tests for lidl/search.py — the fuzzy search layer on top of db.search_items().

Exact substring/case-insensitive/partial matching is covered by test_db.py::TestSearch.
This file focuses exclusively on the fuzzy fallback behaviour.
"""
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


class TestFuzzyFallback:
    def test_typo_is_corrected_to_exact_item(self, tmp_db):
        # "Bananaa" has no SQL LIKE match → falls back to fuzzy → must return "Banana"
        results = search("Bananaa", tmp_db)
        assert len(results) == 1
        assert results[0]["name"] == "Banana"

    def test_fuzzy_does_not_return_unrelated_items(self, tmp_db):
        # A query with no close match at all returns empty, not garbage
        results = search("zzznomatch", tmp_db)
        assert results == []

    def test_fuzzy_on_empty_db_returns_empty(self, tmp_path):
        path = str(tmp_path / "empty.db")
        db.init(path)
        results = search("banana", path)
        assert results == []

    def test_sql_match_takes_priority_over_fuzzy(self, tmp_db):
        # "Apple" is an exact substring hit — fuzzy should NOT be invoked
        # (verify by checking the result is specific and correct)
        results = search("Apple", tmp_db)
        assert len(results) == 1
        assert results[0]["name"] == "Apple Juice"
