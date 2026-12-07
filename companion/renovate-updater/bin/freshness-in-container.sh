#!/usr/bin/env bash
# Runs inside the Renovate image (non-root), started by renovate-freshness.
# For each server repository: check it out with its owner's token, run its
# scripts/check-update-pipeline.sh, and on drift open or update an issue in
# that repository. Tokens arrive as FLEET_READ_TOKEN_<OWNER> variables.
set -uo pipefail

token_for() {
  local v
  v="FLEET_READ_TOKEN_$(printf '%s' "$1" | tr '[:lower:]-' '[:upper:]_' | tr -cd 'A-Z0-9_')"
  printf '%s' "${!v:-}"
}

# git reads the token from the environment through this helper; the value is
# never in a command line.
export GIT_TERMINAL_PROMPT=0
# shellcheck disable=SC2016 # expanded by git, not here
git_auth=(-c 'credential.helper=' -c 'credential.helper=!f() { echo username=x-access-token; echo "password=$GIT_TOKEN"; }; f'
  -c 'url.https://github.com/.insteadOf=git@github.com:')

failed=0
for repo in $FRESHNESS_REPOS; do
  owner="${repo%%/*}"
  dir="/work/${repo//\//_}"
  export GIT_TOKEN GH_TOKEN
  GIT_TOKEN="$(token_for "$owner")"
  GH_TOKEN="$GIT_TOKEN"
  echo "== $repo"
  if ! git "${git_auth[@]}" clone -q --depth 1 "https://github.com/$repo.git" "$dir" ||
     ! git "${git_auth[@]}" -C "$dir" submodule -q update --init --depth 1; then
    echo "could not check out $repo"
    failed=1
    continue
  fi
  if [[ ! -f "$dir/scripts/check-update-pipeline.sh" ]]; then
    echo "no scripts/check-update-pipeline.sh in $repo; nothing to check"
    continue
  fi
  if bash "$dir/scripts/check-update-pipeline.sh" | tee "$dir.out"; then
    continue
  fi
  failed=1
  title="Update pipeline has drifted from its recorded state"
  # shellcheck disable=SC2016 # literal backticks
  body="$(printf 'Weekly update-pipeline check (run by the companion updater) found drift:\n\n```\n%s\n```\n\nReconcile reality with scripts/update-pipeline-state.json (or update the record if the change was intended).\n' "$(cat "$dir.out")")"
  existing="$(gh issue list -R "$repo" --state open --search "$title in:title" --json number --jq '.[0].number' || true)"
  if [[ -n "$existing" ]]; then
    gh issue comment -R "$repo" "$existing" --body "$body" || true
  else
    gh label create -R "$repo" security --color B60205 \
      --description "Automated security/drift alerts" --force >/dev/null 2>&1 || true
    gh issue create -R "$repo" --title "$title" --body "$body" --label security || true
  fi
done
exit "$failed"
