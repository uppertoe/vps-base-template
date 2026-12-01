#!/usr/bin/env bash
# Tests for scripts/server/check-card-roles.sh: a card role may not take over
# paths that an ordinary role other than user decided at the base, however
# the change is dressed (flip, rename, move under an existing card role, move
# between gateways); new card roles warn; user sections and removals pass.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
checker="$here/../../scripts/server/check-card-roles.sh"
work="$(mktemp -d)"; trap 'rm -rf "$work"' EXIT
failures=0
fail() { echo "FAIL: $*" >&2; failures=$((failures + 1)); }
pass() { echo "ok: $*"; }
g() { git -C "$work" -c user.email=t@example.org -c user.name=t "$@"; }
run() { SERVER_ROOT="$work" bash "$checker" "$base" > "$work/out" 2>&1; }
main="$work/.generated/caddy/app-roles.tsv"
second="$work/.generated/caddy/two/app-roles.tsv"
T=$'\t'
# The base: app has user, admin (/admin/*) and the card role emergency (/c/*).
reset() {
  g reset -q --hard
  g clean -qfd
}
expect_pass() { if run; then pass "$1"; else fail "$1 was refused"; cat "$work/out" >&2; fi; reset; }
expect_warn() { if run && grep -q "$2" "$work/out"; then pass "$1"; else fail "$1"; cat "$work/out" >&2; fi; reset; }
expect_refused() { if ! run && grep -q "$2" "$work/out"; then pass "$1"; else fail "$1 was not refused"; cat "$work/out" >&2; fi; reset; }

git init -q "$work"
mkdir -p "$work/.generated/caddy"
cat > "$main" <<EOF
app${T}user${T}User${T}h
app${T}admin${T}Administrator${T}h
app${T}emergency${T}Emergency${T}h
@path${T}app${T}/admin/*${T}admin
@path${T}app${T}/c/*${T}emergency
@path${T}app${T}/notes /notes/*${T}user
@path${T}app${T}*${T}user
@card-role${T}app${T}emergency
EOF
g add -A; g commit -qm base; base="$(g rev-parse HEAD)"

expect_pass "no change passes"

printf '@card-role\tapp\tadmin\n' >> "$main"
expect_refused "flipping admin into a card role is refused" 'path /admin/\* is now decided by card role admin'

sed -i.bak "s|^@path${T}app${T}/admin/\*${T}admin\$|@path${T}app${T}/admin/*${T}emergency|" "$main"; rm -f "$main.bak"
expect_refused "moving /admin/* under the existing card role is refused" 'private to /admin/\* (admin)'

sed -i.bak "s|${T}admin${T}Administrator|${T}staffadmin${T}Staff|; s|^@path${T}app${T}/admin/\*${T}admin\$|@path${T}app${T}/admin/*${T}staffadmin|" "$main"; rm -f "$main.bak"
printf '@card-role\tapp\tstaffadmin\n' >> "$main"
expect_refused "renaming admin to a new card role is refused" 'decided by card role staffadmin'

sed -i.bak "s|^@path${T}app${T}/admin/\*${T}admin\$|@path${T}app${T}/admin/users${T}emergency|" "$main"; rm -f "$main.bak"
expect_refused "a new path under an admin section, given to a card role, is refused" 'path /admin/users is now decided by card role emergency'

mkdir -p "$work/.generated/caddy/two"; git -C "$work" mv -k .generated/caddy/app-roles.tsv .generated/caddy/two/app-roles.tsv
printf '@card-role\tapp\tadmin\n' >> "$second"
expect_refused "moving the app to another gateway and flipping admin is refused" 'path /admin/\* is now decided by card role admin'

sed -i.bak "s|^@path${T}app${T}/notes /notes/\*${T}user\$|@path${T}app${T}/notes /notes/*${T}emergency|" "$main"; rm -f "$main.bak"
expect_pass "a user section moving to a card role passes"

printf 'app\tdrills\tDrills\th\n@path\tapp\t/drills/*\tdrills\n@card-role\tapp\tdrills\n' >> "$main"
expect_warn "a new card role on new paths warns with its paths" 'gains the card role drills, which decides /drills/\*'

sed -i.bak "/^@card-role${T}app${T}emergency\$/d" "$main"; rm -f "$main.bak"
expect_pass "removing a card role passes"

if (( failures )); then echo "$failures check(s) failed" >&2; exit 1; fi
echo "all check-card-roles checks passed"
