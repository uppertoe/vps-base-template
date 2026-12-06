#!/usr/bin/env bash
# Checks for provision.sh's preflight and --dry-run, run by CI's lint job and
# by hand:
#
#   bash docker/tests/test-provision-preflight.sh
#
# A throwaway server repo with stub ssh, ansible and git signing settings: no
# network and no server. --dry-run must report every failed gate at once and
# still preview every stage; the ssh alias check must notice a missing entry;
# the DNS check must refuse a host that answers with another address; a
# dead-man URL on an IP address is recognised; restore.sh reads only the SOPS
# recovery set and refuses a retired bundle. Needs sops and age-keygen.
# ok and bad always succeed, so 'test && ok || bad' cannot run both.
# shellcheck disable=SC2015
set -euo pipefail

here="$(cd "$(dirname "$0")/../.." && pwd)"
failures=0
# Named apart from the library's ok/warn, which this test sources below.
ok_() { echo "ok: $1"; }
bad() { echo "FAIL: $1"; failures=$((failures + 1)); }

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
repo="$work/server" stubs="$work/bin"
mkdir -p "$repo/scripts" "$repo/ansible" "$repo/.generated/caddy" "$stubs"
ln -s "$here" "$repo/scaffold"
: > "$repo/docker-compose.yml"
printf '[servers]\nclinic ansible_host=192.0.2.10\n\n[servers:vars]\nansible_user=deploy\n' > "$repo/ansible/hosts"
git -C "$repo" init -q
git -C "$repo" config commit.gpgsign false

# ssh: "-G <alias>" prints the config ssh would use; a known alias maps to the
# inventory address, anything else to itself (as real ssh does). Every
# connection fails, as to a box that does not exist yet.
cat > "$stubs/ssh" <<'EOF'
#!/usr/bin/env bash
if [[ "$1" == -G ]]; then
  case "$2" in clinic) echo "hostname 192.0.2.10" ;; *) echo "hostname $2" ;; esac
  exit 0
