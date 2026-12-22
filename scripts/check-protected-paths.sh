#!/bin/sh
# Fail if a PR touched by an untrusted actor changes a protected path.
#
# Usage: check-protected-paths.sh "<trusted logins, space-separated>" <actor>... < changed-paths
#   stdin: changed paths, one per line. Include the OLD name of renamed files.
#   actors: the PR author and whoever triggered the run (pusher). The check is
#           skipped only if every actor is trusted.
# dependabot[bot] may change dependency files and ci.yml (action pins), nothing else protected.
#
# Runs from the base branch in guard.yml (pull_request_target): a PR cannot edit
# the guard that judges it. Patterns: .github/protected-paths.txt (shell globs,
# `*` also matches `/`).
set -euf  # -f: no filename globbing; patterns are matched by `case`

trusted="$1"; shift
untrusted=""
for actor in "$@"; do
  is_trusted=no
  for t in $trusted; do
    if [ "$actor" = "$t" ]; then is_trusted=yes; fi
  done
  if [ "$is_trusted" = no ]; then untrusted="$untrusted $actor"; fi
done

if [ -z "$untrusted" ]; then
  echo "All actors trusted ($*) — skipping."
  exit 0
fi

# Dependabot bumps deps and action pins; never the guard itself.
exempt="backend/uv.lock backend/pyproject.toml .github/workflows/ci.yml"
only_dependabot=yes
for actor in $untrusted; do
  if [ "$actor" != "dependabot[bot]" ]; then only_dependabot=no; fi
done
if [ "$only_dependabot" = no ]; then exempt=""; fi

patterns=$(grep -vE '^[[:space:]]*(#|$)' .github/protected-paths.txt)
violations=""
while IFS= read -r f || [ -n "$f" ]; do
  [ -n "$f" ] || continue
  skip=no
  for e in $exempt; do
    case "$f" in $e) skip=yes ;; esac
  done
  if [ "$skip" = yes ]; then continue; fi
  for p in $patterns; do
    case "$f" in
      $p) violations="$violations
  $f (matches $p)"; break ;;
    esac
  done
done

if [ -n "$violations" ]; then
  printf 'Untrusted actor(s)%s changed protected paths:%s\n' "$untrusted" "$violations"
  echo "A trusted human must make these changes in their own PR."
  exit 1
fi
echo "No protected paths touched by untrusted actor(s)$untrusted."
