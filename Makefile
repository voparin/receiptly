# One obvious command per job. Humans, agents and CI all use these targets.
.PHONY: check backend-check backend-lint backend-test backend-smoke backend-sync-deps \
        api-spec guard-test secrets fake-db fake-lidl install-hooks

check: backend-check guard-test  ## Everything that must be green before a PR (more targets join as layers are added)

backend-sync-deps:  ## Install deps exactly as locked (fails if uv.lock is out of date)
	cd backend && uv sync --locked

backend-check: backend-sync-deps backend-lint backend-test  ## Lint + full backend test suite (no network)

backend-lint:
	cd backend && uv run ruff check .

backend-test:
	cd backend && uv run pytest -q

backend-smoke:  ## Fast subset used by the pre-commit hook
	cd backend && uv run pytest -q tests/test_db.py tests/test_search.py tests/test_html_parser.py tests/test_new_db.py tests/test_ai.py tests/test_web.py tests/test_api.py tests/test_api_contract.py

api-spec:  ## Regenerate api/openapi.json from the backend (commit the result)
	mkdir -p api
	cd backend && uv run python -m web.api > ../api/openapi.json

guard-test:  ## Tests for the protected-paths guard script
	sh scripts/test-check-protected-paths.sh

secrets:  ## Scan staged changes for secrets (needs gitleaks: `brew install gitleaks`)
	gitleaks git --pre-commit --staged --redact --no-banner .

fake-db:  ## Synthetic receipts DB at backend/fake.db (dev, demos, screenshots). Serve: LIDL_DB_PATH=fake.db uv run lidl serve
	cd backend && uv run lidl seed-fake --path fake.db --force

fake-lidl:  ## Fake Lidl Plus API on :8900 (point the client at it with LIDL_ACCOUNTS_BASE / LIDL_TICKETS_BASE)
	cd backend && uv run python -m lidl.fake_lidl --port 8900

install-hooks:
	sh scripts/install-hooks.sh
