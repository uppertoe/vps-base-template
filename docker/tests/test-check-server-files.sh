#!/usr/bin/env bash
# Tests for scripts/server/check-server-files.sh's Renovate checks, its
# retired backup-mail warning, the gateway key set an app's mount needs, and check-renovate-config.py, against a throwaway server repo whose scaffold is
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
# A new server starts with outbound access enforced; --fix never rewrites an
# existing settings file, so a server set up earlier keeps its own choice.
if grep -qx 'egress_enforced: true' "$srv/.scaffold-server.yml"; then ok "a new server is seeded with egress_enforced: true"
else bad "a new server is seeded with egress_enforced: true"; fi
cp "$srv/.scaffold-server.yml" "$srv/seed.bak"
printf 'gateway_chain: false\n' >"$srv/.scaffold-server.yml"
run --fix >/dev/null 2>&1 || true
if ! grep -q egress_enforced "$srv/.scaffold-server.yml"; then ok "an existing settings file is left as it is"
else bad "an existing settings file is left as it is"; fi
cp "$srv/seed.bak" "$srv/.scaffold-server.yml"; rm -f "$srv/seed.bak"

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
elif grep "still sets" <<<"$out" | grep -q "AWS_ACCESS_KEY_ID"; then bad "the warning names only the retired keys"; echo "$out"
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

# An app that verifies the gateway's signed identity is mounted the gateway's
# signing-keys.pub by the rendered networks.yml. Without the file, the check
# fails and names the gateway and the fix; an empty key set fails too; with
# a key line it passes.
mkdir -p "$srv/.generated/caddy" "$srv/apps/auth-quizbot"
cat > "$srv/.generated/caddy/networks.yml" <<'EOF'
services:
  caddy:
    networks:
      - quizbot_proxy
  quizbot:
    networks:
      - quizbot_proxy
    volumes:
      - type: bind
        source: ../../apps/auth-quizbot/signing-keys.pub
        target: /etc/vps-auth/signing-keys.pub
        read_only: true
        bind:
          create_host_path: false
networks:
  quizbot_proxy: {}
EOF
if out="$(run 2>&1)"; then bad "a missing gateway key set fails"
elif grep -qF "missing: apps/auth-quizbot/signing-keys.pub. apps/quizbot verifies the signed identity of the gateway apps/auth-quizbot" <<<"$out" \
     && grep -qF "does not write a gateway's key set" <<<"$out"; then ok "a missing gateway key set fails, naming the app, the gateway and the fix"
else bad "a missing gateway key set fails, naming the app, the gateway and the fix"; echo "$out"; fi
printf '# no key yet\n\n' > "$srv/apps/auth-quizbot/signing-keys.pub"
if out="$(run 2>&1)"; then bad "an empty gateway key set fails"
elif grep -qF "empty: apps/auth-quizbot/signing-keys.pub lists no key" <<<"$out"; then ok "an empty gateway key set fails"
else bad "an empty gateway key set fails"; echo "$out"; fi
printf '# the gateway key\nkid1 AAAA\n' > "$srv/apps/auth-quizbot/signing-keys.pub"
expect_pass "a gateway key set with a key line passes" run
rm -rf "$srv/.generated" "$srv/apps"

# The workflow callers name the scaffold repository in the server's
# .gitmodules, in each URL form the release tree accepts, and the scaffold's
# home when .gitmodules names no GitHub repository.
commit="$(git -C "$srv/scaffold" rev-parse HEAD)"
caller="$srv/.github/workflows/ci.yml"
if grep -qF "uses: uppertoe/vps-base-template/.github/workflows/server-ci.yml@$commit" "$caller"; then
  ok "without a GitHub URL in .gitmodules, the callers name the scaffold's home"
else bad "without a GitHub URL in .gitmodules, the callers name the scaffold's home"; grep uses: "$caller"; fi
for url in https://github.com/backbar-dev/machine.git git@github.com:backbar-dev/machine.git \
           ssh://git@github.com/backbar-dev/machine https://github.com/backbar-dev/machine; do
  printf '[submodule "scaffold"]\n\tpath = scaffold\n\turl = %s\n' "$url" > "$srv/.gitmodules"
  if out="$(run 2>&1)"; then bad "a caller naming the old owner is drift once .gitmodules names another ($url)"
  elif grep -qF "differs: .github/workflows/ci.yml (it does not name backbar-dev/machine" <<<"$out"; then
    ok "a caller naming the old owner is drift, with the reason ($url)"
  else bad "a caller naming the old owner is drift, with the reason ($url)"; echo "$out"; fi
  run --fix >/dev/null
  if grep -qF "uses: backbar-dev/machine/.github/workflows/server-ci.yml@$commit" "$caller" \
     && ! grep -rqF "uppertoe/vps-base-template" "$srv/.github/workflows"; then
    expect_pass "--fix names the .gitmodules repository in every caller, and the check then passes ($url)" run
  else bad "--fix names the .gitmodules repository in every caller ($url)"; grep -r uses: "$srv/.github/workflows"; fi
  printf '[submodule "scaffold"]\n\tpath = scaffold\n\turl = git@github.com:uppertoe/vps-base-template.git\n' > "$srv/.gitmodules"
  run --fix >/dev/null
