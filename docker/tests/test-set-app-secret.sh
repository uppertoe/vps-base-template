#!/usr/bin/env bash
# Checks for scripts/server/set-app-secret.sh with real encryption, run by
# CI's lint job (beside the other secrets checks) and by hand:
#
#   bash docker/tests/test-set-app-secret.sh
#
# Needs sops and age-keygen. Each case works in a throwaway repo with its own
# age key, and the value must never appear in what the helper prints.
# ok and bad always succeed, so 'test && ok || bad' cannot run both.
# shellcheck disable=SC2015
set -euo pipefail

here="$(cd "$(dirname "$0")/../.." && pwd)"
helper="$here/scripts/server/set-app-secret.sh"
failures=0

ok() { echo "ok: $1"; }
bad() { echo "FAIL: $1"; failures=$((failures + 1)); }

repo="$(mktemp -d)"
trap 'rm -rf "$repo"' EXIT
git -C "$repo" init -q
age-keygen -o "$repo/key.txt" 2>/dev/null
pub="$(sed -n 's/^# public key: //p' "$repo/key.txt")"
printf 'creation_rules:\n  - path_regex: ^secrets/.*\\.sops$\n    age: %s\n' "$pub" > "$repo/.sops.yaml"
export SOPS_AGE_KEY_FILE="$repo/key.txt" SERVER_ROOT="$repo"

run() { # run <stdin> <args...>; prints the helper's combined output
  local input="$1"; shift
  (cd "$repo" && printf '%s' "$input" | bash "$helper" "$@" 2>&1)
}
plain() { (cd "$repo" && sops --decrypt --input-type dotenv --output-type dotenv "$1"); }

secret='tk_firstvalue123'
out="$(run "$secret" submissions NTFY_TOKEN)" || bad "creating a new file exits 0"
[[ "$out" != *"$secret"* ]] && ok "the value is not printed" || bad "the value was printed"
[[ "$(plain secrets/apps/submissions/.env.sops)" == "NTFY_TOKEN=$secret" ]] && ok "a new file holds the setting" || bad "a new file holds the setting"
grep -q "$secret" "$repo/secrets/apps/submissions/.env.sops" && bad "the file on disk is encrypted" || ok "the file on disk is encrypted"

run 'other' submissions PUBLIC_URL >/dev/null
run 'tk_second' submissions NTFY_TOKEN >/dev/null
got="$(plain secrets/apps/submissions/.env.sops)"
[[ "$(grep -c '^NTFY_TOKEN=' <<< "$got")" == 1 && "$got" == *"NTFY_TOKEN=tk_second"* && "$got" == *"PUBLIC_URL=other"* ]] \
  && ok "an existing setting is replaced and the others kept" || bad "an existing setting is replaced and the others kept"

out="$(run 'tk_second' submissions NTFY_TOKEN)" && [[ "$out" == *"nothing changed"* ]] \
  && ok "the same value again changes nothing" || bad "the same value again changes nothing"

run 'pw' --backup submissions RESTIC_PASSWORD >/dev/null
[[ "$(plain secrets/backup/services/submissions.env.sops)" == "RESTIC_PASSWORD=pw" ]] \
  && ok "--backup writes the backup settings file" || bad "--backup writes the backup settings file"

run 'x' submissions lower_case >/dev/null && bad "a lower-case name is refused" || ok "a lower-case name is refused"
run 'x' ../etc KEY >/dev/null && bad "an app name with a path is refused" || ok "an app name with a path is refused"
run '' submissions EMPTY >/dev/null && bad "an empty value is refused" || ok "an empty value is refused"
run $'two\nlines' submissions MULTI >/dev/null && bad "a value over two lines is refused" || ok "a value over two lines is refused"
[[ "$(plain secrets/apps/submissions/.env.sops)" != *MULTI* ]] && ok "a refused value leaves the file alone" || bad "a refused value leaves the file alone"

if ((failures)); then
  echo "$failures check(s) failed"
  exit 1
fi
echo "all set-app-secret checks passed"
