import json
import pytest
import httpx
import respx

from lidl import client


TICKET_LIST_RESPONSE = {
    "tickets": [
        {"id": "t-001", "date": "2024-05-10T09:00:00", "totalAmount": 1500.0},
        {"id": "t-002", "date": "2024-04-01T11:00:00", "totalAmount": 800.0},
    ],
    "totalCount": 2,
    "size": 100,
}

TICKET_DETAIL_001 = {
    "id": "t-001",
    "date": "2024-05-10T09:00:00",
    "store": {"name": "LIDL Budapest", "address": "Kossuth u. 1"},
    "totalAmount": 1500.0,
    "currency": "HUF",
    "itemsLine": [
        {
            "name": "Banana",
            "quantity": 1.2,
            "currentUnitPrice": 599.0,
            "originalAmount": 718.8,
            "taxGroupName": "27%",
            "discounts": [],
        },
        {
            "name": "Milk",
            "quantity": 2.0,
            "currentUnitPrice": 390.0,
            "originalAmount": 780.0,
            "taxGroupName": "5%",
            "discounts": [{"amount": 50.0}],
        },
    ],
}


@pytest.fixture(autouse=True)
def mock_token(monkeypatch):
    monkeypatch.setattr("lidl.client.get_access_token", lambda: "test-token")
    monkeypatch.setenv("LIDL_COUNTRY", "HU")


class TestParseReceipt:
    def test_extracts_fields(self):
        receipt, items = client._parse_receipt(TICKET_DETAIL_001)
        assert receipt["id"] == "t-001"
        assert receipt["store_name"] == "LIDL Budapest"
        assert receipt["total"] == 1500.0
        assert receipt["currency"] == "HUF"

    def test_extracts_line_items(self):
        _, items = client._parse_receipt(TICKET_DETAIL_001)
        assert len(items) == 2
        banana = items[0]
        assert banana["name"] == "Banana"
        assert banana["quantity"] == pytest.approx(1.2)
        assert banana["unit_price"] == pytest.approx(599.0)
        assert banana["discount"] == 0

    def test_extracts_discount(self):
        _, items = client._parse_receipt(TICKET_DETAIL_001)
        milk = items[1]
        assert milk["discount"] == pytest.approx(50.0)

    def test_handles_missing_store(self):
        raw = {**TICKET_DETAIL_001, "store": {}}
        receipt, _ = client._parse_receipt(raw)
        assert receipt["store_name"] == ""

    def test_handles_empty_items(self):
        raw = {**TICKET_DETAIL_001, "itemsLine": []}
        _, items = client._parse_receipt(raw)
        assert items == []


class TestListTickets:
    @respx.mock
    def test_returns_stubs_with_since(self):
        respx.get("https://tickets.lidlplus.com/api/v2/HU/tickets").mock(
            return_value=httpx.Response(200, json=TICKET_LIST_RESPONSE)
        )
        from datetime import datetime, timezone
        since = datetime(2020, 1, 1, tzinfo=timezone.utc)
        stubs = client.list_tickets(since)
        assert len(stubs) == 2
        assert stubs[0]["id"] == "t-001"

    @respx.mock
    def test_returns_all_stubs_without_since(self):
        respx.get("https://tickets.lidlplus.com/api/v2/HU/tickets").mock(
            return_value=httpx.Response(200, json=TICKET_LIST_RESPONSE)
        )
        stubs = client.list_tickets()  # since=None — fetch everything
        assert len(stubs) == 2

    @respx.mock
    def test_stops_at_since_cutoff(self):
        # t-002 date is 2024-04-01, cutoff is 2024-05-01 — should only return t-001
        respx.get("https://tickets.lidlplus.com/api/v2/HU/tickets").mock(
            return_value=httpx.Response(200, json=TICKET_LIST_RESPONSE)
        )
        from datetime import datetime, timezone
        since = datetime(2024, 5, 1, tzinfo=timezone.utc)
        stubs = client.list_tickets(since)
        assert len(stubs) == 1
        assert stubs[0]["id"] == "t-001"

    @respx.mock
    def test_raises_on_http_error(self):
        respx.get("https://tickets.lidlplus.com/api/v2/HU/tickets").mock(
            return_value=httpx.Response(401)
        )
        from datetime import datetime, timezone, timedelta
        since = datetime.now(timezone.utc) - timedelta(days=730)
        with pytest.raises(httpx.HTTPStatusError):
            client.list_tickets(since)


class TestGetTicket:
    @respx.mock
    def test_fetches_and_parses(self):
        respx.get("https://tickets.lidlplus.com/api/v3/HU/tickets/t-001").mock(
            return_value=httpx.Response(200, json=TICKET_DETAIL_001)
        )
        receipt, items = client.get_ticket("t-001")
        assert receipt["id"] == "t-001"
        assert len(items) == 2

    @respx.mock
    def test_raises_on_not_found(self):
        respx.get("https://tickets.lidlplus.com/api/v3/HU/tickets/bad-id").mock(
            return_value=httpx.Response(404)
        )
        with pytest.raises(httpx.HTTPStatusError):
            client.get_ticket("bad-id")


# ── Incremental sync ──────────────────────────────────────────────────────────

