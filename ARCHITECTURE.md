# Architecture

## Repository layout
Monorepo. `backend/` holds the Python app (CLI, web UI, API client, SQLite). An Android client
(`android/`) will talk to the backend over a JSON API whose OpenAPI spec is committed in `api/`.
The backend stays the single source of truth for Lidl auth, parsing, storage and analytics, so
the reverse-engineered parts never have to be ported to the app.

## Guardrails (CI and repo policy)
Agents propose; deterministic checks decide. All gates run in `.github/workflows/ci.yml`:

| Check (job name) | What it enforces |
|---|---|
| `backend (lint + tests + API contract)` | `make check`: `uv sync --locked` (lockfile matches), ruff (bug-catching rules), full pytest incl. the OpenAPI drift test |
| `secret scan (gitleaks)` | No credentials in any commit of the PR |
| `protected paths` (`guard.yml`) | If any actor — PR author, pusher, or the author/committer of any commit — is not a trusted human (`TRUSTED_AUTHORS` repo variable, default: repo owner), the PR may not touch `.github/protected-paths.txt` paths (CI, `.claude/`, `scripts/`, build/test entry points incl. shadowing names like `GNUmakefile` or `ruff.toml`, auth, deps, signing). Renames count via the old name; an incomplete API file/commit list fails; retargeting re-runs it. Dependabot may change only dependency files and `ci.yml` pins |

- **Why the guard is a separate `pull_request_target` workflow:** a normal `pull_request` run executes
  the PR's own copy of the workflow and scripts, so an agent could edit the guard to pass itself.
  `pull_request_target` runs the base branch's copy and the guard only reads the PR's file list via
  the API; it never checks out or runs PR code. It first runs on PRs opened after it lands on `main`.
- **Two tiers of high-risk files:** `protected-paths.txt` = forbidden to agents; CODEOWNERS = that
  plus `client.py` and `api/openapi.json`, which agents may change with the owner's approval.
- **Limits of the guard:** commit author logins come from commit emails, which a bot could forge;
  a status check can be imitated by another job with the same name. The authoritative controls are
  branch protection with required CODEOWNERS review, and bots that can push only to `factory/*`
  branches (rulesets). The guard is defence in depth.
- **Agents must never act with a trusted human's GitHub identity** (e.g. your PAT): the guard trusts
  identities, not branch names. The factory uses its own bot identity (step 6).
- **Local mirror:** the pre-commit hook runs gitleaks (if installed), ruff and the smoke tests.
- **CODEOWNERS** marks the high-risk paths; it becomes enforcing once code-owner review is required.
- **Actions are pinned by commit SHA**; Dependabot proposes updates (actions + `uv` deps) weekly.
- **Server-side enforcement** (PR required, checks required, no force-push) is defined in
  `scripts/apply-branch-protection.sh`. GitHub only offers rulesets for private repos on paid plans,
  so until then the checks are advisory: nothing stops a direct push to `main`. The dark factory must
  not run unattended before this is applied.

## Auth flow
OAuth2 PKCE authorization-code flow against `accounts.lidl.com`.

- **Client ID:** `LidlPlusNativeClient` (hardcoded public credential from reverse engineering)
- **Initial login:** Playwright opens a Chromium browser, user completes phone + password + SMS 2FA interactively. The OAuth callback URL (`com.lidlplus.app://callback?code=...`) is intercepted to extract the auth code.
- **Token exchange:** POST to `accounts.lidl.com/connect/token` with code + PKCE verifier → returns `access_token` (short-lived) + `refresh_token` (long-lived).
- **Token persistence:** `refresh_token`, `access_token` and its expiry (`LIDL_TOKEN_EXPIRES_AT`, 60 s safety margin) are written back to `.env` via `python-dotenv`, so separate CLI invocations reuse a still-valid access token.
- **Refresh:** On every API call, check token expiry. If expired, POST to `/connect/token` with `grant_type=refresh_token` and persist the rotated tokens. No browser needed after first login.

## API client
Base URL: `https://tickets.lidlplus.com/api`

