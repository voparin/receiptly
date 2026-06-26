import pytest
from lidl import db
from tests.conftest import RECEIPTS, ITEMS


@pytest.fixture
def tmp_db(seeded_db):
    return seeded_db


class TestMonthlySpend:
    def test_returns_correct_months(self, tmp_db):
        rows = db.monthly_spend(tmp_db)
        months = [r["month"] for r in rows]
        assert months == ["2023-01", "2023-02", "2024-01", "2024-02"]

    def test_spend_per_month(self, tmp_db):
        rows = {r["month"]: r for r in db.monthly_spend(tmp_db)}
        assert rows["2023-01"]["spend"] == pytest.approx(5000.0)
        assert rows["2023-02"]["spend"] == pytest.approx(1500.0)
        assert rows["2024-01"]["spend"] == pytest.approx(4000.0)

    def test_receipt_count_per_month(self, tmp_db):
        rows = {r["month"]: r for r in db.monthly_spend(tmp_db)}
        assert rows["2023-01"]["receipts"] == 2
        assert rows["2023-02"]["receipts"] == 1

    def test_avg_basket(self, tmp_db):
        rows = {r["month"]: r for r in db.monthly_spend(tmp_db)}
        assert rows["2023-01"]["avg_basket"] == pytest.approx(2500.0)

    def test_empty_db(self, tmp_path):
        path = str(tmp_path / "empty.db")
        db.init(path)
        assert db.monthly_spend(path) == []


class TestSpendByWeekday:
    def test_returns_weekdays_present(self, tmp_db):
        rows = db.spend_by_weekday(tmp_db)
        weekdays = {r["weekday"] for r in rows}
        # r-001,r-002,r-005=Thursday(4), r-003=Saturday(6), r-004=Wednesday(3)
        assert 4 in weekdays  # Thursday
        assert 3 in weekdays  # Wednesday

    def test_thursday_has_three_receipts(self, tmp_db):
        rows = {r["weekday"]: r for r in db.spend_by_weekday(tmp_db)}
        assert rows[4]["receipts"] == 3  # r-001, r-002, r-005

    def test_spend_totals_match_all_receipts(self, tmp_db):
        rows = db.spend_by_weekday(tmp_db)
        total = sum(r["spend"] for r in rows)
        assert total == pytest.approx(sum(r["total"] for r in RECEIPTS))


class TestSpendByStore:
    def test_stores_present(self, tmp_db):
        rows = db.spend_by_store(tmp_db)
        names = [r["store_name"] for r in rows]
        assert "LIDL Bp Váci" in names
        assert "LIDL Bp Király" in names

    def test_sorted_by_spend_desc(self, tmp_db):
        rows = db.spend_by_store(tmp_db)
        spends = [r["spend"] for r in rows]
        assert spends == sorted(spends, reverse=True)

    def test_vaci_totals(self, tmp_db):
        rows = {r["store_name"]: r for r in db.spend_by_store(tmp_db)}
        assert rows["LIDL Bp Váci"]["spend"] == pytest.approx(9000.0)
        assert rows["LIDL Bp Váci"]["receipts"] == 3


class TestPriceHistory:
    def test_returns_all_purchases_of_item(self, tmp_db):
        rows = db.price_history("banan", tmp_db)
        assert len(rows) == 4  # BANAN KG in r-001,r-002,r-003,r-004

    def test_ordered_by_date_asc(self, tmp_db):
        rows = db.price_history("banan", tmp_db)
        dates = [r["date"] for r in rows]
        assert dates == sorted(dates)

    def test_price_increases_over_time(self, tmp_db):
        rows = db.price_history("banan", tmp_db)
        prices = [r["unit_price"] for r in rows]
        assert prices == [500.0, 550.0, 520.0, 600.0]

    def test_no_match_returns_empty(self, tmp_db):
        assert db.price_history("zzznomatch", tmp_db) == []

    def test_partial_match(self, tmp_db):
        rows = db.price_history("kif", tmp_db)
        assert len(rows) == 4  # KIFLI in r-001,r-002,r-004,r-005


class TestBasketPairs:
    def test_kifli_tej_appear_together(self, tmp_db):
        pairs = db.basket_pairs(min_support=2, path=tmp_db)
        pair_names = {(r["item_a"], r["item_b"]) for r in pairs}
        # KIFLI and TEJ both in r-001, r-004, r-005 — should appear
        assert any("KIFLI" in p[0] or "KIFLI" in p[1] for p in pair_names)

    def test_sorted_by_frequency(self, tmp_db):
        pairs = db.basket_pairs(min_support=1, path=tmp_db)
        counts = [r["times"] for r in pairs]
        assert counts == sorted(counts, reverse=True)

    def test_min_support_filters_rare_pairs(self, tmp_db):
        # ALMA only appears in r-003, so any pair with ALMA appears only once
        pairs_loose = db.basket_pairs(min_support=1, path=tmp_db)
        pairs_strict = db.basket_pairs(min_support=2, path=tmp_db)
        alma_in_loose = any("ALMA" in r["item_a"] or "ALMA" in r["item_b"] for r in pairs_loose)
        alma_in_strict = any("ALMA" in r["item_a"] or "ALMA" in r["item_b"] for r in pairs_strict)
        assert alma_in_loose
        assert not alma_in_strict

    def test_no_self_pairs(self, tmp_db):
        pairs = db.basket_pairs(min_support=1, path=tmp_db)
        assert all(r["item_a"] != r["item_b"] for r in pairs)

    def test_empty_db(self, tmp_path):
        path = str(tmp_path / "empty.db")
        db.init(path)
        assert db.basket_pairs(path=path) == []


class TestYoYSpend:
    def test_returns_correct_years(self, tmp_db):
        rows = db.yoy_spend(tmp_db)
        years = [r["year"] for r in rows]
        assert years == ["2023", "2024"]

    def test_year_totals(self, tmp_db):
        rows = {r["year"]: r for r in db.yoy_spend(tmp_db)}
        assert rows["2023"]["spend"] == pytest.approx(6500.0)
        assert rows["2024"]["spend"] == pytest.approx(6500.0)

    def test_receipt_counts(self, tmp_db):
        rows = {r["year"]: r for r in db.yoy_spend(tmp_db)}
        assert rows["2023"]["receipts"] == 3
        assert rows["2024"]["receipts"] == 2

    def test_avg_basket(self, tmp_db):
        rows = {r["year"]: r for r in db.yoy_spend(tmp_db)}
        assert rows["2023"]["avg_basket"] == pytest.approx(6500.0 / 3)