done
if grep -qF "uses: uppertoe/vps-base-template/.github/workflows/server-ci.yml@$commit" "$caller"; then
  expect_pass "moving .gitmodules back renders the old owner again, and the check passes" run
else bad "moving .gitmodules back renders the old owner again"; fi
rm -f "$srv/.gitmodules"; run --fix >/dev/null
# The handover check: a server without vault.yaml is warned and passes; an
# app secret that no declaration accounts for is a warning; a credential's
# value in accounts.yaml fails, and the value is never printed.
if out="$(run 2>&1)" && grep -qF "warning: no-vault-file" <<<"$out"; then ok "a server without vault.yaml is warned and passes"
else bad "a server without vault.yaml is warned and passes"; echo "$out"; fi
mkdir -p "$srv/secrets/apps/demo" "$srv/apps/demo"
printf 'API_TOKEN=ENC[AES256_GCM,data:x]\nsops_version=3.9.0\n' > "$srv/secrets/apps/demo/.env.sops"
if out="$(run 2>&1)" && grep -qF "warning: undeclared-secret: secrets/apps/demo/.env.sops sets API_TOKEN" <<<"$out"; then
  ok "an undeclared app secret is a warning and the check passes"
else bad "an undeclared app secret is a warning and the check passes"; echo "$out"; fi
fake_key="ghp_$(printf 'a%.0s' {1..36})"
printf '%s\n' 'accounts:' '  - provider: Example' '    purpose: A test' '    settings: [API_TOKEN]' \
  '    owner: organisation' '    paid_by: free' '    vault: Backbar - Example' "    notes: $fake_key" \
  > "$srv/apps/demo/accounts.yaml"
if out="$(run 2>&1)"; then bad "a credential in accounts.yaml fails"
elif grep -qF "handover: apps/demo/accounts.yaml.accounts[0].notes looks like a GitHub token" <<<"$out" && ! grep -qF "$fake_key" <<<"$out"; then
  ok "a credential in accounts.yaml fails, without printing it"
else bad "a credential in accounts.yaml fails, without printing it"; echo "$out"; fi
rm -rf "$srv/apps" "$srv/secrets"

# The app declaration settings are exact booleans, as the others are.
if grep -q '^declarations_enforced: false$' "$srv/.scaffold-server.yml" && grep -q '^image_signing_enforced: false$' "$srv/.scaffold-server.yml"; then
  ok "the seeded settings carry the declaration switches, off"
else bad "the seeded settings carry the declaration switches, off"; fi
sed -i.bak 's/^declarations_enforced: false$/declarations_enforced: yes/' "$srv/.scaffold-server.yml"
if out="$(run 2>&1)"; then bad "declarations_enforced refuses a value other than true or false"
elif grep -q "'declarations_enforced' must be exactly true or false" <<<"$out"; then ok "declarations_enforced refuses a value other than true or false"
else bad "declarations_enforced refuses a value other than true or false"; echo "$out"; fi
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

# The workflows the scaffold retired (the private-repo image scan, the weekly
# digest check and the quarterly reminder) leave a server on its next sync.
mkdir -p "$srv/.github/workflows"
for w in container-security digest-freshness maintenance-day; do printf 'name: x\n' > "$srv/.github/workflows/$w.yml"; done
out="$(run 2>&1 || true)"
for w in container-security digest-freshness maintenance-day; do
  if grep -qF "retired: .github/workflows/$w.yml" <<<"$out"; then ok "a server still carrying $w.yml is told it is retired"
  else bad "a server still carrying $w.yml is told it is retired"; echo "$out"; fi
done
run --fix >/dev/null 2>&1 || true
for w in container-security digest-freshness maintenance-day; do
  if [[ ! -e "$srv/.github/workflows/$w.yml" ]]; then ok "--fix removes the retired $w.yml"; else bad "--fix removes the retired $w.yml"; fi
done

# The scaffold's own Renovate config holds to the digest rule.
expect_pass "the scaffold's renovate.json5 passes" python3 "$REPO/scripts/server/check-renovate-config.py" "$REPO/renovate.json5"

(( fails == 0 )) || { echo "$fails failure(s)"; exit 1; }
echo "all check-server-files tests passed"