fi
exit 255
EOF
for c in ansible-playbook ansible-galaxy scp; do printf '#!/usr/bin/env bash\nexit 0\n' > "$stubs/$c"; done
chmod +x "$stubs"/*
export PATH="$stubs:$PATH" SERVER_ROOT="$repo"

# --- --dry-run with nothing set up: every gate listed, every stage previewed
rc=0
out="$(cd "$repo" && bash "$here/scripts/server/provision.sh" --dry-run clinic 2>&1)" || rc=$?
[[ $rc -eq 1 ]] && ok_ "--dry-run with failed gates exits 1" || bad "--dry-run with failed gates exits 1 (got $rc)"
for gate in "no git 'origin' remote" "not signed with an SSH key" "no .sops.yaml" "secrets/.env.sops has no DOMAIN" \
            "provision_data_class" "notify_deadman_url is unset" "log_export_s3_uri is unset"; do
  [[ "$out" == *"$gate"* ]] && ok_ "--dry-run reports: $gate" || bad "--dry-run reports: $gate"
done
[[ "$out" == *"11/11 Verify"* && "$out" == *"would run: scripts/post-provision-smoke-test.sh"* ]] \
  && ok_ "--dry-run previews every stage past the gates" || bad "--dry-run previews every stage past the gates"
[[ "$out" == *"Dry run:"*"gate(s) would stop a real run"* ]] && ok_ "--dry-run ends with the list of gates" || bad "--dry-run ends with the list of gates"

# --- a real run stops at the gates and lists them all
rc=0
out="$(cd "$repo" && bash "$here/scripts/server/provision.sh" clinic 2>&1)" || rc=$?
[[ $rc -eq 1 && "$out" == *"7 gate(s) failed"* && "$out" != *"1/11 Bootstrap"* ]] \
  && ok_ "a real run stops before bootstrap and counts every failed gate" || bad "a real run stops before bootstrap and counts every failed gate (rc $rc)"

# --- the ssh alias check: ssh -G answers for any name
rc=0
out="$(cd "$repo" && bash "$here/scripts/server/provision.sh" --dry-run nosuchalias 2>&1)" || rc=$?
[[ "$out" == *"has no entry for 'nosuchalias'"* ]] && ok_ "a missing ~/.ssh/config entry is reported" || bad "a missing ~/.ssh/config entry is reported"
[[ "$out" != *"has no entry for 'clinic'"* ]] || bad "a configured alias is not reported missing"

# --- setup.sh: the same checks as a checklist, and the signing helper
rc=0
out="$(cd "$repo" && bash "$here/scripts/server/setup.sh" 2>&1 </dev/null)" || rc=$?
[[ $rc -eq 3 && "$out" == *"step(s) pending. Next:"* ]] && ok_ "setup.sh reports pending steps and names the next" || bad "setup.sh reports pending steps and names the next (rc $rc)"
[[ "$out" == *"To do (a person"* ]] && ok_ "setup.sh marks the human checkpoints" || bad "setup.sh marks the human checkpoints"
rc=0
out="$(cd "$repo" && bash "$here/scripts/server/setup.sh" signing 2>&1 </dev/null)" || rc=$?
[[ $rc -ne 0 && "$out" == *"a person at a terminal"* ]] && ok_ "setup.sh signing refuses to run without a person at the terminal" || bad "setup.sh signing refuses to run without a person at the terminal"
[[ "$(git -C "$repo" config --get commit.gpgsign)" == false ]] && ok_ "a refused signing run changes no git settings" || bad "a refused signing run changes no git settings"

# --- restore.sh: the SOPS recovery set is the only source
rc=0
out="$(cd "$repo" && bash "$here/scripts/server/restore.sh" --dry-run 192.0.2.20 2>&1)" || rc=$?
[[ $rc -ne 0 && "$out" == *"needs ansible/inventory.yml"* ]] && ok_ "restore.sh refuses a repo with no recovery set" || bad "restore.sh refuses a repo with no recovery set (rc $rc): $out"
rc=0
out="$(cd "$repo" && bash "$here/scripts/server/restore.sh" --dry-run old-bundle.tar.gz.enc 192.0.2.20 2>&1)" || rc=$?
[[ $rc -ne 0 && "$out" == *"recovery bundle"* && "$out" != *"passphrase"* ]] && ok_ "restore.sh refuses a bundle argument and says the bundle is retired" || bad "restore.sh refuses a bundle argument (rc $rc): $out"
rc=0
out="$(cd "$repo" && bash "$here/scripts/server/restore.sh" --list old-bundle.tar.gz.enc 2>&1)" || rc=$?
[[ $rc -ne 0 && "$out" == *"retired"* ]] && ok_ "restore.sh --list says the bundle is retired" || bad "restore.sh --list says the bundle is retired (rc $rc): $out"
cp "$here/ansible/inventory/inventory.example.yml" "$repo/ansible/inventory.yml"
: > "$work/age-key.txt"
for args in "--dry-run --from-sops 192.0.2.20" "--dry-run 192.0.2.20"; do
  rc=0
  # shellcheck disable=SC2086  # the arguments are split on purpose
  out="$(cd "$repo" && SOPS_AGE_KEY_FILE="$work/age-key.txt" bash "$here/scripts/server/restore.sh" $args 2>&1)" || rc=$?
  [[ "$out" == *"recovery set: SOPS"* && "$out" == *"would build ansible/hosts from ansible/inventory.yml"* && "$out" == *"2/10 Retarget"* ]] \
    && ok_ "restore.sh $args previews the SOPS recovery set" || bad "restore.sh $args previews the SOPS recovery set (rc $rc): $out"
done
rm -f "$repo/ansible/inventory.yml"

# --- the library checks on their own
# shellcheck source=/dev/null
source "$here/scripts/server/lib/orchestrate.sh"
deadman_is_ip_literal "https://203.0.113.5:8443/api/v1/endpoints/x/external" && ok_ "an IPv4 dead-man URL is recognised" || bad "an IPv4 dead-man URL is recognised"
deadman_is_ip_literal "https://[2001:db8::1]/ping" && ok_ "an IPv6 dead-man URL is recognised" || bad "an IPv6 dead-man URL is recognised"
deadman_is_ip_literal "https://hc-ping.com/abc" && bad "a hosted dead-man URL is not an IP" || ok_ "a hosted dead-man URL is not an IP"

cd "$repo"
# shellcheck disable=SC2016  # {$DOMAIN} is Caddy's placeholder, written literally
printf '# header\nwww.{$DOMAIN}\tpublic\tx\n{$DOMAIN}\tpublic\tx\n' > .generated/caddy/route-access.tsv
[[ "$(site_hosts localhost | tr '\n' ' ')" == "localhost www.localhost " ]] && ok_ "site hosts come from the route bundle with the domain filled in" || bad "site hosts come from the route bundle with the domain filled in"
# shellcheck disable=SC2016
printf '{$DOMAIN}\tpublic\tx\n' > .generated/caddy/route-access.tsv
GATE_FAILS=()
check_dns localhost 192.0.2.1 "" >/dev/null 2>&1 || true
[[ "${GATE_FAILS[*]:-}" == *"instead of 192.0.2.1"* ]] && ok_ "DNS answering with another address is refused" || bad "DNS answering with another address is refused"

if ((failures)); then
  echo "$failures check(s) failed"
  exit 1
fi
echo "all provision preflight checks passed"
