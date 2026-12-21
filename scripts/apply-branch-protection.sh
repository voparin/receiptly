#!/bin/sh
# Server-side enforcement for `main`: PR required, CI checks required, no force-push/deletion.
# Needs a public repo or GitHub Pro for private repos. Run once: sh scripts/apply-branch-protection.sh
# Re-running updates the existing ruleset.
set -eu
repo="${1:-voparin/receiptly}"
name="main-protection"

body=$(cat <<JSON
{
  "name": "$name",
  "target": "branch",
  "enforcement": "active",
  "conditions": { "ref_name": { "include": ["~DEFAULT_BRANCH"], "exclude": [] } },
  "rules": [
    { "type": "deletion" },
    { "type": "non_fast_forward" },
    { "type": "pull_request",
      "parameters": {
        "required_approving_review_count": 0,
        "require_code_owner_review": false,
        "dismiss_stale_reviews_on_push": true,
        "require_last_push_approval": false,
        "required_review_thread_resolution": false
      } },
    { "type": "required_status_checks",
      "parameters": {
        "strict_required_status_checks_policy": true,
        "required_status_checks": [
          { "context": "backend (lint + tests + API contract)" },
          { "context": "secret scan (gitleaks)" },
          { "context": "protected paths (agent branches)" }
        ] } }
  ]
}
JSON
)

existing=$(gh api "repos/$repo/rulesets" --jq ".[] | select(.name==\"$name\") | .id")
if [ -n "$existing" ]; then
  echo "$body" | gh api -X PUT "repos/$repo/rulesets/$existing" --input - >/dev/null
  echo "Updated ruleset $name ($existing)."
else
  echo "$body" | gh api -X POST "repos/$repo/rulesets" --input - >/dev/null
  echo "Created ruleset $name."
fi
# Later, when agents open PRs as a bot identity: set required_approving_review_count to 1
# and require_code_owner_review to true, so high-risk paths need your approval.
