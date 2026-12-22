#!/bin/sh
# Tests for check-protected-paths.sh. Run from repo root: sh scripts/test-check-protected-paths.sh
set -u
guard=scripts/check-protected-paths.sh
fails=0

# expect <pass|fail> <description> <paths, \n-separated> <trusted> <actors...>
# (No pipelines into expect: they run in a subshell and would lose the fail counter.)
expect() {
  want="$1"; desc="$2"; paths="$3"; trusted="$4"; shift 4
  if printf '%b' "$paths" | sh "$guard" "$trusted" "$@" >/dev/null 2>&1; then got=pass; else got=fail; fi
  if [ "$got" = "$want" ]; then echo "ok   - $desc"; else echo "FAIL - $desc (wanted $want, got $got)"; fails=$((fails+1)); fi
}

expect fail "bot changing Makefile" 'Makefile\n' owner bot
expect pass "bot changing an unprotected file" 'backend/lidl/db.py\n' owner bot
expect pass "trusted owner changing Makefile" 'Makefile\n' owner owner
expect fail "owner PR but bot pushed" 'Makefile\n' owner owner bot
expect fail "bot editing the protected list" '.github/protected-paths.txt\n' owner bot
expect fail "bot editing CI (nested path)" '.github/workflows/ci.yml\n' owner bot
expect fail "bot renaming a script away (old name)" 'docs/x.sh\nscripts/old.sh\n' owner bot
expect fail "bot editing auth" 'backend/lidl/auth.py\n' owner bot
expect pass "dependabot updating uv.lock" 'backend/uv.lock\n' owner 'dependabot[bot]'
expect pass "dependabot bumping an action pin" '.github/workflows/ci.yml\n' owner 'dependabot[bot]'
expect fail "dependabot touching auth" 'backend/lidl/auth.py\n' owner 'dependabot[bot]'
expect fail "bot updating uv.lock" 'backend/uv.lock\n' owner bot
expect fail "dependabot + bot updating uv.lock" 'backend/uv.lock\n' owner 'dependabot[bot]' bot
expect fail "last line without newline still read" 'Makefile' owner bot
expect pass "no changed files" '' owner bot
expect fail "literal glob chars in a filename" 'scripts/*\n' owner bot

expect fail "bot adding GNUmakefile (shadows Makefile)" 'GNUmakefile\n' owner bot
expect fail "bot adding makefile (shadows Makefile)" 'makefile\n' owner bot
expect fail "bot adding ruff.toml (overrides lint)" 'backend/ruff.toml\n' owner bot
expect fail "bot adding a root conftest.py" 'backend/conftest.py\n' owner bot
expect fail "bot adding pytest.ini" 'backend/pytest.ini\n' owner bot
expect fail "dependabot editing the guard itself" '.github/workflows/guard.yml\n' owner 'dependabot[bot]'
expect fail "owner PR with a commit by unknown author" 'Makefile\n' owner owner owner unknown-author
expect pass "bot editing client.py (needs approval, not forbidden)" 'backend/lidl/client.py\n' owner bot

if [ "$fails" -ne 0 ]; then echo "$fails guard test(s) failed"; exit 1; fi
echo "all guard tests passed"
