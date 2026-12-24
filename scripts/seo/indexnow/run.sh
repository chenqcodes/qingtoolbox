#!/usr/bin/env bash
set -euo pipefail
ledger="$RUNNER_TEMP/indexnow-ledger"
ref=refs/heads/indexnow-state
args=()
if git ls-remote --exit-code --heads origin "$ref" >/dev/null; then
  git fetch --no-tags --depth=1 origin "$ref"
  git worktree add --detach "$ledger" FETCH_HEAD
else
  status=$?
  # ls-remote 2 specifically means there is no matching ref.
  [[ $status == 2 ]] || exit "$status"
  git worktree add --orphan -b indexnow-state "$ledger"
  args+=(--initialize)
fi
git config user.name 'github-actions[bot]'
git config user.email '41898282+github-actions[bot]@users.noreply.github.com'
python3 scripts/seo/indexnow/notify.py "$ledger" "$MANIFEST_DIGEST" "${args[@]}"
