"""
Tests for typical_basket_inflation() in db.py.

The function returns:
  {
    "basket": [{"name": str, "times": int, "avg_price": float}, ...],
    "monthly": [{"month": str, "cost": float, "items_priced": int}, ...],
  }

- basket: top N items by purchase frequency
- monthly: for each month, the sum of that month's avg unit price for each basket item
  that was purchased that month. items_priced = how many basket items had a price that month.
"""
import pytest
from lidl import db


@pytest.fixture
def basket_db(tmp_path):
    """
    5 months of data, 3 items:
    - KIFLI: bought every month, price rises 100→150
    - BANAN: bought every month, price rises 500→600
    - TEJ:   only bought in first 2 months (to test partial coverage)
    """
    path = str(tmp_path / "basket.db")
    db.init(path)

    months = ["2024-01", "2024-02", "2024-03", "2024-04", "2024-05"]
    kifli_prices  = [100, 110, 120, 130, 150]
    banan_prices  = [500, 520, 540, 560, 600]
    tej_prices    = [300, 320, None, None, None]

    for i, month in enumerate(months):
        rid = f"r-{i+1:02d}"
        items = [
            {"name": "KIFLI", "quantity": 4.0, "unit_price": kifli_prices[i],
             "amount": kifli_prices[i] * 4, "tax_group": "C", "discount": 0},
            {"name": "BANAN KG", "quantity": 1.0, "unit_price": banan_prices[i],
             "amount": banan_prices[i], "tax_group": "C", "discount": 0},
        ]
        if tej_prices[i] is not None:
            items.append({"name": "TEJ", "quantity": 1.0, "unit_price": tej_prices[i],
                          "amount": tej_prices[i], "tax_group": "B", "discount": 0})
        db.upsert_receipt(
            {"id": rid, "date": f"{month}-15T10:00:00", "store_name": "LIDL",
             "store_address": "", "total": sum(it["amount"] for it in items), "currency": "HUF"},
            items, path,
        )
    return path


class TestTypicalBasketDefinition:
    def test_returns_basket_and_monthly_keys(self, basket_db):
        result = db.typical_basket_inflation(top_n=3, path=basket_db)
        assert "basket" in result
        assert "monthly" in result

    def test_basket_length_respects_top_n(self, basket_db):
        result = db.typical_basket_inflation(top_n=2, path=basket_db)
        assert len(result["basket"]) == 2

    def test_basket_sorted_by_times_desc(self, basket_db):
        result = db.typical_basket_inflation(top_n=3, path=basket_db)
        times = [b["times"] for b in result["basket"]]
        assert times == sorted(times, reverse=True)

    def test_basket_items_have_required_fields(self, basket_db):
        result = db.typical_basket_inflation(top_n=2, path=basket_db)
        for item in result["basket"]:
            assert "name" in item
            assert "times" in item
            assert "avg_price" in item

    def test_kifli_and_banan_in_basket(self, basket_db):
        result = db.typical_basket_inflation(top_n=2, path=basket_db)
        names = {b["name"] for b in result["basket"]}
        assert "KIFLI" in names
        assert "BANAN KG" in names

    def test_tej_excluded_when_top_n_2(self, basket_db):
        # TEJ only bought 2 times, KIFLI and BANAN bought 5 times each
        result = db.typical_basket_inflation(top_n=2, path=basket_db)
        names = {b["name"] for b in result["basket"]}
        assert "TEJ" not in names

    def test_basket_avg_price_is_overall_average(self, basket_db):
        result = db.typical_basket_inflation(top_n=3, path=basket_db)
        kifli = next(b for b in result["basket"] if b["name"] == "KIFLI")
        # prices: 100,110,120,130,150 → avg = 122
        assert kifli["avg_price"] == pytest.approx(122.0)


class TestMonthlyBasketCost:
    def test_monthly_has_entry_per_month(self, basket_db):
        result = db.typical_basket_inflation(top_n=2, path=basket_db)
        months = [r["month"] for r in result["monthly"]]
        assert months == ["2024-01", "2024-02", "2024-03", "2024-04", "2024-05"]

    def test_monthly_ordered_oldest_first(self, basket_db):
        result = db.typical_basket_inflation(top_n=2, path=basket_db)
        months = [r["month"] for r in result["monthly"]]
        assert months == sorted(months)

    def test_monthly_cost_is_sum_of_basket_prices(self, basket_db):
        # top_n=2 → KIFLI + BANAN
        # Jan: KIFLI=100, BANAN=500 → cost=600
        result = db.typical_basket_inflation(top_n=2, path=basket_db)
        jan = next(r for r in result["monthly"] if r["month"] == "2024-01")
        assert jan["cost"] == pytest.approx(600.0)

    def test_monthly_cost_increases_with_prices(self, basket_db):
        result = db.typical_basket_inflation(top_n=2, path=basket_db)
        costs = [r["cost"] for r in result["monthly"]]
        assert costs[-1] > costs[0]  # May basket costs more than Jan

    def test_items_priced_reflects_basket_coverage(self, basket_db):
        # top_n=3: KIFLI+BANAN+TEJ. TEJ missing from months 3-5
        result = db.typical_basket_inflation(top_n=3, path=basket_db)
        jan = next(r for r in result["monthly"] if r["month"] == "2024-01")
        mar = next(r for r in result["monthly"] if r["month"] == "2024-03")
        assert jan["items_priced"] == 3   # all three in Jan
        assert mar["items_priced"] == 2   # TEJ missing in Mar

    def test_month_only_includes_items_purchased_that_month(self, basket_db):
        # TEJ not bought in 2024-03 → cost should be KIFLI+BANAN only
        result = db.typical_basket_inflation(top_n=3, path=basket_db)
        mar = next(r for r in result["monthly"] if r["month"] == "2024-03")
        # KIFLI=120, BANAN=540 → 660
        assert mar["cost"] == pytest.approx(660.0)

    def test_empty_db_returns_empty_lists(self, tmp_path):
        path = str(tmp_path / "empty.db")
        db.init(path)
        result = db.typical_basket_inflation(top_n=5, path=path)
        assert result["basket"] == []
        assert result["monthly"] == []


class TestInflationMetrics:
    def test_result_contains_inflation_pct(self, basket_db):
        result = db.typical_basket_inflation(top_n=2, path=basket_db)
        assert "inflation_pct" in result

    def test_inflation_pct_is_positive(self, basket_db):
        # Prices only go up in our fixture
        result = db.typical_basket_inflation(top_n=2, path=basket_db)
        assert result["inflation_pct"] > 0

    def test_inflation_pct_calculation(self, basket_db):
        # Jan: 600, May: 750 → (750-600)/600 * 100 = 25%
        result = db.typical_basket_inflation(top_n=2, path=basket_db)
        assert result["inflation_pct"] == pytest.approx(25.0)

    def test_inflation_pct_is_none_when_single_month(self, tmp_path):
        path = str(tmp_path / "single.db")
        db.init(path)
        db.upsert_receipt(
            {"id": "s-001", "date": "2024-01-15T10:00:00", "store_name": "LIDL",
             "store_address": "", "total": 500.0, "currency": "HUF"},
            [{"name": "ITEM", "quantity": 1.0, "unit_price": 500.0,
              "amount": 500.0, "tax_group": "C", "discount": 0}],
            path,
        )
        result = db.typical_basket_inflation(top_n=1, path=path)
        assert result["inflation_pct"] is None
