#!/bin/sh
# Fail if an agent branch (factory/*) changes a protected path.
# Usage: check-protected-paths.sh <head-branch> <base-sha>
set -euf  # -f: no filename globbing, patterns are matched by `case`
head_ref="$1"; base_sha="$2"
case "$head_ref" in
  factory/*) ;;
  *) echo "Not an agent branch ($head_ref) — skipping."; exit 0 ;;
esac

patterns=$(grep -vE '^\s*(#|$)' .github/protected-paths.txt)
violations=""
for f in $(git diff --name-only "$base_sha"...HEAD); do
  for p in $patterns; do
    # shellcheck disable=SC2254
    case "$f" in $p) violations="$violations\n  $f (matches $p)";; esac
  done
done

if [ -n "$violations" ]; then
  printf "Agent branch %s changes protected paths:%b\n" "$head_ref" "$violations"
  echo "A human must make these changes in a separate PR."
  exit 1
fi
echo "No protected paths touched."
