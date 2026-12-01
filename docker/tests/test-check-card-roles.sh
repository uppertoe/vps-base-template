#!/usr/bin/env bash
# Tests for scripts/server/check-card-roles.sh: a role that was ordinary at
# the base must not become a card role; new and removed card roles pass.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
checker="$here/../../scripts/server/check-card-roles.sh"
work="$(mktemp -d)"; trap 'rm -rf "$work"' EXIT
failures=0
fail() { echo "FAIL: $*" >&2; failures=$((failures + 1)); }
pass() { echo "ok: $*"; }
g() { git -C "$work" -c user.email=t@example.org -c user.name=t "$@"; }
run() { SERVER_ROOT="$work" bash "$checker" "$1" > "$work/out" 2>&1; }

git init -q "$work"
mkdir -p "$work/.generated/caddy/auth-two"
printf 'app\tuser\tUser\th\napp\tadmin\tAdministrator\th\n@path\tapp\t/admin/*\tadmin\n' > "$work/.generated/caddy/app-roles.tsv"
printf 'two\tuser\tUser\th\n' > "$work/.generated/caddy/auth-two/app-roles.tsv"
g add -A; g commit -qm base; base="$(g rev-parse HEAD)"

if run "$base"; then pass "no change passes"; else fail "no change was refused"; cat "$work/out" >&2; fi

printf 'app\temergency\tEmergency\th\n@card-role\tapp\temergency\n' >> "$work/.generated/caddy/app-roles.tsv"
if run "$base" && grep -q 'gains the card role emergency' "$work/out"; then pass "a new card role passes with a warning"; else fail "a new card role"; cat "$work/out" >&2; fi

printf '@card-role\tapp\tadmin\n' >> "$work/.generated/caddy/app-roles.tsv"
if ! run "$base" && grep -q 'role admin of app app was an ordinary role' "$work/out"; then pass "an ordinary role turned card role is refused"; else fail "the admin flip was not refused"; cat "$work/out" >&2; fi

g checkout -q -- .
printf 'two\temergency\tE\th\n@card-role\ttwo\temergency\n' >> "$work/.generated/caddy/auth-two/app-roles.tsv"
if run "$base" && grep -q 'auth-two/app-roles.tsv: app two gains the card role emergency' "$work/out"; then pass "a second gateway's manifest is read"; else fail "a second gateway's manifest"; cat "$work/out" >&2; fi

g commit -qam card; base2="$(g rev-parse HEAD)"
printf 'two\tuser\tUser\th\n' > "$work/.generated/caddy/auth-two/app-roles.tsv"
if run "$base2"; then pass "removing a card role passes"; else fail "removing a card role was refused"; cat "$work/out" >&2; fi

if (( failures )); then echo "$failures check(s) failed" >&2; exit 1; fi
echo "all check-card-roles checks passed"
