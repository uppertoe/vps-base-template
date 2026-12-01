#!/usr/bin/env bash
# check-card-roles.sh -- compare break-glass card roles with a base commit.
#
# A card role opens the paths it guards to every ordinary role of its app
# (docs/07). One snippet cannot show whether those paths were private a
# moment ago: "admin" guarding /admin/* looks just like "emergency" guarding
# /c/*. History can, and what matters is who decides each path, not what a
# role is called. This compares every gateway's app-roles manifest
# (.generated/caddy/app-roles.tsv and .generated/caddy/*/app-roles.tsv), all
# taken together per app so that moving an app between gateways changes
# nothing, at the base commit and in the working tree:
#
#   - a path that a card role decides now, which at the base was decided by
#     an ordinary role other than user (or lies under or over such a path),
#     is refused: those pages would open to every ordinary role. This covers
#     flipping a role, renaming one, and moving a section under an existing
#     card role. A section that user decided may move to a card role, since
#     every ordinary role still reaches it;
#   - a card role new in this change is reported, with its paths, for a
#     reviewer;
#   - a card role removed is fine: cards holding it then open nothing.
#
#   bash scripts/check-card-roles.sh <base-commit>
#
# Prints "::error" and "::warning" lines for GitHub Actions; exits 1 on a
# refused change. Server CI runs it on pull requests; a direct push to main
# skips it, so server repos should take changes through pull requests.
set -euo pipefail

ROOT_DIR="${SERVER_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)}"
cd "$ROOT_DIR"
base="${1:?usage: check-card-roles.sh <base-commit>}"

manifests_at_base() {
  git ls-tree -r --name-only "$base" -- .generated/caddy 2>/dev/null \
    | grep -E '^\.generated/caddy/([^/]+/)?app-roles\.tsv$' \
    | while IFS= read -r f; do git show "$base:$f"; echo; done
}
manifests_now() {
  shopt -s nullglob
  local f
  for f in .generated/caddy/app-roles.tsv .generated/caddy/*/app-roles.tsv; do cat "$f"; echo; done
}

base_text="$(manifests_at_base)"
head_text="$(manifests_now)"

BASE_TEXT="$base_text" HEAD_TEXT="$head_text" python3 -I - <<'PY'
import os, sys

def parse(text):
    """Per app: ordinary roles declared, card roles, and (pattern, role) decisions."""
    declared, cards, paths = {}, {}, {}
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        f = line.split("\t")
        if f[0] == "@card-role" and len(f) == 3:
            cards.setdefault(f[1], set()).add(f[2])
        elif f[0] == "@path" and len(f) == 4:
            for p in f[2].split(" "):
                if p:
                    paths.setdefault(f[1], []).append((p, f[3]))
        elif not f[0].startswith("@") and len(f) >= 2:
            declared.setdefault(f[0], set()).add(f[1])
    return declared, cards, paths

def overlap(a, b):
    """Whether two manifest patterns can match a common path (as the renderer
    and the gateway read them): "*" matches everything; a trailing * is a
    prefix; otherwise exact. Case is ignored, as Caddy's path matcher does."""
    if a == "*" or b == "*":
        return True
    a, b = a.lower(), b.lower()
    pa = a[:-1] if a.endswith("*") else None
    pb = b[:-1] if b.endswith("*") else None
    if pa is None and pb is None:
        return a == b
    if pa is None:
        return a.startswith(pb)
    if pb is None:
        return b.startswith(pa)
    return pa.startswith(pb) or pb.startswith(pa)

_, base_cards, base_paths = parse(os.environ["BASE_TEXT"])
_, head_cards, head_paths = parse(os.environ["HEAD_TEXT"])

refused = False
for app, decided in sorted(head_paths.items()):
    cards = head_cards.get(app, set())
    if not cards:
        continue
    private = [(p, r) for (p, r) in base_paths.get(app, [])
               if r != "user" and r not in base_cards.get(app, set())]
    for pattern, role in decided:
        if role not in cards:
            continue
        hits = sorted({f"{p} ({r})" for (p, r) in private if overlap(pattern, p)})
        if hits:
            refused = True
            print(f"::error title=Private pages opened to every role::app {app}: path {pattern} "
                  f"is now decided by card role {role}, but at the base it was private to "
                  f"{', '.join(hits)}. A card role opens its paths to every ordinary role of the "
                  f"app. Keep those pages under their role, and give the card its own pages.")
    for role in sorted(cards - base_cards.get(app, set())):
        mine = sorted({p for (p, r) in decided if r == role}) or ["(no paths yet)"]
        print(f"::warning title=Card role added::app {app} gains the card role {role}, which "
              f"decides {' '.join(mine)}. Every path it guards becomes readable by everyone who "
              f"holds any ordinary role in {app}, User included, as well as by its cards. Check "
              f"that each is a page a break-glass card should reach.")
if refused:
    sys.exit(1)
PY
echo "Card roles checked against ${base:0:12}."
