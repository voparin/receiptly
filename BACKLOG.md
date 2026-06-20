# Backlog

## Shipped
- [x] Project scaffold (pyproject.toml, CLAUDE.md, ARCHITECTURE.md, git hooks)
- [x] `auth.py` — OAuth2 PKCE login (Playwright) + token refresh
- [x] `db.py` — SQLite schema, upsert, search, stats
- [x] `client.py` — paginated ticket list + detail fetch, response parsing
- [x] `search.py` — SQL LIKE + fuzzy fallback (thefuzz)
- [x] `cli.py` — `login`, `sync`, `search`, `show`, `stats` commands (Rich output)
- [x] Tests — 30 passing (21 smoke, 9 integration with respx mocks)

## Future / analysis
- [ ] `lidl stats --item "banana"` — price history over time for a specific item
- [ ] `lidl export` — CSV export of all line items for external analysis
- [ ] Spend by category / tax group
- [ ] Weekly/monthly spend trend chart (terminal sparkline via Rich)
- [ ] Price inflation tracking per item
- [ ] Lightweight web UI (FastAPI + minimal HTML, chart.js for trends)
