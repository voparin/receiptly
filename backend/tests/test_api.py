"""
JSON API (/api/v1) tests — the contract the Android app depends on.

Covers auth (fail-closed when no token is configured), every endpoint's shape,
strict parameter validation, 404s, and sync trigger/status.
"""
import pytest
from fastapi.testclient import TestClient

from lidl import db as lidl_db
from web.server import app

TOKEN = "test-token-123"
AUTH = {"Authorization": f"Bearer {TOKEN}"}

RECEIPTS = [
    ({"id": "api-r-001", "date": "2023-03-15T10:30:00", "store_name": "Store North",
      "store_address": "Main st 1", "total": 1500.0, "currency": "HUF"},
     [{"name": "BANAN KG", "quantity": 1.0, "unit_price": 600.0, "amount": 600.0,
       "tax_group": "C", "discount": 0},
      {"name": "KIFLI", "quantity": 4.0, "unit_price": 100.0, "amount": 400.0,
       "tax_group": "C", "discount": 0},
      {"name": "TEJ", "quantity": 1.0, "unit_price": 500.0, "amount": 500.0,
       "tax_group": "B", "discount": 0}]),
    ({"id": "api-r-002", "date": "2024-06-20T14:00:00", "store_name": "Store South",
      "store_address": "Side st 5", "total": 2000.0, "currency": "HUF"},
     [{"name": "BANAN KG", "quantity": 1.0, "unit_price": 700.0, "amount": 700.0,
       "tax_group": "C", "discount": 0},
      {"name": "KIFLI", "quantity": 4.0, "unit_price": 110.0, "amount": 440.0,
       "tax_group": "C", "discount": 0}]),
]


@pytest.fixture(autouse=True)
def seeded_db(tmp_path, monkeypatch):
    path = str(tmp_path / "api_test.db")
    monkeypatch.setenv("LIDL_DB_PATH", path)
    lidl_db.init(path)
    for receipt, items in RECEIPTS:
        lidl_db.upsert_receipt(receipt, items, path)
    return path


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("RECEIPTLY_API_TOKEN", TOKEN)
    with TestClient(app) as c:
        yield c


# ── auth ──────────────────────────────────────────────────────────────────────

class TestAuth:
    def test_health_needs_no_token(self, client):
        r = client.get("/api/v1/health")
        assert r.status_code == 200
        assert r.json() == {"status": "ok"}

    def test_missing_token_is_401(self, client):
        r = client.get("/api/v1/summary")
        assert r.status_code == 401
        assert r.headers["www-authenticate"] == "Bearer"

    def test_wrong_token_is_401(self, client):
        r = client.get("/api/v1/summary", headers={"Authorization": "Bearer nope"})
        assert r.status_code == 401

    def test_unconfigured_token_fails_closed(self, monkeypatch):
        monkeypatch.delenv("RECEIPTLY_API_TOKEN", raising=False)
        with TestClient(app) as c:
            r = c.get("/api/v1/summary", headers={"Authorization": "Bearer anything"})
        assert r.status_code == 503

    def test_empty_configured_token_fails_closed(self, monkeypatch):
        monkeypatch.setenv("RECEIPTLY_API_TOKEN", "")
        with TestClient(app) as c:
            r = c.get("/api/v1/summary", headers={"Authorization": "Bearer "})
        assert r.status_code in (401, 503)
        assert r.status_code != 200

    def test_html_ui_unaffected(self, client):
        assert client.get("/").status_code == 200


# ── read endpoints ────────────────────────────────────────────────────────────

class TestSummary:
    def test_shape(self, client):
        r = client.get("/api/v1/summary", headers=AUTH)
        assert r.status_code == 200
        body = r.json()
        assert body["total_receipts"] == 2
        assert body["total_spend"] == 3500.0
        assert body["earliest"].startswith("2023-03-15")
        assert body["latest"].startswith("2024-06-20")
        top = {i["name"]: i for i in body["top_items"]}
        assert top["BANAN KG"]["times"] == 2


class TestReceipts:
    def test_page_newest_first(self, client):
        r = client.get("/api/v1/receipts", headers=AUTH)
        assert r.status_code == 200
        body = r.json()
        assert body["total"] == 2
        assert body["page"] == 1
        assert body["total_pages"] == 1
        assert [x["id"] for x in body["items"]] == ["api-r-002", "api-r-001"]

    def test_page_size(self, client):
        body = client.get("/api/v1/receipts?size=1&page=2", headers=AUTH).json()
        assert [x["id"] for x in body["items"]] == ["api-r-001"]
        assert body["total_pages"] == 2

    @pytest.mark.parametrize("q", ["page=0", "size=0", "size=201"])
    def test_invalid_paging_is_422(self, client, q):
        assert client.get(f"/api/v1/receipts?{q}", headers=AUTH).status_code == 422

    def test_detail(self, client):
        r = client.get("/api/v1/receipts/api-r-001", headers=AUTH)
        assert r.status_code == 200
        body = r.json()
        assert body["id"] == "api-r-001"
        assert body["store_name"] == "Store North"
        assert [i["name"] for i in body["items"]] == ["BANAN KG", "KIFLI", "TEJ"]
        assert body["items"][1]["quantity"] == 4.0

    def test_detail_404(self, client):
        r = client.get("/api/v1/receipts/missing", headers=AUTH)
        assert r.status_code == 404
        assert "detail" in r.json()


class TestSearch:
    def test_hits(self, client):
        hits = client.get("/api/v1/search?q=kifli", headers=AUTH).json()
        assert len(hits) == 2
        assert {h["receipt_id"] for h in hits} == {"api-r-001", "api-r-002"}

    def test_limit(self, client):
        assert len(client.get("/api/v1/search?q=kifli&limit=1", headers=AUTH).json()) == 1

    def test_query_required(self, client):
        assert client.get("/api/v1/search", headers=AUTH).status_code == 422


