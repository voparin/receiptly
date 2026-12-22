# Backend — Context

Python 3.11+, managed with `uv`. Run all commands from `backend/` (or use the root `make` targets).

## Setup (humans only — needs real credentials)
```sh
uv sync
uv run playwright install chromium
cp .env.example .env   # fill in LIDL_PHONE, LIDL_PASSWORD, LIDL_COUNTRY
uv run lidl login      # browser opens for SMS 2FA
uv run lidl sync       # fetch all receipts into lidl.db
uv run lidl serve      # web UI on http://localhost:8000
```
Agents and CI never run `login` or `sync` against the real API, and never open `lidl.db`.
Use synthetic data instead:
```sh
uv run lidl seed-fake                        # fake.db: ~3 years of realistic fictional receipts
LIDL_DB_PATH=fake.db uv run lidl serve       # browse it in the web UI / call /api/v1
uv run python -m lidl.fake_lidl --port 8900  # fake Lidl Plus API (token + tickets endpoints)
```
To sync against the fake API (all four variables are required; the client refuses otherwise):
```sh
echo "LIDL_REFRESH_TOKEN=fake-start" > /tmp/fake.env
LIDL_ACCOUNTS_BASE=http://127.0.0.1:8900 LIDL_TICKETS_BASE=http://127.0.0.1:8900/api \
LIDL_ENV_FILE=/tmp/fake.env LIDL_DB_PATH=fake-sync.db uv run lidl sync
```
Fake mode guards: both overrides together and localhost only; `LIDL_ENV_FILE` must hold only `fake-…`
tokens (a real token anywhere is refused); only empty/fake DBs are synced into; `lidl login` is off.
A real sync refuses a fake DB. Tests are hermetic (`tests/conftest.py`): no real .env, no network, no browser.

## Tests
```sh
uv run pytest -q                       # everything (no network)
uv run pytest tests/test_client.py     # API client + parser, against sanitized fixtures
```
Shared synthetic receipts live in `tests/conftest.py`. Fixtures are sanitized: no real item
names, amounts or IDs.

## Layout
- `lidl/auth.py` — OAuth2 PKCE login (Playwright) + token refresh. **High risk.**
- `lidl/client.py` — Lidl Plus API wrapper, HTML receipt parser, `sync_all`. **High risk.**
- `lidl/db.py` — SQLite schema, upsert, every stats/analytics query
- `lidl/search.py` — SQL LIKE + fuzzy fallback
- `lidl/ai.py` — Claude-powered insights (streams sections)
- `lidl/fake_data.py` — deterministic synthetic receipts + Lidl API payloads (HTML/JSON)
- `lidl/fake_lidl.py` — fake Lidl Plus API server for end-to-end tests and local dev
- `cli.py` — Click CLI entry point (`lidl`)
- `web/server.py` — FastAPI app: HTML pages (Jinja templates in `web/templates/`)
- `web/api.py` — JSON API `/api/v1` (bearer auth, Pydantic response models) — the Android contract
- `tests/` — pytest; `conftest.py` holds the shared synthetic data

## Conventions
- New DB queries go in `lidl/db.py`, take `path: str | None = None`, return plain dicts/lists.
- Web routes stay thin: call `db.*`, then render. Shared logic goes in `lidl/`, not in routes.
- API routes: explicit Pydantic `response_model`, validated params (`Query(ge=…)`, `Literal` enums),
  errors via `HTTPException`. After any change run `make api-spec` and commit `api/openapi.json`.
- Every new query or route gets a test using the `conftest.py` data.
