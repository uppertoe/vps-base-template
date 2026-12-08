#!/usr/bin/env bash
# shellcheck disable=SC2015  # ok never fails, so A && ok || bad is if-then-else here
# Tests for the gateway alert settings the notify role writes
# (/etc/vps-scaffold/gateway-alerts.env): runs the role's real tasks that
# build it, with ansible-playbook on localhost, against a fake deployed .env.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROLE="$(dirname "$HERE")"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
fails=0
ok() { echo "ok   $*"; }
bad() { echo "FAIL $*"; fails=$((fails + 1)); }
command -v ansible-playbook >/dev/null || { echo "skip: ansible-playbook is not installed"; exit 0; }

# play <deployed .env contents or NONE> <extra vars json> -> $TMP/out
play() {
  local out="$TMP/out"; rm -f "$out"
  if [[ "$1" == NONE ]]; then rm -f "$TMP/release.env"; else printf '%s\n' "$1" > "$TMP/release.env"; fi
  python3 - "$ROLE" "$TMP" "$2" <<'PY'
import json, re, sys, yaml
role, tmp, extra = sys.argv[1:4]
tasks = yaml.safe_load(open(f"{role}/tasks/main.yml"))
want = ("Read the server's domain", "Work out the gateway", "Choose the gateway", "Install the gateway alert")
picked = [t for t in tasks if str(t.get("name", "")).startswith(want)]
assert len(picked) == 4, [t.get("name") for t in picked]
for t in picked:
    if "ansible.builtin.slurp" in t:
        t["ansible.builtin.slurp"]["src"] = f"{tmp}/release.env"
    if "ansible.builtin.template" in t:
        t["ansible.builtin.template"]["src"] = f"{role}/templates/gateway-alerts.env.j2"
        t["ansible.builtin.template"]["dest"] = f"{tmp}/out"
        t["ansible.builtin.template"].pop("owner", None)
        t["ansible.builtin.template"].pop("group", None)
play = [{"hosts": "localhost", "gather_facts": False, "vars_files": [f"{role}/defaults/main.yml"],
         "tasks": picked}]
open(f"{tmp}/extra.json", "w").write(extra)
yaml.safe_dump(play, open(f"{tmp}/play.yml", "w"))
PY
  ansible-playbook -i localhost, -c local "$TMP/play.yml" -e "@$TMP/extra.json" >"$TMP/log" 2>&1 || { cat "$TMP/log"; return 1; }
}

play 'DOMAIN=clinic.example.org' '{"notify_ntfy_url":"http://127.0.0.1:8080/alerts","notify_ntfy_token":"tk_abcdef12345678"}'  # gitleaks:allow (a made-up test value)
[[ "$(sed -n 's/^NTFY_URL=//p' "$TMP/out")" == "https://ntfy.clinic.example.org/alerts" ]] && ok "the URL is the public https address built from DOMAIN" || bad "the URL is the public https address built from DOMAIN"
[[ "$(sed -n 's/^NTFY_TOKEN=//p' "$TMP/out")" == "tk_abcdef12345678" ]] && ok "the token is the server's notify token" || bad "the token is the server's notify token"
grep -q "tk_abcdef12345678" "$TMP/log" && bad "the token is not in the play's output" || ok "the token is not in the play's output"

play 'DOMAIN=clinic.example.org' '{"notify_ntfy_url":"http://127.0.0.1:8080/alerts"}'
grep -q '^NTFY_TOKEN' "$TMP/out" && bad "no token line when the server has no token" || ok "no token line when the server has no token"

play 'DOMAIN=clinic.example.org' '{"notify_ntfy_url":"http://127.0.0.1:8080/alerts","notify_ntfy_token":"bad token; rm -rf"}'  # gitleaks:allow (a made-up test value)
grep -q '^NTFY_TOKEN' "$TMP/out" && bad "a malformed token is refused" || ok "a malformed token is refused"

play 'DOMAIN=clinic.example.org' '{"notify_ntfy_url":"http://127.0.0.1:8080/alerts","notify_gateway_ntfy_url":"https://alerts.example.net/topic"}'
[[ "$(sed -n 's/^NTFY_URL=//p' "$TMP/out")" == "https://alerts.example.net/topic" ]] && ok "an explicit address overrides the derived one" || bad "an explicit address overrides the derived one"

play NONE '{"notify_ntfy_url":"http://127.0.0.1:8080/alerts"}'
[[ ! -e "$TMP/out" ]] && ok "nothing is written before the first deploy has a domain" || bad "nothing is written before the first deploy has a domain"

play 'DOMAIN=clinic.example.org' '{"notify_ntfy_url":"http://127.0.0.1:8080/alerts","notify_gateway_ntfy_url":"http://insecure.example.net/x"}'
[[ ! -e "$TMP/out" ]] && ok "a non-https address is refused" || bad "a non-https address is refused"

(( fails == 0 )) || { echo "$fails failure(s)"; exit 1; }
echo "all gateway alert settings tests passed"
