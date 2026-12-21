# One obvious command per job. Humans, agents and CI all use these targets.
.PHONY: check backend-check backend-smoke backend-sync-deps api-spec install-hooks

check: backend-check  ## Everything that must be green before a PR (more targets join as layers are added)

backend-sync-deps:
	cd backend && uv sync

backend-check: backend-sync-deps  ## Full backend test suite (no network: HTTP is mocked)
	cd backend && uv run pytest -q

backend-smoke:  ## Fast subset used by the pre-commit hook
	cd backend && uv run pytest -q tests/test_db.py tests/test_search.py tests/test_html_parser.py tests/test_new_db.py tests/test_ai.py tests/test_web.py tests/test_api.py tests/test_api_contract.py

api-spec:  ## Regenerate api/openapi.json from the backend (commit the result)
	mkdir -p api
	cd backend && uv run python -m web.api > ../api/openapi.json

install-hooks:
	sh scripts/install-hooks.sh
