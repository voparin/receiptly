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
Agents and CI never run `login` or `sync` against the real API: all tests mock HTTP with `respx`.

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
