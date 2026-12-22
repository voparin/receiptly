#!/bin/sh
# Tests for check-protected-paths.sh. Run from repo root: sh scripts/test-check-protected-paths.sh
set -u
guard=scripts/check-protected-paths.sh
fails=0

expect() {  # expect <pass|fail> <description> <trusted> <actors...>  (paths on stdin)
  want="$1"; desc="$2"; trusted="$3"; shift 3
  if sh "$guard" "$trusted" "$@" >/dev/null 2>&1; then got=pass; else got=fail; fi
  if [ "$got" = "$want" ]; then echo "ok   - $desc"; else echo "FAIL - $desc (wanted $want, got $got)"; fails=$((fails+1)); fi
}

printf 'Makefile\n'                         | expect fail "bot changing Makefile"                  owner bot
printf 'backend/lidl/db.py\n'               | expect pass "bot changing an unprotected file"       owner bot
printf 'Makefile\n'                         | expect pass "trusted owner changing Makefile"         owner owner
printf 'Makefile\n'                         | expect fail "owner PR but bot pushed"                 owner owner bot
printf '.github/protected-paths.txt\n'      | expect fail "bot editing the protected list"          owner bot
printf '.github/workflows/ci.yml\n'         | expect fail "bot editing CI (nested path)"            owner bot
printf 'docs/x.sh\nscripts/old.sh\n'        | expect fail "bot renaming a script away (old name)"   owner bot
printf 'backend/lidl/auth.py\n'             | expect fail "bot editing auth"                        owner bot
printf 'backend/uv.lock\n'                  | expect pass "dependabot updating uv.lock"             owner 'dependabot[bot]'
printf '.github/workflows/ci.yml\n'         | expect pass "dependabot bumping an action pin"        owner 'dependabot[bot]'
printf 'backend/lidl/auth.py\n'             | expect fail "dependabot touching auth"                owner 'dependabot[bot]'
printf 'backend/uv.lock\n'                  | expect fail "bot updating uv.lock"                    owner bot
printf 'backend/uv.lock\n'                  | expect fail "dependabot + bot updating uv.lock"       owner 'dependabot[bot]' bot
printf 'Makefile'                           | expect fail "last line without newline still read"    owner bot
printf ''                                   | expect pass "no changed files"                        owner bot
printf 'scripts/*\n'                        | expect fail "literal glob chars in a filename"        owner bot

if [ "$fails" -ne 0 ]; then echo "$fails guard test(s) failed"; exit 1; fi
echo "all guard tests passed"
