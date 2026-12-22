import logging
import os
import re
import time
from datetime import datetime, timezone
from html import unescape

import httpx

from lidl.auth import fake_mode, get_access_token, local_override, _APP_HEADERS

_TICKETS_BASE = "https://tickets.lidlplus.com/api"
_PAGE_SIZE = 100

log = logging.getLogger(__name__)


def _tickets_base() -> str:
    return local_override("LIDL_TICKETS_BASE", _TICKETS_BASE)


def _country() -> str:
    return os.getenv("LIDL_COUNTRY", "HU").upper()


def _headers() -> dict:
    return {
        "Authorization": f"Bearer {get_access_token()}",
        **_APP_HEADERS,
    }


def _hu_price(s: str) -> float:
    """Convert Hungarian price string '1 700' or '425,00' to float."""
    return float(s.replace("\xa0", "").replace(" ", "").replace(",", "."))


def _parse_html_items(html: str) -> list[dict]:
    """Parse line items from Hungarian HTML receipt."""
    # Each item appears in two spans with the same art-id:
    #   1. Detail span: "  0,500 kg  *  699,00 Ft /kg " — no tax code at end
    #   2. Summary span: "BANÁN KG  350  C00" — ends with tax code (letter + 2 digits)
    # We only process summary spans (identified by the tax code suffix).
    # The same art-id can appear multiple times when the same product is bought
    # more than once, so we do NOT deduplicate by art-id.
    items = []

    for m in re.finditer(
        r'<span[^>]+class="article"([^>]*)>([^<]*)</span>', html
    ):
        attrs_str, text = m.group(1), unescape(m.group(2))

        def attr(name: str, _a=attrs_str) -> str:
            a = re.search(rf'{name}="([^"]*)"', _a)
            return a.group(1) if a else ""

        # Skip detail spans — they don't end with the tax code pattern
        if not re.search(r"\s{2,}[A-Z]\d{2}\s*$", text.strip()):
            continue

        art_id = attr("data-art-id")
        description = unescape(attr("data-art-description"))
        unit_price_str = attr("data-unit-price")
        quantity_str = attr("data-art-quantity")
        tax_type = attr("data-tax-type")

        if not art_id or not description:
            continue

        unit_price = _hu_price(unit_price_str) if unit_price_str else 0.0
        quantity = float(quantity_str.replace(",", ".")) if quantity_str else 1.0

        # Parse total amount from summary text: number before the tax code
        amount = 0.0
        amount_match = re.search(r"([\d][\d\xa0 ]*(?:,\d+)?)\s{2,}[A-Z]\d{2}\s*$", text.strip())
        if amount_match:
            try:
                amount = _hu_price(amount_match.group(1).strip())
            except ValueError:
                pass

        # Sanity: amount must be within 10x of unit_price * quantity
        expected = unit_price * quantity
        if expected > 0 and (amount <= 0 or amount > expected * 10):
            amount = expected

        items.append({
            "name": description,
            "quantity": quantity,
            "unit_price": unit_price,
            "amount": amount if amount else unit_price * quantity,
            "tax_group": tax_type,
            "discount": 0.0,
        })

    return items


