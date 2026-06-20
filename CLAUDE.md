# Lidl Invoices — Project Context

## What this is
CLI tool to fetch, cache, and search Lidl Plus receipts via the unofficial reverse-engineered API.
Communicates with `tickets.lidlplus.com` using OAuth2 PKCE auth against `accounts.lidl.com`.

## Setup
```sh
uv sync
uv run playwright install chromium
cp .env.example .env   # fill in LIDL_PHONE, LIDL_PASSWORD, LIDL_COUNTRY
uv run lidl sync       # first run: browser opens for SMS 2FA
```

## Run commands
```sh
uv run lidl sync            # fetch all receipts, store in SQLite
uv run lidl search "banana" # search item names across all cached receipts
uv run lidl show <id>       # full receipt detail
uv run lidl stats           # purchase summary
```

## Run tests
```sh
uv run pytest tests/test_db.py tests/test_search.py   # smoke — no network
uv run pytest tests/test_client.py                    # integration — uses fixtures
uv run pytest                                          # all tests
```

## Key files
- `ARCHITECTURE.md` — design decisions and why
- `BACKLOG.md` — shipped features + future ideas
- `lidl/auth.py` — OAuth2 PKCE login + token refresh
- `lidl/client.py` — Lidl Plus API wrapper (tickets list + detail)
- `lidl/db.py` — SQLite schema + upsert + query helpers
- `lidl/search.py` — fuzzy item search across line_items
- `cli.py` — Click CLI entrypoint
- `tests/` — pytest smoke + integration tests

## Working rules

### Feature workflow (every change, no exceptions)
1. `git checkout -b feat/<short-name>` — never work directly on main
2. Design + update `ARCHITECTURE.md` if decisions change
3. Write tests first (failing)
4. Implement until tests pass
5. Update `BACKLOG.md` in the same pass
6. `uv run pytest` — all green
7. `/code-review` — address correctness findings before merging
8. `git add -A && git commit -m "<type>: <what and why>"` — only after tests pass
9. `git checkout main && git merge feat/<short-name>`
10. `git branch -d feat/<short-name>`

**Commit rule: commit as soon as all tests are green. Do not leave working changes uncommitted.**

### Commit message convention
- `feat:` new feature
- `fix:` bug fix
- `test:` tests only
- `chore:` deps, docs, config
- `security:` security fix or hardening

### Other rules
- No global installs — `uv run` for everything
- Never commit `.env` (contains credentials and refresh token)
- Never commit `lidl.db` (personal purchase data)
- Fixtures in `tests/fixtures/` are sanitized — no real item names or amounts
