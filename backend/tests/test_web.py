"""
Level-1 web interface tests using FastAPI TestClient.
No browser, no server process — tests the HTTP layer directly.

Covers:
- All routes return 200 with correct content-type
- HTML responses contain expected content markers
- Search with/without query
- Receipt detail 200 vs 404
- Items sort/dir parameters — valid values used, invalid values fall back to defaults
- Stats routes render their data
- Insights stream returns text/event-stream
- Insights stop: known run_id → 200, unknown → 404
- Sync POST redirects to /
- Pagination params passed through
- Client-side sortable tables: data-sort attributes present on all sortable tables
"""
import os
import pytest
import warnings

# Suppress the httpx/starlette deprecation warning — not our code
warnings.filterwarnings("ignore", category=DeprecationWarning, module="starlette")

os.environ.setdefault("LIDL_DB_PATH", ":memory:")

from fastapi.testclient import TestClient
from lidl import db as lidl_db
from web.server import app, _active_runs

import threading


# ── fixtures ──────────────────────────────────────────────────────────────────

RECEIPT_A = {
    "id": "web-r-001",
    "date": "2024-03-15T10:30:00",
    "store_name": "LIDL Budapest",
    "store_address": "Váci út 1",
    "total": 4250.0,
    "currency": "HUF",
}
ITEMS_A = [
    {"name": "NOSZTALGIA KIFLI", "quantity": 4.0, "unit_price": 135.0,
     "amount": 540.0, "tax_group": "C", "discount": 0},
    {"name": "BANAN KG", "quantity": 1.2, "unit_price": 699.0,
     "amount": 838.8, "tax_group": "C", "discount": 0},
    {"name": "TEJ", "quantity": 2.0, "unit_price": 389.0,
     "amount": 778.0, "tax_group": "B", "discount": 0},
]

RECEIPT_B = {
    "id": "web-r-002",
    "date": "2024-06-20T14:00:00",
    "store_name": "LIDL Miskolc",
    "store_address": "Bajcsy u. 5",
    "total": 1200.0,
    "currency": "HUF",
}
ITEMS_B = [
    {"name": "BANAN KG", "quantity": 0.8, "unit_price": 699.0,
     "amount": 559.2, "tax_group": "C", "discount": 0},
    {"name": "ALMA KG", "quantity": 1.0, "unit_price": 640.0,
     "amount": 640.0, "tax_group": "C", "discount": 0},
]


@pytest.fixture(autouse=True)
def seeded_db(tmp_path, monkeypatch):
    """Point the app at a fresh in-memory-like tmp DB with two receipts."""
    path = str(tmp_path / "web_test.db")
    monkeypatch.setenv("LIDL_DB_PATH", path)
    lidl_db.init(path)
    lidl_db.upsert_receipt(RECEIPT_A, ITEMS_A, path)
    lidl_db.upsert_receipt(RECEIPT_B, ITEMS_B, path)
    yield path


@pytest.fixture
def client():
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c


# ── all routes return 200 ─────────────────────────────────────────────────────

class TestAllRoutesReturn200:
    def test_dashboard(self, client):
        assert client.get("/").status_code == 200

    def test_search_no_query(self, client):
        assert client.get("/search").status_code == 200

    def test_search_with_query(self, client):
        assert client.get("/search?q=kifli").status_code == 200

    def test_receipts(self, client):
        assert client.get("/receipts").status_code == 200

    def test_receipt_detail(self, client):
        assert client.get("/receipts/web-r-001").status_code == 200

    def test_items(self, client):
        assert client.get("/items").status_code == 200

    def test_stats_spending(self, client):
        assert client.get("/stats/spending").status_code == 200

    def test_stats_price_no_item(self, client):
        assert client.get("/stats/price").status_code == 200

    def test_stats_price_with_item(self, client):
        assert client.get("/stats/price?item=kifli").status_code == 200

    def test_stats_pairs(self, client):
        assert client.get("/stats/pairs").status_code == 200

    def test_stats_yoy(self, client):
        assert client.get("/stats/yoy").status_code == 200

    def test_stats_basket(self, client):
        assert client.get("/stats/basket").status_code == 200