class TestSyncAll:
    """Tests for sync_all() — skips already-cached receipts by default."""

    @pytest.fixture
    def tmp_db(self, tmp_path, monkeypatch):
        from lidl import db as lidl_db
        path = str(tmp_path / "sync_test.db")
        lidl_db.init(path)
        monkeypatch.setenv("LIDL_DB_PATH", path)
        return path

    @respx.mock
    def test_skips_already_cached_receipts(self, tmp_db):
        from lidl import db as lidl_db, client as c
        lidl_db.upsert_receipt(
            {"id": "t-001", "date": "2024-05-10T09:00:00", "store_name": "LIDL",
             "store_address": "", "total": 1500.0, "currency": "HUF"},
            [{"name": "Banana", "quantity": 1.0, "unit_price": 599.0,
              "amount": 599.0, "tax_group": "C", "discount": 0}],
            tmp_db,
        )
        respx.get("https://tickets.lidlplus.com/api/v2/HU/tickets").mock(
            return_value=httpx.Response(200, json=TICKET_LIST_RESPONSE)
        )
        # t-001 must NOT be fetched — if called it returns 500
        respx.get("https://tickets.lidlplus.com/api/v3/HU/tickets/t-001").mock(
            return_value=httpx.Response(500)
        )
        respx.get("https://tickets.lidlplus.com/api/v3/HU/tickets/t-002").mock(
            return_value=httpx.Response(200, json={
                "id": "t-002", "date": "2024-04-01T11:00:00",
                "store": {"name": "LIDL", "address": ""},
                "totalAmount": 800.0, "currency": "HUF", "itemsLine": [],
            })
        )
        new_count, total, skipped = c.sync_all(path=tmp_db)
        assert skipped == 1
        assert new_count == 1
        assert total == 2

    @respx.mock
    def test_force_refetches_cached_receipts(self, tmp_db):
        from lidl import db as lidl_db, client as c
        lidl_db.upsert_receipt(
            {"id": "t-001", "date": "2024-05-10T09:00:00", "store_name": "LIDL",
             "store_address": "", "total": 1500.0, "currency": "HUF"},
            [], tmp_db,
        )
        respx.get("https://tickets.lidlplus.com/api/v2/HU/tickets").mock(
            return_value=httpx.Response(200, json=TICKET_LIST_RESPONSE)
        )
        respx.get("https://tickets.lidlplus.com/api/v3/HU/tickets/t-001").mock(
            return_value=httpx.Response(200, json=TICKET_DETAIL_001)
        )
        respx.get("https://tickets.lidlplus.com/api/v3/HU/tickets/t-002").mock(
            return_value=httpx.Response(200, json={
                "id": "t-002", "date": "2024-04-01T11:00:00",
                "store": {"name": "LIDL", "address": ""},
                "totalAmount": 800.0, "currency": "HUF", "itemsLine": [],
            })
        )
        new_count, total, skipped = c.sync_all(force=True, path=tmp_db)
        assert skipped == 0
        assert new_count == 2

    @respx.mock
    def test_all_cached_no_detail_calls(self, tmp_db):
        from lidl import db as lidl_db, client as c
        for stub in TICKET_LIST_RESPONSE["tickets"]:
            lidl_db.upsert_receipt(
                {"id": stub["id"], "date": stub["date"], "store_name": "LIDL",
                 "store_address": "", "total": stub["totalAmount"], "currency": "HUF"},
                [], tmp_db,
            )
        respx.get("https://tickets.lidlplus.com/api/v2/HU/tickets").mock(
            return_value=httpx.Response(200, json=TICKET_LIST_RESPONSE)
        )
        new_count, total, skipped = c.sync_all(path=tmp_db)
        assert new_count == 0
        assert skipped == 2

    @respx.mock
    def test_sync_all_returns_three_tuple(self, tmp_db):
        from lidl import client as c
        respx.get("https://tickets.lidlplus.com/api/v2/HU/tickets").mock(
            return_value=httpx.Response(200, json={"tickets": [], "totalCount": 0, "size": 100})
        )
        result = c.sync_all(path=tmp_db)
        assert len(result) == 3
        new_count, total, skipped = result
        assert new_count == 0 and total == 0 and skipped == 0

    @respx.mock
    def test_failed_detail_fetch_is_reported_not_swallowed(self, tmp_db, caplog):
        from lidl import client as c
        respx.get("https://tickets.lidlplus.com/api/v2/HU/tickets").mock(
            return_value=httpx.Response(200, json=TICKET_LIST_RESPONSE)
        )
        respx.get("https://tickets.lidlplus.com/api/v3/HU/tickets/t-001").mock(
            return_value=httpx.Response(500)
        )
        respx.get("https://tickets.lidlplus.com/api/v3/HU/tickets/t-002").mock(
            return_value=httpx.Response(200, json={
                "id": "t-002", "date": "2024-04-01T11:00:00",
                "store": {"name": "LIDL", "address": ""},
                "totalAmount": 800.0, "currency": "HUF", "itemsLine": [],
            })
        )
        errors: list[tuple[str, str]] = []
        with caplog.at_level("WARNING", logger="lidl.client"):
            new_count, total, skipped = c.sync_all(path=tmp_db, errors=errors)
        assert new_count == 1 and total == 2
        assert [tid for tid, _ in errors] == ["t-001"]
        assert "t-001" in caplog.text