def _parse_receipt(raw: dict) -> tuple[dict, list[dict]]:
    # currency is either a string or {"code": "HUF", "symbol": "Ft"}
    currency_field = raw.get("currency", "")
    if isinstance(currency_field, dict):
        currency = currency_field.get("code", "")
    else:
        currency = currency_field or ""

    store = raw.get("store") or {}
    receipt = {
        "id": raw["id"],
        "date": raw.get("date", raw.get("receiptDate", "")),
        "store_name": store.get("name", ""),
        "store_address": store.get("address", ""),
        "total": float(raw.get("totalAmount", 0) or 0),
        "currency": currency or raw.get("currencyCode", "HUF"),
    }

    # HTML receipt (Hungary)
    html = raw.get("htmlPrintedReceipt", "")
    if html:
        items = _parse_html_items(html)
        return receipt, items

    # JSON receipt (other countries)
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
    """Fetch all receipt stubs from the API (paginated). Pass since=None for full history."""
    country = _country()
    all_tickets = []
    page = 1

    with httpx.Client(timeout=30) as http:
        while True:
            resp = http.get(
                f"{_tickets_base()}/v2/{country}/tickets",
                headers=_headers(),
                params={"pageNumber": page, "pageSize": page_size},
            )
            resp.raise_for_status()
            data = resp.json()

            tickets = data.get("tickets", [])
            total = int(data.get("totalCount", 0))

            for t in tickets:
                if since is not None:
                    ticket_date_str = t.get("date", t.get("receiptDate", ""))
                    if ticket_date_str:
                        try:
                            ticket_date = datetime.fromisoformat(ticket_date_str.replace("Z", "+00:00"))
                            if ticket_date.tzinfo is None:
                                ticket_date = ticket_date.replace(tzinfo=timezone.utc)
                            if ticket_date < since:
                                return all_tickets
                        except ValueError:
                            pass
                all_tickets.append(t)

            if len(all_tickets) >= total or not tickets:
                break
            page += 1
            time.sleep(0.3)

    return all_tickets


def get_ticket(ticket_id: str) -> tuple[dict, list[dict]]:
    """Fetch full receipt detail and return (receipt, items)."""
    country = _country()
    with httpx.Client(timeout=30) as client:
        resp = client.get(
            f"{_tickets_base()}/v3/{country}/tickets/{ticket_id}",
            headers=_headers(),
        )
        resp.raise_for_status()
        return _parse_receipt(resp.json())


def sync_all(since: datetime | None = None, force: bool = False,
             progress_cb=None, path: str | None = None,
             errors: list[tuple[str, str]] | None = None) -> tuple[int, int, int]:
    """
    Fetch receipts and store in DB. Skips already-cached IDs unless force=True.
    Stops paginating stubs as soon as all remaining stubs on a page are cached.

    Returns (new_count, total_count, skipped_count).
    Calls progress_cb(current, total, skipped) if provided.
    A receipt whose detail fetch fails is logged and skipped; pass `errors`
    to collect (ticket_id, error message) pairs for reporting.
    """
    from lidl import db

    db_path = path or os.getenv("LIDL_DB_PATH", "lidl.db")
    kind = db.classify_db(db_path)
    if fake_mode():
        if kind not in ("empty", "fake"):  # fail closed: real, initialised, other or unreadable
            raise RuntimeError(f"Refusing to sync fake-server data into {db_path} ({kind} DB). "
                               "Use a separate DB (e.g. LIDL_DB_PATH=fake-sync.db).")
    elif kind == "fake":
        raise RuntimeError(f"Refusing to sync real receipts into {db_path}: it is a fake DB "
                           "(agents and screenshots use it). Point LIDL_DB_PATH at your real DB.")
    db.init(db_path)

    # Load the set of already-cached IDs once up front
    cached_ids: set[str] = set()
    if not force:
        from lidl.db import _conn
        with _conn(db_path) as conn:
            rows = conn.execute("SELECT id FROM receipts").fetchall()
            cached_ids = {r["id"] for r in rows}

    stubs = list_tickets(since)
    total = len(stubs)
    new_count = 0
    skipped = 0

    for i, stub in enumerate(stubs):
        ticket_id = stub["id"]

        if not force and ticket_id in cached_ids:
            skipped += 1
            if progress_cb:
                progress_cb(i + 1, total, skipped)
            continue

        if progress_cb:
            progress_cb(i + 1, total, skipped)

        try:
            receipt, items = get_ticket(ticket_id)
            db.upsert_receipt(receipt, items, db_path)
            new_count += 1
        except Exception as e:
            log.warning("Failed to sync receipt %s: %s", ticket_id, e)
            if errors is not None:
                errors.append((ticket_id, str(e)))
        time.sleep(0.2)

    return new_count, total, skipped