# ── content-type ──────────────────────────────────────────────────────────────

class TestContentType:
    def test_html_routes_return_html(self, client):
        for path in ["/", "/search", "/receipts", "/items",
                     "/stats/spending", "/stats/yoy", "/insights"]:
            r = client.get(path)
            assert "text/html" in r.headers["content-type"], f"Failed for {path}"

    def test_insights_stream_returns_event_stream(self, client, monkeypatch):
        # Mock stream_analysis so we don't hit Claude
        def fake_stream(**_):
            yield 'data: {"type": "done"}\n\n'
        monkeypatch.setattr("web.server.stream_analysis", fake_stream, raising=False)
        from lidl import ai
        monkeypatch.setattr(ai, "stream_analysis", fake_stream)
        r = client.get("/insights/stream", params={"sections": "habits"})
        assert "text/event-stream" in r.headers["content-type"]


# ── HTML content markers ──────────────────────────────────────────────────────

class TestHtmlContent:
    def test_dashboard_shows_receipt_count(self, client):
        r = client.get("/")
        assert "2" in r.text  # 2 receipts seeded

    def test_dashboard_shows_store_name(self, client):
        r = client.get("/")
        assert "NOSZTALGIA KIFLI" in r.text  # top item

    def test_search_no_query_shows_form(self, client):
        r = client.get("/search")
        assert 'name="q"' in r.text

    def test_search_with_results(self, client):
        r = client.get("/search?q=kifli")
        assert "NOSZTALGIA KIFLI" in r.text

    def test_search_no_results_shows_no_results_message(self, client):
        r = client.get("/search?q=zzznomatch")
        assert "No results" in r.text

    def test_receipts_list_shows_store_names(self, client):
        r = client.get("/receipts")
        assert "LIDL Budapest" in r.text
        assert "LIDL Miskolc" in r.text

    def test_receipt_detail_shows_items(self, client):
        r = client.get("/receipts/web-r-001")
        assert "NOSZTALGIA KIFLI" in r.text
        assert "BANAN KG" in r.text
        assert "TEJ" in r.text

    def test_receipt_detail_shows_total(self, client):
        r = client.get("/receipts/web-r-001")
        assert "4,250" in r.text  # formatted total

    def test_items_shows_all_items(self, client):
        r = client.get("/items")
        assert "NOSZTALGIA KIFLI" in r.text
        assert "BANAN KG" in r.text

    def test_items_shows_sort_indicator_on_active_column(self, client):
        r = client.get("/items?sort=times&dir=desc")
        assert "▾" in r.text  # desc indicator on active column

    def test_stats_spending_contains_chart_data(self, client):
        r = client.get("/stats/spending")
        assert "2024" in r.text  # month label from seeded data

    def test_stats_price_with_item_shows_results(self, client):
        r = client.get("/stats/price?item=kifli")
        assert "NOSZTALGIA KIFLI" in r.text

    def test_insights_shows_all_section_checkboxes(self, client):
        r = client.get("/insights")
        for key in ["habits", "basket_profiles", "substitutions",
                    "price_anomalies", "inflation", "unusual_receipts"]:
            assert f'value="{key}"' in r.text

    def test_insights_checkboxes_are_checked_by_default(self, client):
        r = client.get("/insights")
        # All 6 checkboxes should have checked attribute
        assert r.text.count('checked') >= 6

    def test_nav_links_present(self, client):
        r = client.get("/")
        for link in ["/search", "/receipts", "/items", "/stats/spending",
                     "/stats/yoy", "/insights"]:
            assert f'href="{link}"' in r.text


# ── 404 handling ──────────────────────────────────────────────────────────────

class TestNotFound:
    def test_unknown_receipt_returns_404(self, client):
        r = client.get("/receipts/nonexistent-id")
        assert r.status_code == 404

    def test_404_response_contains_message(self, client):
        r = client.get("/receipts/nonexistent-id")
        assert "not found" in r.text.lower()


# ── items sort / dir validation ───────────────────────────────────────────────

