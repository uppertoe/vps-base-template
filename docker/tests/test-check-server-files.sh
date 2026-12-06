#!/usr/bin/env bash
# Tests for scripts/server/check-server-files.sh's Renovate checks, its
# retired backup-mail warning, and check-renovate-config.py, against a throwaway server repo whose scaffold is
# a git copy of this checkout's server-files and scripts.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
fails=0
ok() { echo "ok   $*"; }
bad() { echo "FAIL $*"; fails=$((fails + 1)); }
# expect_pass LABEL CMD...: the command must succeed.
expect_pass() { local label="$1"; shift; if "$@" >/dev/null 2>&1; then ok "$label"; else bad "$label"; fi; }

srv="$TMP/server"
mkdir -p "$srv/scaffold/scripts"
cp -R "$REPO/server-files" "$srv/scaffold/server-files"
cp -R "$REPO/scripts/server" "$srv/scaffold/scripts/server"
git -C "$srv/scaffold" init -q
git -C "$srv/scaffold" -c user.name=t -c user.email=t@example.invalid add -A
git -C "$srv/scaffold" -c user.name=t -c user.email=t@example.invalid commit -q -m scaffold
git -C "$srv" init -q
run() { SERVER_ROOT="$srv" bash "$srv/scaffold/scripts/server/check-server-files.sh" "$@"; }
run --fix >/dev/null
expect_pass "a freshly fixed server repo passes" run

managed_with_actions() {
  awk '$1 ~ /^(exact|ref)$/ && $2 ~ /^\.github\/workflows\// {print $2}' "$REPO/server-files/MANIFEST" |
    while read -r p; do if grep -qE '^[[:space:]]*-?[[:space:]]*uses:' "$REPO/server-files/$p"; then echo "$p"; fi; done
}

# A complete ignorePaths list passes.
{
  echo '{'
  echo '  // comment with a URL: https://docs.renovatebot.com/'
  echo '  "ignorePaths": ['
  managed_with_actions | sed 's/.*/    "&",/'
  echo '  ],'
  echo '  "packageRules": [ { "matchUpdateTypes": ["major"], "minimumReleaseAge": "7 days" }, ],'
  echo '}'
} > "$srv/renovate.json5"
if out="$(run 2>&1)"; then ok "a complete ignorePaths list passes"; else bad "a complete ignorePaths list passes"; echo "$out"; fi

# A missing managed workflow is named, with the fix.
first="$(managed_with_actions | sed -n 1p)"
grep -vF "\"$first\"" "$srv/renovate.json5" > "$srv/r.tmp" && mv "$srv/r.tmp" "$srv/renovate.json5"
if out="$(run 2>&1)"; then bad "a managed workflow missing from ignorePaths fails"
elif grep -qF "ignorePaths does not list \"$first\"" <<<"$out"; then ok "a managed workflow missing from ignorePaths fails, naming it"
else bad "the failure names the missing workflow"; echo "$out"; fi

# A glob covering the workflows passes.
printf '{ "ignorePaths": [".github/workflows/**"] }\n' > "$srv/renovate.json5"
expect_pass "a glob over .github/workflows passes" run

# minimumReleaseAge on a digest rule fails, unless timestamp-optional.
cat > "$srv/renovate.json5" <<'EOF'
{
  "ignorePaths": [".github/workflows/**"],
  "packageRules": [
    { "description": "digests", "matchUpdateTypes": ["digest", "pinDigest"], "minimumReleaseAge": "3 days", },
  ],
}
EOF
if out="$(run 2>&1)"; then bad "minimumReleaseAge on a digest rule fails"
elif grep -q "minimumReleaseAge \"3 days\"" <<<"$out"; then ok "minimumReleaseAge on a digest rule fails"
else bad "the failure names the rule"; echo "$out"; fi
sed -i.bak 's/^{$/{ "minimumReleaseAgeBehaviour": "timestamp-optional",/' "$srv/renovate.json5"
expect_pass "timestamp-optional allows an age on digest rules" run

# "0 days" on a digest rule is not an age requirement.
printf '{ "ignorePaths": [".github/workflows/**"], "packageRules": [ { "matchUpdateTypes": ["digest"], "minimumReleaseAge": "0 days" } ] }\n' > "$srv/renovate.json5"
expect_pass "\"0 days\" on a digest rule passes" run

# A config that does not parse fails with a message, not a traceback.
printf '{ "ignorePaths": [ \n' > "$srv/renovate.json5"
if out="$(run 2>&1)"; then bad "an unparseable config fails"
elif grep -q "could not be read as JSON5" <<<"$out" && ! grep -q Traceback <<<"$out"; then ok "an unparseable config fails with a message"
else bad "an unparseable config fails with a message"; echo "$out"; fi

