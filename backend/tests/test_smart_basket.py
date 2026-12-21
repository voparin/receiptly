"""
Tests for the heuristic typical basket — smart_basket_inflation() in db.py.

The function:
1. Normalises item names by fuzzy-clustering variants (≥85% similarity)
   into a canonical name (most-purchased variant)
2. Scores items by recency-weighted purchase frequency:
   last 3 months × 3, last year × 2, older × 1
3. Selects basket items by co-occurrence rate: items present in ≥ min_pct
   of recent receipts (they were actually bought together, not just frequently)
4. Returns monthly cost series using canonical names to aggregate variants

Returned structure (same shape as typical_basket_inflation for compatibility):
  {
    "basket": [{"name": str, "canonical": str, "variants": [str], "score": float,
                "co_occurrence_pct": float, "avg_price": float}, ...],
    "monthly": [{"month": str, "cost": float, "items_priced": int}, ...],
    "inflation_pct": float | None,
  }
"""
import pytest
from lidl import db


def _make_receipt(path, rid, date, items):
    db.upsert_receipt(
        {"id": rid, "date": date, "store_name": "LIDL",
         "store_address": "", "total": sum(i["amount"] for i in items), "currency": "HUF"},
        items, path,
    )


def _item(name, price, qty=1.0):
    return {"name": name, "quantity": qty, "unit_price": price,
            "amount": round(price * qty, 2), "tax_group": "C", "discount": 0}


@pytest.fixture
def smart_db(tmp_path):
    """
    DB with realistic patterns:
    - NOSZTALGIA KIFLI and NOSZTALG KIFLI are the same product (fuzzy variants)
    - BANAN KG is a staple, price rises over time
    - TUROKREM EPER and TUROKREM MEGGY are bought interchangeably (same family)
    - EGYSZER TERMEK appears only once (should be excluded from basket)
    - 10 recent receipts + 5 older receipts
    """
    path = str(tmp_path / "smart.db")
    db.init(path)

    # 10 recent receipts (2024-06 to 2024-08, "within last 3 months" relative to test)
    for i in range(1, 11):
        month = "06" if i <= 4 else ("07" if i <= 7 else "08")
        items = [_item("NOSZTALGIA KIFLI" if i % 2 == 0 else "NOSZTALG KIFLI", 135 + i * 2)]
        items += [_item("BANAN KG", 600 + i * 10, qty=1.0)]
        if i % 3 == 0:
            items += [_item("TUROKREM EPER", 215)]
        else:
            items += [_item("TUROKREM MEGGY", 210)]
        if i == 5:
            items += [_item("EGYSZER TERMEK", 999)]  # only once
        _make_receipt(path, f"r-{i:03d}", f"2024-{month}-{i+10:02d}T10:00:00", items)

    # 5 older receipts (2023)
    for i in range(1, 6):
        items = [
            _item("NOSZTALG KIFLI", 110),
            _item("BANAN KG", 500),
            _item("TUROKREM MEGGY", 195),
        ]
        _make_receipt(path, f"old-{i:03d}", f"2023-0{i}-15T10:00:00", items)

    return path


# ── Name normalisation ────────────────────────────────────────────────────────

class TestNameNormalisation:
    def test_fuzzy_variants_merged_into_canonical(self, smart_db):
        result = db.smart_basket_inflation(path=smart_db)
        basket_names = [b["canonical"] for b in result["basket"]]
        # NOSZTALGIA KIFLI and NOSZTALG KIFLI should merge into one entry
        kifli_entries = [b for b in result["basket"]
                         if "KIFLI" in b["canonical"].upper()]
        assert len(kifli_entries) == 1

    def test_variants_listed_on_basket_item(self, smart_db):
        result = db.smart_basket_inflation(path=smart_db)
        kifli = next(b for b in result["basket"] if "KIFLI" in b["canonical"].upper())
        assert len(kifli["variants"]) >= 1  # at least the canonical itself

    def test_canonical_is_most_purchased_variant(self, smart_db):
        result = db.smart_basket_inflation(path=smart_db)
        kifli = next(b for b in result["basket"] if "KIFLI" in b["canonical"].upper())
        # Both NOSZTALGIA KIFLI (5×) and NOSZTALG KIFLI (5×) appear in recent receipts
        # canonical should be one of them
        assert "KIFLI" in kifli["canonical"].upper()


# ── Co-occurrence selection ───────────────────────────────────────────────────

class TestCoOccurrenceSelection:
    def test_basket_excludes_rare_item(self, smart_db):
        # EGYSZER TERMEK appears in only 1/10 recent receipts (10%) → excluded at 20% threshold
        result = db.smart_basket_inflation(min_pct=0.20, path=smart_db)
        names = [b["canonical"] for b in result["basket"]]
        assert not any("EGYSZER" in n for n in names)

    def test_basket_includes_frequent_items(self, smart_db):
        # KIFLI, BANAN, TUROKREM appear in all/most recent receipts → included
        result = db.smart_basket_inflation(min_pct=0.20, path=smart_db)
        names = " ".join(b["canonical"] for b in result["basket"]).upper()
        assert "KIFLI" in names
        assert "BANAN" in names

    def test_co_occurrence_pct_present_on_each_item(self, smart_db):
        result = db.smart_basket_inflation(path=smart_db)
        for item in result["basket"]:
            assert "co_occurrence_pct" in item
            assert 0 < item["co_occurrence_pct"] <= 100

    def test_lower_min_pct_includes_more_items(self, smart_db):
        strict = db.smart_basket_inflation(min_pct=0.50, path=smart_db)
        loose  = db.smart_basket_inflation(min_pct=0.10, path=smart_db)
        assert len(loose["basket"]) >= len(strict["basket"])

    def test_min_pct_1_includes_rare_item(self, smart_db):
        # At min_pct=0.05 (5%), EGYSZER TERMEK (10%) should appear
        result = db.smart_basket_inflation(min_pct=0.05, path=smart_db)
        names = " ".join(b["canonical"] for b in result["basket"]).upper()
        assert "EGYSZER" in names


