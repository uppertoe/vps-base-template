#!/usr/bin/env bash
# check-card-roles.sh -- compare break-glass card roles with a base commit.
#
# A card role opens the paths it guards to every ordinary role of its app
# (docs/07). One snippet cannot show whether a card role was always one or
# was an ordinary role a moment ago: "admin" guarding /admin/* looks just like
# "emergency" guarding /c/*. History can. This compares every gateway's
# app-roles manifest (.generated/caddy/app-roles.tsv and
# .generated/caddy/*/app-roles.tsv) at the base commit with the working tree:
#
#   - a role that the base declared as an ordinary role and is now a card
#     role is refused: give the card role a new name instead;
#   - a card role new in this change is reported, for a reviewer;
#   - a card role removed is fine: cards holding it then open nothing.
#
#   bash scripts/check-card-roles.sh <base-commit>
#
# Prints "::error" and "::warning" lines for GitHub Actions; exits 1 on a
# refused change.
set -euo pipefail

ROOT_DIR="${SERVER_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)}"
cd "$ROOT_DIR"
base="${1:?usage: check-card-roles.sh <base-commit>}"

# "app<TAB>role<TAB>kind" for each role in a manifest, kind being card or
# ordinary. Role lines are app, role, label, hosts; @card-role lines name the
# card roles among them.
roles() {
  awk -F'\t' '
    /^#/ || NF == 0 { next }
    $1 == "@card-role" && NF == 3 { card[$2 "\t" $3] = 1; next }
    $1 ~ /^@/ { next }
    NF >= 2 { decl[$1 "\t" $2] = 1 }
    END {
      for (k in decl) { print k "\t" ((k in card) ? "card" : "ordinary") }
      for (k in card) { if (!(k in decl)) { print k "\tcard" } }
    }
  '
}

shopt -s nullglob
files=(.generated/caddy/app-roles.tsv .generated/caddy/*/app-roles.tsv)
refused=0
for f in "${files[@]}"; do
  head_roles="$(roles < "$f" | sort -u)"
  base_roles="$(git show "$base:$f" 2>/dev/null | roles | sort -u || true)"
  while IFS=$'\t' read -r app role kind; do
    [[ "$kind" == card ]] || continue
    was="$(awk -F'\t' -v a="$app" -v r="$role" '$1 == a && $2 == r { print $3 }' <<<"$base_roles")"
    if [[ "$was" == ordinary ]]; then
      echo "::error title=Card role from an ordinary role::$f: role ${role} of app ${app} was an ordinary role and is now a card role, which would open its pages to every ordinary role and leave its holders' assignments granting nothing. Declare a new role name for the card pages instead."
      refused=1
    elif [[ -z "$was" ]]; then
      echo "::warning title=Card role added::$f: app ${app} gains the card role ${role}. Every path it guards becomes readable by everyone who holds any ordinary role in ${app}, User included, as well as by its cards. Check that each is a page a break-glass card should reach, and that no section moved to it from a role that was meant to keep it private."
    fi
  done <<<"$head_roles"
done
if (( refused )); then exit 1; fi
echo "Card roles checked against ${base:0:12}."