- `GET /v2/<country>/tickets?pageNumber=N` — paginated list, returns `{tickets, totalCount, size}`
- `GET /v3/<country>/tickets/<id>` — full receipt detail with line items
- All requests: `Authorization: Bearer <access_token>` plus app-identifying headers (`App-Version`, `Operating-System: iOS`, `App-Identifier`); the single source of truth is `_APP_HEADERS` in `backend/lidl/auth.py`.

Pagination: fetch pages until `len(accumulated) >= totalCount`.

## Database
SQLite via Python stdlib `sqlite3`. Single file at `LIDL_DB_PATH` (default `lidl.db`, relative to the working directory — normally `backend/`).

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

Sync is incremental: already-cached receipt IDs are skipped unless `--force`. A receipt whose detail fetch fails is logged and reported (CLI and web UI) rather than silently dropped; the rest of the sync continues.

## JSON API (`/api/v1`)
The contract between backend and Android app. Lives in `backend/web/api.py`, mounted on the
same FastAPI app as the HTML UI.

- **Auth:** every route except `/api/v1/health` requires `Authorization: Bearer <RECEIPTLY_API_TOKEN>`
  (constant-time compare). If the token is unset the API fails closed (503), so a fresh deployment
  is never accidentally open. The HTML UI is unauthenticated and must stay on a private network.
- **Contract:** `api/openapi.json` is generated from the API routes only (`make api-spec`) and
  committed. `tests/test_api_contract.py` fails when it drifts from the code. The Android client
  is generated from this file. Removing or renaming a field/route/parameter is a breaking change
  (high risk); adding is fine.
- **Strictness:** unlike the lenient HTML routes, invalid parameters return 422 (enums for sort
  keys, bounded paging), so clients get typed enums instead of silent fallbacks.
- **operationIds** are the handler names (`receipt_detail`, `stats_yoy`, …) for clean generated method names.
- **Not yet exposed:** basket inflation (`/stats/basket`) and AI insights (SSE stream).

## Synthetic data and the fake Lidl API
Real data (`lidl.db`) and real credentials (`.env`) never reach agents, CI or screenshots.
- `lidl/fake_data.py` generates deterministic fictional receipts (seeded): weekday rhythm, a stable
  staple basket, co-purchased pairs, per-item inflation, rare price spikes, discounts, a mid-history
  product rename and accented names, so every stats query has meaningful data. IDs start with `FAKE`.
  `lidl seed-fake` writes them to a DB and refuses any DB holding non-`FAKE` receipts.
- `lidl/fake_lidl.py` serves the token, ticket-list and ticket-detail endpoints from that data, in the
  Hungarian HTML or the JSON receipt format, with optional failure injection. End-to-end tests run the
  real `auth` + `client` + parser + DB against it.
- The client reaches it in **fake mode**, switched on by `LIDL_ACCOUNTS_BASE` / `LIDL_TICKETS_BASE`.
  `auth.fake_mode()` validates the whole setup: both variables together, localhost only, and an
  explicit throwaway `LIDL_ENV_FILE` whose stored tokens are all `fake-…` (a content check, so copies,
  links and other paths to the real `.env` are refused too); `lidl login` is disabled. `sync_all`
  fails closed: in fake mode it only writes to empty or fake DBs; a real sync refuses a fake DB.
- Tests are hermetic (`tests/conftest.py`): a throwaway env file, no non-localhost network, no browser.
- `lidl seed-fake` only replaces empty files or verified fake DBs (`db.classify_db`); it builds in a
  temp file, swaps it in atomically and removes stale `-wal`/`-shm` files.

## Search
Two-pass:
1. SQL `LIKE '%query%'` (case-insensitive via `COLLATE NOCASE`) for exact substring matches — fast.
2. `thefuzz` fuzzy match on all distinct item names for typo tolerance — applied only when SQL returns 0 results.

## CLI
Built with `click`. Rich tables for output. Commands: `login`, `sync`, `search`, `show`, `stats` (+ subcommands), `items`, `serve`.

## Why not use the `lidl-plus` PyPI package
The `Andre0512/lidl-plus` package exists but is unmaintained (last commit 2023) and bundles Selenium. We implement a thinner client with Playwright (already needed for browser automation) and `httpx` for HTTP. This gives us full control and avoids a dependency that may break silently.