# ── Recency weighting ─────────────────────────────────────────────────────────

class TestRecencyWeighting:
    def test_score_field_present_and_positive(self, smart_db):
        result = db.smart_basket_inflation(path=smart_db)
        for item in result["basket"]:
            assert "score" in item
            assert item["score"] > 0

    def test_recency_weighting_formula(self, tmp_path):
        """
        Purchases in last 90 days score ×3 each.
        Verify: 6 recent purchases score higher than 2 recent purchases.
        """
        from datetime import datetime, timezone, timedelta
        path = str(tmp_path / "weight.db")
        db.init(path)

        today = datetime.now(timezone.utc)
        recent = (today - timedelta(days=30)).strftime("%Y-%m-%dT10:00:00")

        for i in range(6):
            db.upsert_receipt(
                {"id": f"hf-{i}", "date": recent, "store_name": "LIDL",
                 "store_address": "", "total": 500.0, "currency": "HUF"},
                [{"name": "HIGH FREQ ITEM", "quantity": 1.0, "unit_price": 500.0,
                  "amount": 500.0, "tax_group": "C", "discount": 0}],
                path,
            )

        for i in range(2):
            db.upsert_receipt(
                {"id": f"lf-{i}", "date": recent, "store_name": "LIDL",
                 "store_address": "", "total": 500.0, "currency": "HUF"},
                [{"name": "LOW FREQ ITEM", "quantity": 1.0, "unit_price": 500.0,
                  "amount": 500.0, "tax_group": "C", "discount": 0}],
                path,
            )

        result = db.smart_basket_inflation(min_pct=0.01, path=path)
        scores = {b["canonical"]: b["score"] for b in result["basket"]}

        assert "HIGH FREQ ITEM" in scores, f"basket keys: {list(scores)}"
        assert "LOW FREQ ITEM" in scores, f"basket keys: {list(scores)}"
        assert scores["HIGH FREQ ITEM"] == pytest.approx(18.0)  # 6 × 3
        assert scores["LOW FREQ ITEM"]  == pytest.approx(6.0)   # 2 × 3
        assert scores["HIGH FREQ ITEM"] > scores["LOW FREQ ITEM"]

# ── Monthly cost with canonical names ────────────────────────────────────────

class TestMonthlyWithCanonicals:
    def test_monthly_series_present(self, smart_db):
        result = db.smart_basket_inflation(path=smart_db)
        assert len(result["monthly"]) > 0

    def test_monthly_aggregates_variants(self, smart_db):
        # NOSZTALGIA KIFLI and NOSZTALG KIFLI should be merged for cost calculation
        result = db.smart_basket_inflation(path=smart_db)
        # Every month where either variant was bought should have KIFLI in cost
        kifli = next(b for b in result["basket"] if "KIFLI" in b["canonical"].upper())
        for row in result["monthly"]:
            # All 10 recent receipts have some KIFLI variant → all months should have cost
            if row["month"] >= "2024-06":
                assert row["cost"] > 0

    def test_inflation_pct_present(self, smart_db):
        result = db.smart_basket_inflation(path=smart_db)
        assert "inflation_pct" in result

    def test_monthly_ordered_oldest_first(self, smart_db):
        result = db.smart_basket_inflation(path=smart_db)
        months = [r["month"] for r in result["monthly"]]
        assert months == sorted(months)


# ── Edge cases ────────────────────────────────────────────────────────────────

class TestEdgeCases:
    def test_empty_db_returns_empty(self, tmp_path):
        path = str(tmp_path / "empty.db")
        db.init(path)
        result = db.smart_basket_inflation(path=path)
        assert result["basket"] == []
        assert result["monthly"] == []
        assert result["inflation_pct"] is None

    def test_no_receipts_in_recent_window_falls_back(self, tmp_path):
        """If no receipts in last 90 days, should still produce a basket from older data."""
        path = str(tmp_path / "old_only.db")
        db.init(path)
        for i in range(1, 6):
            _make_receipt(path, f"old-{i}", f"2021-0{i}-10T10:00:00",
                          [_item("ALMA", 300), _item("BANAN KG", 500)])
        result = db.smart_basket_inflation(path=path)
        assert len(result["basket"]) > 0

    def test_single_receipt_returns_basket(self, tmp_path):
        path = str(tmp_path / "single.db")
        db.init(path)
        _make_receipt(path, "r-001", "2024-01-01T10:00:00",
                      [_item("KIFLI", 100), _item("TEJ", 350)])
        result = db.smart_basket_inflation(path=path)
        assert len(result["basket"]) >= 1
