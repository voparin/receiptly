# Architecture

## Auth flow
OAuth2 PKCE authorization-code flow against `accounts.lidl.com`.

- **Client ID:** `LidlPlusNativeClient` (hardcoded public credential from reverse engineering)
- **Initial login:** Playwright opens a Chromium browser, user completes phone + password + SMS 2FA interactively. The OAuth callback URL (`com.lidlplus.app://callback?code=...`) is intercepted to extract the auth code.
- **Token exchange:** POST to `accounts.lidl.com/connect/token` with code + PKCE verifier → returns `access_token` (short-lived) + `refresh_token` (long-lived).
- **Token persistence:** `refresh_token` is written back to `.env` (via `python-dotenv` rewrite). `access_token` is kept in memory only.
- **Refresh:** On every API call, check token expiry. If expired, POST to `/connect/token` with `grant_type=refresh_token`. No browser needed after first login.

## API client
Base URL: `https://tickets.lidlplus.com/api`

- `GET /v2/<country>/tickets?pageNumber=N` — paginated list, returns `{tickets, totalCount, size}`
- `GET /v3/<country>/tickets/<id>` — full receipt detail with line items
- All requests: `Authorization: Bearer <access_token>`, `App-Version: 24.1.0`, `Operating-System: iOS`

Pagination: fetch pages until `len(accumulated) >= totalCount`.

## Database
SQLite via Python stdlib `sqlite3`. Single file at `LIDL_DB_PATH` (default `lidl.db`).

### Schema
```sql
CREATE TABLE receipts (
    id TEXT PRIMARY KEY,
    date TEXT NOT NULL,          -- ISO8601
    store_name TEXT,
    store_address TEXT,
    total REAL,
    currency TEXT,
    synced_at TEXT NOT NULL
);

CREATE TABLE line_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    receipt_id TEXT NOT NULL REFERENCES receipts(id),
    name TEXT NOT NULL,
    quantity REAL,
    unit_price REAL,
    amount REAL,
    tax_group TEXT,
    discount REAL
);

CREATE INDEX idx_line_items_name ON line_items(name);
CREATE INDEX idx_receipts_date ON receipts(date);
```

Upsert on sync: `INSERT OR REPLACE` for receipts, delete + re-insert for line items.

## Search
Two-pass:
1. SQL `LIKE '%query%'` (case-insensitive via `COLLATE NOCASE`) for exact substring matches — fast.
2. `thefuzz` fuzzy match on all distinct item names for typo tolerance — applied only when SQL returns 0 results.

## CLI
Built with `click`. Rich tables for output. Commands: `sync`, `search`, `show`, `stats`.

## Why not use the `lidl-plus` PyPI package
The `Andre0512/lidl-plus` package exists but is unmaintained (last commit 2023) and bundles Selenium. We implement a thinner client with Playwright (already needed for browser automation) and `httpx` for async HTTP. This gives us full control and avoids a dependency that may break silently.