# .scaffold-server.yml's first_party_owners: owner names only.
rm -f "$srv/renovate.json5"
cp "$srv/.scaffold-server.yml" "$srv/cfg.bak"
printf 'first_party_owners: example-org other-org\n' >> "$srv/.scaffold-server.yml"
expect_pass "first_party_owners accepts owner names separated by spaces" run
cp "$srv/cfg.bak" "$srv/.scaffold-server.yml"
printf 'first_party_owners: example-org/app\n' >> "$srv/.scaffold-server.yml"
if out="$(run 2>&1)"; then bad "first_party_owners refuses an image path"
elif grep -q "not a GitHub owner name" <<<"$out"; then ok "first_party_owners refuses an image path"
else bad "first_party_owners refuses an image path"; echo "$out"; fi
cp "$srv/cfg.bak" "$srv/.scaffold-server.yml"

# A backup set that still names ALERT_EMAIL or an SMTP_ key is warned about,
# by key name only, and the check still passes. The values stand in for SOPS
# ciphertext and must never be printed.
mkdir -p "$srv/secrets/backup"
cat > "$srv/secrets/backup/config.env.sops" <<'EOF'
AWS_ACCESS_KEY_ID=ENC[AES256_GCM,data:aaaa,type:str]
ALERT_EMAIL=ENC[AES256_GCM,data:alertcipher,type:str]
SMTP_HOST=ENC[AES256_GCM,data:hostcipher,type:str]
SMTP_PASSWORD=ENC[AES256_GCM,data:passwordcipher,type:str]
sops_version=3.9.0
EOF
if ! out="$(run 2>&1)"; then bad "retired backup mail keys warn without failing"; echo "$out"
elif ! grep -q "warning: secrets/backup/config.env.sops still sets ALERT_EMAIL SMTP_HOST SMTP_PASSWORD\." <<<"$out"; then
  bad "the warning names each retired key"; echo "$out"
elif grep -qE "cipher|ENC\[" <<<"$out"; then bad "the warning prints no value"; echo "$out"
elif grep -q "AWS_ACCESS_KEY_ID" <<<"$out"; then bad "the warning names only the retired keys"; echo "$out"
else ok "retired backup mail keys are named in a warning, without values, and the check passes"; fi

# A backup set without them, and one that only mentions them in a comment
# or a longer name, is not warned about.
cat > "$srv/secrets/backup/config.env.sops" <<'EOF'
AWS_ACCESS_KEY_ID=ENC[AES256_GCM,data:aaaa,type:str]
#ENC[AES256_GCM,data:commentcipher,type:str]
NOT_SMTP_HOST=ENC[AES256_GCM,data:bbbb,type:str]
EOF
if out="$(run 2>&1)" && ! grep -q "warning: secrets/backup" <<<"$out"; then ok "a backup set without the retired keys is not warned about"
else bad "a backup set without the retired keys is not warned about"; echo "$out"; fi
rm -rf "$srv/secrets"

# The app declaration settings are exact booleans, as the others are.
if grep -q '^egress_enforced: false$' "$srv/.scaffold-server.yml" && grep -q '^image_signing_enforced: false$' "$srv/.scaffold-server.yml"; then
  ok "the seeded settings carry the declaration switches, off"
else bad "the seeded settings carry the declaration switches, off"; fi
sed -i.bak 's/^egress_enforced: false$/egress_enforced: yes/' "$srv/.scaffold-server.yml"
if out="$(run 2>&1)"; then bad "egress_enforced refuses a value other than true or false"
elif grep -q "'egress_enforced' must be exactly true or false" <<<"$out"; then ok "egress_enforced refuses a value other than true or false"
else bad "egress_enforced refuses a value other than true or false"; echo "$out"; fi
cp "$srv/cfg.bak" "$srv/.scaffold-server.yml"

# A scaffold-data or scaffold-egress marker the declaration check cannot read
# fails the check, naming the file and line; a well-formed one passes.
mkdir -p "$srv/apps/notes"
printf 'services:\n  notes:\n    image: ghcr.io/example-org/notes@sha256:%s\n' "$(printf 'a%.0s' $(seq 64))" > "$srv/apps/notes/docker-compose.yml"
printf '# scaffold-data: personal -- notes about rosters\n# scaffold-egress: api.example.org -- lookups\n' > "$srv/apps/notes/notes.caddy"
expect_pass "well-formed scaffold-data and scaffold-egress markers pass" run
printf '# scaffold-data: secret -- no\n' > "$srv/apps/notes/notes.caddy"
if out="$(run 2>&1)"; then bad "a malformed scaffold-data marker fails"
elif grep -q "apps/notes/notes.caddy:1" <<<"$out"; then ok "a malformed scaffold-data marker fails, naming the line"
else bad "a malformed scaffold-data marker fails, naming the line"; echo "$out"; fi
rm -rf "$srv/apps"

# The scaffold's own Renovate config holds to the digest rule.
expect_pass "the scaffold's renovate.json5 passes" python3 "$REPO/scripts/server/check-renovate-config.py" "$REPO/renovate.json5"

(( fails == 0 )) || { echo "$fails failure(s)"; exit 1; }
echo "all check-server-files tests passed"