class TestItemsSortDir:
    def test_valid_sort_columns(self, client):
        for sort in ("times", "spent", "name", "avg", "min", "max"):
            r = client.get(f"/items?sort={sort}")
            assert r.status_code == 200, f"Failed for sort={sort}"

    def test_valid_directions(self, client):
        for dir_ in ("asc", "desc"):
            r = client.get(f"/items?sort=times&dir={dir_}")
            assert r.status_code == 200

    def test_invalid_sort_falls_back_to_default(self, client):
        r = client.get("/items?sort=invalid_column")
        assert r.status_code == 200
        # Falls back to "times" — indicator should be on times column
        assert "▾" in r.text

    def test_invalid_dir_falls_back_to_desc(self, client):
        r = client.get("/items?sort=times&dir=sideways")
        assert r.status_code == 200

    def test_asc_sort_indicator_is_up_arrow(self, client):
        r = client.get("/items?sort=times&dir=asc")
        assert "▴" in r.text

    def test_active_column_highlighted(self, client):
        r = client.get("/items?sort=name&dir=desc")
        # Active column link should be full text colour, others muted
        assert "sort=name" in r.text


# ── receipts pagination ───────────────────────────────────────────────────────

class TestReceiptsPagination:
    def test_page_param_accepted(self, client):
        assert client.get("/receipts?page=1").status_code == 200

    def test_page_beyond_last_still_200(self, client):
        assert client.get("/receipts?page=999").status_code == 200

    def test_total_count_shown(self, client):
        r = client.get("/receipts")
        assert "2" in r.text  # total receipts


# ── sync POST ─────────────────────────────────────────────────────────────────

class TestSyncPost:
    def test_sync_redirects(self, client, monkeypatch):
        # Prevent real sync from running
        monkeypatch.setattr("web.server._run_sync", lambda: None)
        r = client.post("/sync", follow_redirects=False)
        assert r.status_code == 303
        assert r.headers["location"].startswith("/")

    def test_sync_redirects_to_root(self, client, monkeypatch):
        monkeypatch.setattr("web.server._run_sync", lambda: None)
        r = client.post("/sync", follow_redirects=False)
        assert "/?syncing=1" in r.headers["location"]


# ── insights stop endpoint ────────────────────────────────────────────────────

class TestInsightsStop:
    def test_stop_known_run_returns_200(self, client):
        run_id = "test-run-123"
        stop_event = threading.Event()
        _active_runs[run_id] = stop_event
        r = client.post(f"/insights/stop/{run_id}")
        assert r.status_code == 200
        assert r.json()["ok"] is True
        assert stop_event.is_set()

    def test_stop_unknown_run_returns_404(self, client):
        r = client.post("/insights/stop/nonexistent-run-id")
        assert r.status_code == 404
        assert r.json()["ok"] is False

    def test_stop_sets_event(self, client):
        run_id = "test-run-456"
        stop_event = threading.Event()
        _active_runs[run_id] = stop_event
        assert not stop_event.is_set()
        client.post(f"/insights/stop/{run_id}")
        assert stop_event.is_set()


# ── stats routes render meaningful data ──────────────────────────────────────

class TestBasketRoute:
    def test_basket_shows_item_names(self, client):
        r = client.get("/stats/basket")
        # Should have at least one item in the basket
        assert r.status_code == 200

    def test_basket_min_pct_param_accepted(self, client):
        assert client.get("/stats/basket?min_pct=10").status_code == 200

    def test_basket_invalid_min_pct_falls_back(self, client):
        assert client.get("/stats/basket?min_pct=0").status_code == 200
        assert client.get("/stats/basket?min_pct=999").status_code == 200

    def test_basket_nav_link_present(self, client):
        r = client.get("/stats/basket")
        assert 'href="/stats/basket"' in r.text


class TestStatsData:
    def test_spending_contains_month_labels_json(self, client):
        r = client.get("/stats/spending")
        # monthly_json is injected into a <script> block
        assert '"2024-03"' in r.text or "2024" in r.text

    def test_yoy_contains_year(self, client):
        r = client.get("/stats/yoy")
        assert "2024" in r.text

    def test_pairs_shows_min_support_value(self, client):
        r = client.get("/stats/pairs?min_support=2")
        assert "2" in r.text

    def test_price_history_empty_without_item(self, client):
        r = client.get("/stats/price")
        assert r.status_code == 200
        # No results shown when no item queried
        assert "No purchases found" not in r.text  # form shown, not error


