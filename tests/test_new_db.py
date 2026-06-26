"""
Tests for newer db.py functions:
  list_items, list_receipts, receipt_item_summary,
  item_weekday_counts, item_price_stats, price_anomalies,
  and all *_range date-filtered variants.

Uses the same RECEIPTS/ITEMS fixture as test_analytics.py.
"""
import pytest
from lidl import db

# ── Shared fixture data ───────────────────────────────────────────────────────

RECEIPTS = [
    {"id": "r-001", "date": "2023-01-05T10:00:00", "store_name": "LIDL Bp Váci",
     "store_address": "Váci út 1", "total": 2000.0, "currency": "HUF"},  # Thursday (wd=4)
    {"id": "r-002", "date": "2023-01-12T11:00:00", "store_name": "LIDL Bp Váci",
     "store_address": "Váci út 1", "total": 3000.0, "currency": "HUF"},  # Thursday (wd=4)
    {"id": "r-003", "date": "2023-02-04T09:00:00", "store_name": "LIDL Bp Király",
     "store_address": "Király út 1", "total": 1500.0, "currency": "HUF"},  # Saturday (wd=6)
    {"id": "r-004", "date": "2024-01-10T08:00:00", "store_name": "LIDL Bp Váci",
     "store_address": "Váci út 1", "total": 4000.0, "currency": "HUF"},  # Wednesday (wd=3)
    {"id": "r-005", "date": "2024-02-15T14:00:00", "store_name": "LIDL Bp Király",
     "store_address": "Király út 1", "total": 2500.0, "currency": "HUF"},  # Thursday (wd=4)
]

ITEMS = {
    "r-001": [
        {"name": "BANAN KG", "quantity": 1.0, "unit_price": 500.0, "amount": 500.0,  "tax_group": "C", "discount": 0},
        {"name": "KIFLI",    "quantity": 4.0, "unit_price": 100.0, "amount": 400.0,  "tax_group": "C", "discount": 0},
        {"name": "TEJ",      "quantity": 1.0, "unit_price": 350.0, "amount": 350.0,  "tax_group": "B", "discount": 0},
    ],
    "r-002": [
        {"name": "BANAN KG", "quantity": 1.5, "unit_price": 550.0, "amount": 825.0,  "tax_group": "C", "discount": 0},
        {"name": "KIFLI",    "quantity": 4.0, "unit_price": 110.0, "amount": 440.0,  "tax_group": "C", "discount": 0},
        {"name": "VAJ",      "quantity": 1.0, "unit_price": 799.0, "amount": 799.0,  "tax_group": "B", "discount": 0},
    ],
    "r-003": [
        {"name": "BANAN KG", "quantity": 0.8, "unit_price": 520.0, "amount": 416.0,  "tax_group": "C", "discount": 0},
        {"name": "ALMA KG",  "quantity": 1.0, "unit_price": 450.0, "amount": 450.0,  "tax_group": "C", "discount": 0},
    ],
    "r-004": [
        {"name": "BANAN KG", "quantity": 1.2, "unit_price": 600.0, "amount": 720.0,  "tax_group": "C", "discount": 0},
        {"name": "KIFLI",    "quantity": 4.0, "unit_price": 120.0, "amount": 480.0,  "tax_group": "C", "discount": 0},
        {"name": "TEJ",      "quantity": 2.0, "unit_price": 380.0, "amount": 760.0,  "tax_group": "B", "discount": 0},
    ],
    "r-005": [
        {"name": "KIFLI",    "quantity": 4.0, "unit_price": 125.0, "amount": 500.0,  "tax_group": "C", "discount": 0},
        {"name": "TEJ",      "quantity": 1.0, "unit_price": 390.0, "amount": 390.0,  "tax_group": "B", "discount": 0},
        {"name": "VAJ",      "quantity": 1.0, "unit_price": 849.0, "amount": 849.0,  "tax_group": "B", "discount": 0},
    ],
}


@pytest.fixture
def tmp_db(tmp_path):
    path = str(tmp_path / "test.db")
    db.init(path)
    for r in RECEIPTS:
        db.upsert_receipt(r, ITEMS[r["id"]], path)
    return path


# ── list_items ────────────────────────────────────────────────────────────────

