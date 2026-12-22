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


@pytest.fixture(autouse=True)
def _hermetic(tmp_path_factory, monkeypatch):
    """Safety net for every test: never touch real credentials, real data, the network or a browser.

    - LIDL_ENV_FILE and LIDL_DB_PATH default to throwaway files (tests may override them), so the
      real backend/.env and backend/lidl.db are never read or written.
    - Credentials that load_dotenv() copied from the real .env at import time are removed.
    - DNS lookups and connections are refused unless they target localhost (respx mocks never
      open sockets; the fake Lidl server listens on 127.0.0.1).
    - Playwright refuses to launch (lidl login would open a real browser).
    Limits: patches apply in-process only; tests must not spawn subprocesses that touch the network.
    """
    import socket

    scratch = tmp_path_factory.mktemp("hermetic")
    (scratch / "test.env").write_text("")
    monkeypatch.setenv("LIDL_ENV_FILE", str(scratch / "test.env"))
    monkeypatch.setenv("LIDL_DB_PATH", str(scratch / "test.db"))
    for var in ("LIDL_REFRESH_TOKEN", "LIDL_ACCESS_TOKEN", "LIDL_TOKEN_EXPIRES_AT", "LIDL_PHONE",
                "LIDL_PASSWORD", "LIDL_ACCOUNTS_BASE", "LIDL_TICKETS_BASE", "ANTHROPIC_AUTH_TOKEN",
                "ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "RECEIPTLY_API_TOKEN"):
        monkeypatch.delenv(var, raising=False)

    local = ("127.0.0.1", "::1", "localhost")

    def refuse_unless_local(host, what):
        if isinstance(host, bytes):
            host = host.decode()
        if isinstance(host, str) and host not in local and not host.startswith("/"):
            raise RuntimeError(f"test tried to reach the network ({what}): {host!r}")

    real_getaddrinfo = socket.getaddrinfo
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def guarded_getaddrinfo(host, *a, **k):
        refuse_unless_local(host, "dns")
        return real_getaddrinfo(host, *a, **k)

    def guarded_connect(self, address):
        refuse_unless_local(address[0] if isinstance(address, tuple) else address, "connect")
        return real_connect(self, address)

    def guarded_connect_ex(self, address):
        refuse_unless_local(address[0] if isinstance(address, tuple) else address, "connect_ex")
        return real_connect_ex(self, address)

    monkeypatch.setattr(socket, "getaddrinfo", guarded_getaddrinfo)
    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", guarded_connect_ex)

    try:
        import playwright.sync_api as pw

        def no_browser(*a, **k):
            raise RuntimeError("tests must not launch a browser")
        monkeypatch.setattr(pw, "sync_playwright", no_browser)
    except ImportError:
        pass