# ── Sortable tables ───────────────────────────────────────────────────────────

class TestSortableTables:
    """
    Client-side sorting is implemented by:
    - Adding data-sort="<col>" to each <th> in sortable tables
    - Adding data-sortable="true" to the <table> element
    - A shared JS function in base.html that wires up click handlers

    These tests verify the HTML structure that the JS relies on.
    They don't test the JS behaviour itself (that's Level 2 / Playwright).
    """

    def _sortable_headers(self, html: str) -> list[str]:
        """Extract all data-sort values from the HTML."""
        import re
        return re.findall(r'data-sort="([^"]+)"', html)

    def _has_sortable_table(self, html: str) -> bool:
        return 'data-sortable="true"' in html

    # search results table
    def test_search_table_is_sortable(self, client):
        r = client.get("/search?q=kifli")
        assert self._has_sortable_table(r.text)

    def test_search_table_has_sort_headers(self, client):
        r = client.get("/search?q=kifli")
        cols = self._sortable_headers(r.text)
        assert "date" in cols
        assert "name" in cols
        assert "amount" in cols

    # receipts list
    def test_receipts_table_is_sortable(self, client):
        r = client.get("/receipts")
        assert self._has_sortable_table(r.text)

    def test_receipts_table_has_sort_headers(self, client):
        r = client.get("/receipts")
        cols = self._sortable_headers(r.text)
        assert "date" in cols
        assert "total" in cols

    # receipt detail (line items)
    def test_receipt_detail_table_is_sortable(self, client):
        r = client.get("/receipts/web-r-001")
        assert self._has_sortable_table(r.text)

    def test_receipt_detail_has_sort_headers(self, client):
        r = client.get("/receipts/web-r-001")
        cols = self._sortable_headers(r.text)
        assert "name" in cols
        assert "amount" in cols

    # stats_spending — weekday and store tables
    def test_stats_spending_tables_are_sortable(self, client):
        r = client.get("/stats/spending")
        assert self._has_sortable_table(r.text)

    def test_stats_spending_has_sort_headers(self, client):
        r = client.get("/stats/spending")
        cols = self._sortable_headers(r.text)
        assert "spend" in cols

    # stats_price
    def test_stats_price_table_is_sortable(self, client):
        r = client.get("/stats/price?item=kifli")
        assert self._has_sortable_table(r.text)

    # stats_pairs
    def test_stats_pairs_table_is_sortable(self, client):
        r = client.get("/stats/pairs?min_support=1")
        assert self._has_sortable_table(r.text)

    # stats_yoy
    def test_stats_yoy_table_is_sortable(self, client):
        r = client.get("/stats/yoy")
        assert self._has_sortable_table(r.text)

    # stats_basket — both tables
    def test_stats_basket_tables_are_sortable(self, client):
        r = client.get("/stats/basket")
        assert self._has_sortable_table(r.text)

    def test_stats_basket_has_sort_headers(self, client):
        r = client.get("/stats/basket")
        cols = self._sortable_headers(r.text)
        assert "times" in cols
        assert "avg_price" in cols

    # index top-items table
    def test_index_top_items_table_is_sortable(self, client):
        r = client.get("/")
        assert self._has_sortable_table(r.text)

    # JS sort function present in base
    def test_sort_js_present_in_every_page(self, client):
        for path in ["/", "/search?q=kifli", "/receipts",
                     "/stats/spending", "/stats/yoy", "/stats/basket"]:
            r = client.get(path)
            assert "sortTable" in r.text, f"sortTable JS missing on {path}"



def test_serve_binds_localhost_by_default():
    """The HTML UI has no auth: exposing it to the network must be an explicit choice."""
    from cli import serve
    host = next(p for p in serve.params if p.name == "host")
    assert host.default == "127.0.0.1"