class TestListItems:
    def test_sort_by_times_desc(self, tmp_db):
        rows = db.list_items(sort="times", direction="desc", path=tmp_db)
        counts = [r["times"] for r in rows]
        assert counts == sorted(counts, reverse=True)

    def test_sort_by_times_asc(self, tmp_db):
        rows = db.list_items(sort="times", direction="asc", path=tmp_db)
        counts = [r["times"] for r in rows]
        assert counts == sorted(counts)

    def test_sort_by_spent_desc(self, tmp_db):
        rows = db.list_items(sort="spent", direction="desc", path=tmp_db)
        spent = [r["total_spent"] for r in rows]
        assert spent == sorted(spent, reverse=True)

    def test_sort_by_name_asc(self, tmp_db):
        rows = db.list_items(sort="name", direction="asc", path=tmp_db)
        names = [r["name"].upper() for r in rows]
        assert names == sorted(names)

    def test_sort_by_name_desc(self, tmp_db):
        rows = db.list_items(sort="name", direction="desc", path=tmp_db)
        names = [r["name"].upper() for r in rows]
        assert names == sorted(names, reverse=True)

    def test_sort_by_avg_price(self, tmp_db):
        rows = db.list_items(sort="avg", direction="desc", path=tmp_db)
        avgs = [r["avg_price"] for r in rows]
        assert avgs == sorted(avgs, reverse=True)

    def test_sort_by_min_price_asc(self, tmp_db):
        rows = db.list_items(sort="min", direction="asc", path=tmp_db)
        mins = [r["min_price"] for r in rows]
        assert mins == sorted(mins)

    def test_sort_by_max_price_desc(self, tmp_db):
        rows = db.list_items(sort="max", direction="desc", path=tmp_db)
        maxes = [r["max_price"] for r in rows]
        assert maxes == sorted(maxes, reverse=True)

    def test_kifli_times_count(self, tmp_db):
        rows = {r["name"]: r for r in db.list_items(path=tmp_db)}
        assert rows["KIFLI"]["times"] == 4

    def test_empty_db(self, tmp_path):
        path = str(tmp_path / "empty.db")
        db.init(path)
        assert db.list_items(path=path) == []


# ── list_receipts ─────────────────────────────────────────────────────────────

class TestListReceipts:
    def test_returns_newest_first(self, tmp_db):
        rows, _ = db.list_receipts(page=1, size=10, path=tmp_db)
        dates = [r["date"] for r in rows]
        assert dates == sorted(dates, reverse=True)

    def test_total_count_is_correct(self, tmp_db):
        _, total = db.list_receipts(page=1, size=2, path=tmp_db)
        assert total == len(RECEIPTS)

    def test_page_1_size_2(self, tmp_db):
        rows, total = db.list_receipts(page=1, size=2, path=tmp_db)
        assert len(rows) == 2
        assert total == 5

    def test_page_2_size_2(self, tmp_db):
        p1, _ = db.list_receipts(page=1, size=2, path=tmp_db)
        p2, _ = db.list_receipts(page=2, size=2, path=tmp_db)
        ids_p1 = {r["id"] for r in p1}
        ids_p2 = {r["id"] for r in p2}
        assert ids_p1.isdisjoint(ids_p2)

    def test_last_page_returns_remainder(self, tmp_db):
        rows, _ = db.list_receipts(page=3, size=2, path=tmp_db)
        assert len(rows) == 1  # 5 receipts, 2 per page → page 3 has 1

    def test_beyond_last_page_returns_empty(self, tmp_db):
        rows, total = db.list_receipts(page=99, size=2, path=tmp_db)
        assert rows == []
        assert total == 5


# ── receipt_item_summary ──────────────────────────────────────────────────────

class TestReceiptItemSummary:
    def test_newest_first(self, tmp_db):
        rows = db.receipt_item_summary(limit=10, path=tmp_db)
        dates = [r["date"] for r in rows]
        assert dates == sorted(dates, reverse=True)

    def test_limit_respected(self, tmp_db):
        rows = db.receipt_item_summary(limit=2, path=tmp_db)
        assert len(rows) == 2

    def test_top_items_max_three(self, tmp_db):
        rows = db.receipt_item_summary(limit=10, path=tmp_db)
        for r in rows:
            assert len(r["top_items"]) <= 3

    def test_top_items_ordered_by_amount_desc(self, tmp_db):
        # r-001 has BANAN(500), KIFLI(400), TEJ(350) — top item should be BANAN
        rows = {r["id"]: r for r in db.receipt_item_summary(limit=10, path=tmp_db)}
        assert rows["r-001"]["top_items"][0] == "BANAN KG"

    def test_total_matches_receipt(self, tmp_db):
        rows = {r["id"]: r for r in db.receipt_item_summary(limit=10, path=tmp_db)}
        for receipt in RECEIPTS:
            assert rows[receipt["id"]]["total"] == receipt["total"]


# ── item_weekday_counts ───────────────────────────────────────────────────────

