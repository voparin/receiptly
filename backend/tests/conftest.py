"""
Shared fixtures used across multiple test files.
Imported automatically by pytest.
"""
import pytest
from lidl import db as lidl_db


# ── Shared receipt/item data ──────────────────────────────────────────────────
# 5 receipts across 2023-2024, spanning 2 stores and 3 weekdays.
# r-001, r-002, r-005 = Thursday (wd=4)
# r-003 = Saturday (wd=6)
# r-004 = Wednesday (wd=3)

RECEIPTS = [
    {"id": "r-001", "date": "2023-01-05T10:00:00", "store_name": "LIDL Bp Váci",
     "store_address": "Váci út 1", "total": 2000.0, "currency": "HUF"},
    {"id": "r-002", "date": "2023-01-12T11:00:00", "store_name": "LIDL Bp Váci",
     "store_address": "Váci út 1", "total": 3000.0, "currency": "HUF"},
    {"id": "r-003", "date": "2023-02-04T09:00:00", "store_name": "LIDL Bp Király",
     "store_address": "Király út 1", "total": 1500.0, "currency": "HUF"},
    {"id": "r-004", "date": "2024-01-10T08:00:00", "store_name": "LIDL Bp Váci",
     "store_address": "Váci út 1", "total": 4000.0, "currency": "HUF"},
    {"id": "r-005", "date": "2024-02-15T14:00:00", "store_name": "LIDL Bp Király",
     "store_address": "Király út 1", "total": 2500.0, "currency": "HUF"},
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
def seeded_db(tmp_path):
    """Fresh DB seeded with RECEIPTS + ITEMS. Returns the db path."""
    path = str(tmp_path / "test.db")
    lidl_db.init(path)
    for r in RECEIPTS:
        lidl_db.upsert_receipt(r, ITEMS[r["id"]], path)
    return path


@pytest.fixture(autouse=True)
def _reset_sync_status():
    """Sync state is module-global in web.server; never let one test's sync leak into another."""
    from web import server
    server._sync_status.update(running=False, message="")
    yield
    server._sync_status.update(running=False, message="")
