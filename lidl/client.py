import os
import time
from datetime import datetime, timezone, timedelta

import httpx

from lidl.auth import get_access_token, _APP_HEADERS

_TICKETS_BASE = "https://tickets.lidlplus.com/api"
_PAGE_SIZE = 100


def _country() -> str:
    return os.getenv("LIDL_COUNTRY", "HU").upper()


def _headers() -> dict:
    return {
        "Authorization": f"Bearer {get_access_token()}",
        **_APP_HEADERS,
    }


def _parse_receipt(raw: dict) -> tuple[dict, list[dict]]:
    receipt = {
        "id": raw["id"],
        "date": raw.get("date", raw.get("receiptDate", "")),
        "store_name": raw.get("store", {}).get("name", ""),
        "store_address": raw.get("store", {}).get("address", ""),
        "total": float(raw.get("totalAmount", 0) or 0),
        "currency": raw.get("currency", ""),
    }

    items = []
    for li in raw.get("itemsLine", []):
        discount = sum(
            float(d.get("amount", 0) or 0)
            for d in (li.get("discounts") or [])
        )
        items.append({
            "name": li.get("name", ""),
            "quantity": float(li.get("quantity", 1) or 1),
            "unit_price": float(li.get("currentUnitPrice", 0) or 0),
            "amount": float(li.get("originalAmount", 0) or 0),
            "tax_group": li.get("taxGroupName", li.get("taxGroup", "")),
            "discount": discount,
        })

    return receipt, items


def list_tickets(since: datetime | None = None, page_size: int = _PAGE_SIZE) -> list[dict]:
    """Fetch all receipt stubs from the API (paginated)."""
    if since is None:
        since = datetime.now(timezone.utc) - timedelta(days=730)  # 2 years

    country = _country()
    all_tickets = []
    page = 1

    with httpx.Client(timeout=30) as client:
        while True:
            resp = client.get(
                f"{_TICKETS_BASE}/v2/{country}/tickets",
                headers=_headers(),
                params={"pageNumber": page, "pageSize": page_size},
            )
            resp.raise_for_status()
            data = resp.json()

            tickets = data.get("tickets", [])
            total = int(data.get("totalCount", 0))

            for t in tickets:
                ticket_date_str = t.get("date", t.get("receiptDate", ""))
                if ticket_date_str:
                    try:
                        ticket_date = datetime.fromisoformat(ticket_date_str.replace("Z", "+00:00"))
                        if ticket_date.tzinfo is None:
                            ticket_date = ticket_date.replace(tzinfo=timezone.utc)
                        # since is always UTC-aware; stop paginating once dates go older
                        if since.tzinfo is not None and ticket_date < since:
                            return all_tickets
                    except ValueError:
                        pass
                all_tickets.append(t)

            if len(all_tickets) >= total or not tickets:
                break
            page += 1
            time.sleep(0.3)  # be polite

    return all_tickets


def get_ticket(ticket_id: str) -> tuple[dict, list[dict]]:
    """Fetch full receipt detail and return (receipt, items)."""
    country = _country()
    with httpx.Client(timeout=30) as client:
        resp = client.get(
            f"{_TICKETS_BASE}/v3/{country}/tickets/{ticket_id}",
            headers=_headers(),
        )
        resp.raise_for_status()
        return _parse_receipt(resp.json())


def sync_all(since: datetime | None = None, progress_cb=None) -> tuple[int, int]:
    """
    Fetch all receipts since `since`, store in DB.
    Returns (new_count, total_count).
    Calls progress_cb(current, total) if provided.
    """
    from lidl import db

    db_path = os.getenv("LIDL_DB_PATH", "lidl.db")
    db.init(db_path)

    stubs = list_tickets(since)
    total = len(stubs)
    new_count = 0

    for i, stub in enumerate(stubs):
        if progress_cb:
            progress_cb(i + 1, total)

        ticket_id = stub["id"]
        receipt, items = get_ticket(ticket_id)
        db.upsert_receipt(receipt, items, db_path)
        new_count += 1
        time.sleep(0.2)  # be polite

    return new_count, total