class TestItemWeekdayCounts:
    def test_kifli_thursday_count(self, tmp_db):
        # KIFLI in r-001(Thu=4), r-002(Thu=4), r-004(Wed=3), r-005(Thu=4)
        rows = {r["name"]: r for r in db.item_weekday_counts(top_n=10, path=tmp_db)}
        kifli = rows["KIFLI"]["weekdays"]
        assert kifli.get("4", 0) == 3   # three Thursdays
        assert kifli.get("3", 0) == 1   # one Wednesday

    def test_top_n_limits_results(self, tmp_db):
        rows = db.item_weekday_counts(top_n=2, path=tmp_db)
        assert len(rows) == 2

    def test_returns_top_items_by_count(self, tmp_db):
        rows = db.item_weekday_counts(top_n=1, path=tmp_db)
        # KIFLI bought 4 times, BANAN KG 4 times — either is valid
        assert rows[0]["name"] in ("KIFLI", "BANAN KG")


# ── item_price_stats ──────────────────────────────────────────────────────────

class TestItemPriceStats:
    def test_banan_first_and_last_price(self, tmp_db):
        rows = {r["name"]: r for r in db.item_price_stats(top_n=10, path=tmp_db)}
        banan = rows["BANAN KG"]
        assert banan["first_price"] == pytest.approx(500.0)  # r-001 (2023-01-05)
        assert banan["last_price"]  == pytest.approx(600.0)  # r-004 (2024-01-10)

    def test_first_date_is_earliest(self, tmp_db):
        rows = {r["name"]: r for r in db.item_price_stats(top_n=10, path=tmp_db)}
        banan = rows["BANAN KG"]
        assert banan["first_date"] == "2023-01-05"
        assert banan["last_date"]  == "2024-01-10"

    def test_ordered_by_times_desc(self, tmp_db):
        rows = db.item_price_stats(top_n=10, path=tmp_db)
        times = [r["times"] for r in rows]
        assert times == sorted(times, reverse=True)

    def test_top_n_respected(self, tmp_db):
        rows = db.item_price_stats(top_n=2, path=tmp_db)
        assert len(rows) == 2


# ── price_anomalies ───────────────────────────────────────────────────────────

class TestPriceAnomalies:
    @pytest.fixture
    def anomaly_db(self, tmp_path):
        """DB where BANAN has a clear price spike on r-004."""
        path = str(tmp_path / "anomaly.db")
        db.init(path)
        # r-001..r-003: BANAN at 100, r-004: BANAN at 300 (3x avg)
        for i, price in enumerate([100.0, 100.0, 100.0, 300.0], 1):
            rid = f"a-00{i}"
            db.upsert_receipt(
                {"id": rid, "date": f"2023-0{i}-01T10:00:00",
                 "store_name": "LIDL", "store_address": "", "total": price, "currency": "HUF"},
                [{"name": "BANAN", "quantity": 1.0, "unit_price": price,
                  "amount": price, "tax_group": "C", "discount": 0}],
                path,
            )
        return path

    def test_spike_detected(self, anomaly_db):
        anomalies = db.price_anomalies(threshold=1.5, path=anomaly_db)
        names = [a["name"] for a in anomalies]
        assert "BANAN" in names

    def test_spike_pct_above_is_correct(self, anomaly_db):
        anomalies = {a["receipt_id"]: a for a in db.price_anomalies(threshold=1.5, path=anomaly_db)}
        # avg = (100+100+100+300)/4 = 150, spike = 300, pct = (300/150 - 1)*100 = 100%
        assert anomalies["a-004"]["pct_above"] == 100

    def test_normal_prices_excluded(self, anomaly_db):
        # threshold=4.0: 300 < 4*150=600, no anomaly
        anomalies = db.price_anomalies(threshold=4.0, path=anomaly_db)
        assert anomalies == []

    def test_items_with_fewer_than_3_purchases_excluded(self, tmp_path):
        path = str(tmp_path / "rare.db")
        db.init(path)
        # Only 2 purchases — below the minimum
        for i in range(2):
            rid = f"rare-{i}"
            db.upsert_receipt(
                {"id": rid, "date": f"2023-0{i+1}-01T10:00:00",
                 "store_name": "LIDL", "store_address": "", "total": 999.0, "currency": "HUF"},
                [{"name": "RARE ITEM", "quantity": 1.0, "unit_price": 999.0,
                  "amount": 999.0, "tax_group": "C", "discount": 0}],
                path,
            )
        anomalies = db.price_anomalies(threshold=1.0, path=path)
        assert all(a["name"] != "RARE ITEM" for a in anomalies)

    def test_sorted_by_pct_above_desc(self, tmp_db):
        anomalies = db.price_anomalies(threshold=1.0, path=tmp_db)
        pcts = [a["pct_above"] for a in anomalies]
        assert pcts == sorted(pcts, reverse=True)