class TestItems:
    def test_default_sort_times_desc(self, client):
        rows = client.get("/api/v1/items", headers=AUTH).json()
        assert rows[0]["times"] == 2
        assert {"name", "times", "total_spent", "avg_price", "min_price", "max_price"} <= rows[0].keys()

    def test_sort_name_asc(self, client):
        rows = client.get("/api/v1/items?sort=name&dir=asc", headers=AUTH).json()
        assert [r["name"] for r in rows] == ["BANAN KG", "KIFLI", "TEJ"]

    @pytest.mark.parametrize("q", ["sort=bogus", "dir=sideways"])
    def test_invalid_sort_is_422(self, client, q):
        assert client.get(f"/api/v1/items?{q}", headers=AUTH).status_code == 422


class TestStats:
    def test_spending(self, client):
        body = client.get("/api/v1/stats/spending", headers=AUTH).json()
        assert [m["month"] for m in body["monthly"]] == ["2023-03", "2024-06"]
        days = {w["day"] for w in body["weekday"]}
        assert days == {"Wed", "Thu"}
        assert body["stores"][0]["store_name"] == "Store South"

    def test_price_history(self, client):
        rows = client.get("/api/v1/stats/price?item=banan", headers=AUTH).json()
        assert [r["unit_price"] for r in rows] == [600.0, 700.0]

    def test_price_item_required(self, client):
        assert client.get("/api/v1/stats/price", headers=AUTH).status_code == 422

    def test_pairs(self, client):
        rows = client.get("/api/v1/stats/pairs?min_support=2", headers=AUTH).json()
        assert rows == [{"item_a": "BANAN KG", "item_b": "KIFLI", "times": 2}]

    def test_yoy_includes_change(self, client):
        rows = client.get("/api/v1/stats/yoy", headers=AUTH).json()
        assert [r["year"] for r in rows] == ["2023", "2024"]
        assert rows[0]["diff"] is None and rows[0]["pct"] is None
        assert rows[1]["diff"] == 500.0
        assert rows[1]["pct"] == pytest.approx(33.333, rel=1e-3)


# ── sync ──────────────────────────────────────────────────────────────────────

class TestSync:
    def test_status(self, client):
        body = client.get("/api/v1/sync", headers=AUTH).json()
        assert set(body) == {"running", "message"}

    def test_trigger_starts_sync(self, client, monkeypatch):
        calls = []
        monkeypatch.setattr("web.server._run_sync", lambda: calls.append(1))
        r = client.post("/api/v1/sync", headers=AUTH)
        assert r.status_code == 202
        assert set(r.json()) == {"running", "message"}
        import time
        for _ in range(50):
            if calls:
                break
            time.sleep(0.01)
        assert calls == [1]

    def test_trigger_requires_token(self, client):
        assert client.post("/api/v1/sync").status_code == 401


# ── review fixes ──────────────────────────────────────────────────────────────

class TestPagingIsStable:
    def test_same_date_receipts_page_without_duplicates_or_gaps(self, client, seeded_db):
        for i in range(7):
            lidl_db.upsert_receipt(
                {"id": f"same-{i}", "date": "2024-09-01T10:00:00", "store_name": "S",
                 "store_address": "", "total": 100.0, "currency": "HUF"}, [], seeded_db)
        seen = []
        for page in range(1, 10):
            body = client.get(f"/api/v1/receipts?size=2&page={page}", headers=AUTH).json()
            seen += [r["id"] for r in body["items"]]
            if page >= body["total_pages"]:
                break
        assert len(seen) == len(set(seen)) == 9


class TestUnparseableDates:
    @pytest.fixture
    def bad_date(self, seeded_db):
        lidl_db.upsert_receipt(
            {"id": "no-date", "date": "", "store_name": "S", "store_address": "",
             "total": 999.0, "currency": "HUF"}, [], seeded_db)

    def test_spending_ignores_undated_receipts(self, client, bad_date):
        r = client.get("/api/v1/stats/spending", headers=AUTH)
        assert r.status_code == 200
        assert [m["month"] for m in r.json()["monthly"]] == ["2023-03", "2024-06"]
        assert all(w["weekday"] is not None for w in r.json()["weekday"])

    def test_yoy_ignores_undated_receipts(self, client, bad_date):
        r = client.get("/api/v1/stats/yoy", headers=AUTH)
        assert r.status_code == 200
        assert [y["year"] for y in r.json()] == ["2023", "2024"]

    def test_html_spending_page_survives_too(self, client, bad_date):
        assert client.get("/stats/spending").status_code == 200


class TestSyncTriggerIsAtomic:
    def test_response_reports_running(self, client, monkeypatch):
        import threading
        from web import server
        release = threading.Event()
        monkeypatch.setattr("web.server._run_sync", lambda: release.wait(2))
        monkeypatch.setitem(server._sync_status, "running", False)
        try:
            r = client.post("/api/v1/sync", headers=AUTH)
            assert r.status_code == 202
            assert r.json()["running"] is True
        finally:
            release.set()

    def test_concurrent_triggers_start_one_sync(self, client, monkeypatch):
        import threading
        from web import server
        calls, release = [], threading.Event()

        def fake_sync():
            calls.append(1)
            release.wait(2)

        monkeypatch.setattr("web.server._run_sync", fake_sync)
        monkeypatch.setitem(server._sync_status, "running", False)
        barrier = threading.Barrier(8)

        def hit():
            barrier.wait()
            server.start_sync()

        threads = [threading.Thread(target=hit) for _ in range(8)]
        try:
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            import time
            time.sleep(0.05)
            assert calls == [1]
        finally:
            release.set()