# ── *_range date-filtered variants ───────────────────────────────────────────

class TestRangeFilters:
    def test_monthly_since_filters_old_receipts(self, tmp_db):
        rows = db.monthly_spend_range(since="2024-01-01", path=tmp_db)
        months = [r["month"] for r in rows]
        assert all(m >= "2024-01" for m in months)
        assert "2023-01" not in months

    def test_monthly_until_filters_future(self, tmp_db):
        rows = db.monthly_spend_range(until="2023-12-31", path=tmp_db)
        months = [r["month"] for r in rows]
        assert all(m <= "2023-12" for m in months)
        assert "2024-01" not in months

    def test_monthly_no_filter_matches_full(self, tmp_db):
        filtered = db.monthly_spend_range(path=tmp_db)
        unfiltered = db.monthly_spend(path=tmp_db)
        assert len(filtered) == len(unfiltered)

    def test_weekday_since_filters(self, tmp_db):
        rows = db.weekday_spend_range(since="2024-01-01", path=tmp_db)
        total_receipts = sum(r["receipts"] for r in rows)
        assert total_receipts == 2  # only r-004, r-005

    def test_top_items_since_only_2024(self, tmp_db):
        rows = db.top_items_range(since="2024-01-01", path=tmp_db)
        # Only r-004 and r-005 — ALMA KG only appears in r-003 (2023)
        names = [r["name"] for r in rows]
        assert "ALMA KG" not in names

    def test_receipt_summary_since_limits_count(self, tmp_db):
        rows = db.receipt_summary_range(since="2024-01-01", path=tmp_db)
        assert len(rows) == 2
        assert all(r["date"] >= "2024-01-01" for r in rows)

    def test_receipt_summary_limit_respected(self, tmp_db):
        rows = db.receipt_summary_range(limit=2, path=tmp_db)
        assert len(rows) == 2

    def test_price_anomalies_range_since(self, tmp_path):
        path = str(tmp_path / "range.db")
        db.init(path)
        # BANAN: 3 cheap purchases in 2023, 1 expensive in 2024
        for i, (year, price) in enumerate([("2023", 100.0), ("2023", 100.0),
                                            ("2023", 100.0), ("2024", 500.0)], 1):
            rid = f"rng-{i}"
            db.upsert_receipt(
                {"id": rid, "date": f"{year}-0{i}-01T10:00:00",
                 "store_name": "LIDL", "store_address": "", "total": price, "currency": "HUF"},
                [{"name": "BANAN", "quantity": 1.0, "unit_price": price,
                  "amount": price, "tax_group": "C", "discount": 0}],
                path,
            )
        # Without date filter: avg=200, spike=500 (2.5x) → detected
        all_anomalies = db.price_anomalies_range(threshold=2.0, path=path)
        assert any(a["receipt_id"] == "rng-4" for a in all_anomalies)
        # With since=2024: only r-004 in range → still uses full history for avg
        range_anomalies = db.price_anomalies_range(since="2024-01-01", threshold=2.0, path=path)
        assert any(a["receipt_id"] == "rng-4" for a in range_anomalies)

    def test_stats_for_range_since_2024(self, tmp_db):
        s = db.stats_for_range(since="2024-01-01", path=tmp_db)
        assert s["total_receipts"] == 2
        assert s["total_spend"] == pytest.approx(6500.0)

    def test_stats_for_range_no_filter_matches_stats(self, tmp_db):
        ranged = db.stats_for_range(path=tmp_db)
        full = db.stats(path=tmp_db)
        assert ranged["total_receipts"] == full["total_receipts"]
        assert ranged["total_spend"] == pytest.approx(full["total_spend"])

    def test_receipt_ids_in_range_since(self, tmp_db):
        ids = db.receipt_ids_in_range(since="2024-01-01", path=tmp_db)
        assert set(ids) == {"r-004", "r-005"}

    def test_receipt_ids_in_range_until(self, tmp_db):
        ids = db.receipt_ids_in_range(until="2023-01-31", path=tmp_db)
        assert set(ids) == {"r-001", "r-002"}

    def test_receipt_ids_in_range_no_filter_returns_all(self, tmp_db):
        ids = db.receipt_ids_in_range(path=tmp_db)
        assert len(ids) == len(RECEIPTS)
