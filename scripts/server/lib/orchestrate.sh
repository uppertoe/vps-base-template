#!/usr/bin/env bash
# shellcheck disable=SC2016,SC2029  # commands are built here and run on the box over ssh on purpose
# orchestrate.sh — shared helpers for the provision.sh / restore.sh orchestrators.
#
# Sourced, not executed. The sourcing script must `set -euo pipefail` and set:
#   HOST_ALIAS   inventory host alias (also the ~/.ssh/config alias)
#   DRY_RUN      "1" to print mutating commands instead of running them (default 0)
#
# Design rules:
#   - Read-only guards (ssh_box/remote_test/inv_get) ALWAYS execute, even under
#     --dry-run, so the printed plan reflects the real skip/run decisions.
#   - Mutating actions go through run()/run_box() and honour DRY_RUN.
#   - Prefer real box/inventory state over marker files (see the orchestrators).

# --- output framing --------------------------------------------------------
_C_RESET=$'\033[0m'; _C_BOLD=$'\033[1m'; _C_GREEN=$'\033[32m'
_C_YELLOW=$'\033[33m'; _C_RED=$'\033[31m'; _C_BLUE=$'\033[34m'

# Exported so the sourcing script's EXIT trap can name the failed stage.
export CURRENT_STAGE=""
stage() { CURRENT_STAGE="$*"; printf '\n%s== %s ==%s\n' "$_C_BOLD$_C_BLUE" "$*" "$_C_RESET"; }
info()  { printf '  %s\n' "$*"; }
ok()    { printf '  %s✓%s %s\n' "$_C_GREEN" "$_C_RESET" "$*"; }
skip()  { printf '  %s-%s %s (skip)\n' "$_C_YELLOW" "$_C_RESET" "$*"; }
warn()  { printf '  %s!%s %s\n' "$_C_YELLOW" "$_C_RESET" "$*" >&2; }
die()   { printf '\n%sERROR:%s %s\n' "$_C_RED" "$_C_RESET" "$*" >&2; exit 1; }

# run <cmd...> — execute, or (under DRY_RUN) print. For simple argv commands only
# (no shell pipes/redirection — handle those inline with a DRY_RUN check).
run() {
  if [[ "${DRY_RUN:-0}" == "1" ]]; then
    printf '  %s[dry-run]%s %s\n' "$_C_YELLOW" "$_C_RESET" "$*"
    return 0
  fi
  "$@"
}

# --- preflight -------------------------------------------------------------
require_cmd() {
  local missing=()
  local c
  for c in "$@"; do command -v "$c" >/dev/null 2>&1 || missing+=("$c"); done
  [[ ${#missing[@]} -eq 0 ]] || die "missing required command(s): ${missing[*]}"
}

# A server repo: has the scaffold submodule, scripts/, and the compose stack.
# (ansible/hosts is NOT asserted here — restore.sh materialises it from the
# bundle after this check.)
require_repo_root() {
  [[ -d scaffold && -d scripts && -f docker-compose.yml ]] \
    || die "run from a server-repo root (needs scaffold/, scripts/, docker-compose.yml)."
}

require_inventory() {
  [[ -f ansible/hosts ]] \
    || die "ansible/hosts not found — cp ansible/hosts.example ansible/hosts and set your host + IP."
}

ensure_galaxy() {
  if ansible-galaxy collection list devsec.hardening >/dev/null 2>&1; then
    skip "ansible-galaxy collections already installed"
  else
    run ansible-galaxy collection install -r scaffold/ansible/requirements.yml
  fi
}

# --- ansible ---------------------------------------------------------------
# ans <play-relpath> [extra ansible-playbook args...]
# Sets the resilient transport config explicitly (ansible.cfg only auto-loads
# from cwd) and limits to HOST_ALIAS.
ans() {
  local play="$1"; shift
  run env ANSIBLE_CONFIG=scaffold/ansible/ansible.cfg \
    ansible-playbook -i ansible/hosts -l "$HOST_ALIAS" "$play" "$@"
}

# --- ssh -------------------------------------------------------------------
# ssh_box <cmd>       run <cmd> on the box, stream output, return its status.
# remote_test <cmd>   run <cmd> quietly, return only the status (for guards).
# run_box <cmd>       DRY_RUN-aware mutating remote command.
# All use accept-new host keys so a rebuilt box never triggers an interactive
# yes/no prompt (which would breach the two-prompt budget).
_SSH_OPTS=(-o StrictHostKeyChecking=accept-new -o BatchMode=yes -o ConnectTimeout=10)

# The ssh destination. Defaults to HOST_ALIAS (~/.ssh/config). restore.sh sets
# SSH_TARGET to <user>@<new-ip> because a rebuilt box has no matching alias yet.
_target() { printf %s "${SSH_TARGET:-$HOST_ALIAS}"; }

ssh_box() {
  ssh "${_SSH_OPTS[@]}" "$(_target)" "bash -lc $(printf '%q' "$1")"
}

remote_test() {
  ssh "${_SSH_OPTS[@]}" "$(_target)" "bash -lc $(printf '%q' "$1")" \
    >/dev/null 2>&1
}

run_box() {
  if [[ "${DRY_RUN:-0}" == "1" ]]; then
    printf '  %s[dry-run]%s ssh %s %s\n' "$_C_YELLOW" "$_C_RESET" "$(_target)" "$1"
    return 0
  fi
  ssh "${_SSH_OPTS[@]}" "$(_target)" "bash -lc $(printf '%q' "$1")"
}

# deploy_reachable — true once bootstrap ran and the deploy user has sudo. The
# honest "bootstrap already done" signal; also correct after hardening disables
# root login (so we never retry a now-refused root connection).
deploy_reachable() {
  ssh -G "$(_target)" >/dev/null 2>&1 || return 1
  remote_test 'sudo -n true'
}

# --- secret placement ------------------------------------------------------
# install_secret_remote <local-relpath> — copy a local secret to /opt/deploy on
# the box at mode 0600, owner deploy. No-op if the local file is missing. Uses a
# mode-700 temp dir (never a world-readable /tmp window).
install_secret_remote() {
  local rel="$1"
  [[ -f "$rel" ]] || return 0
  local base; base="$(basename "$rel")"
  if [[ "${DRY_RUN:-0}" == "1" ]]; then
    printf '  %s[dry-run]%s install %s -> /opt/deploy/%s (0600 deploy)\n' \
      "$_C_YELLOW" "$_C_RESET" "$rel" "$rel"
    return 0
  fi
  local tgt tmp
  tgt="$(_target)"
  tmp="$(ssh "${_SSH_OPTS[@]}" "$tgt" 'd=$(mktemp -d) && chmod 700 "$d" && printf %s "$d"')"
  [[ -n "$tmp" ]] || die "could not create remote temp dir for $rel"
  scp "${_SSH_OPTS[@]}" -q "$rel" "$tgt:$tmp/$base"
  ssh "${_SSH_OPTS[@]}" "$tgt" \
    "sudo install -D -o deploy -g deploy -m 600 $tmp/$base /opt/deploy/$rel && rm -rf $tmp"
  ok "placed /opt/deploy/$rel (0600)"
}

# The canonical not-in-git secret set (matches make-recovery-bundle.sh). Places
# whatever exists in the local checkout onto the box.
SECRET_GLOBS=(".env" "apps/*/.env" "backup/config.env" "backup/services/*.env" "docker-compose.override.yml")
install_all_secrets_remote() {
  local g f
  for g in "${SECRET_GLOBS[@]}"; do
    for f in $g; do
      if [[ -e "$f" ]]; then install_secret_remote "$f"; fi
    done
  done
  return 0
}

# --- inventory (INI) -------------------------------------------------------
# First non-comment host alias (first token of the host line under [servers]).
inv_host_alias() {
  awk '
    /^[[:space:]]*#/ { next }
    /^\[servers\]/   { inhdr=1; next }
    /^\[/            { inhdr=0; next }
    inhdr && NF>0    { print $1; exit }
  ' ansible/hosts
}

# inv_get <key> — value of a host-line token OR a [servers:vars] line. Empty if
# unset. Ignores commented lines.
inv_get() {
  local key="$1"
  awk -v k="$key" '
    /^[[:space:]]*#/ { next }
    {
      for (i=1; i<=NF; i++) {
        if (index($i, k"=") == 1) { print substr($i, length(k)+2); exit }
      }
    }
  ' ansible/hosts
}

# inv_set_hostline <key> <value> — replace-or-append a key=value token on the
# active host line (the first non-comment line carrying ansible_host=).
inv_set_hostline() {
  local key="$1" value="$2" tmp
  tmp="$(mktemp)"
  awk -v k="$key" -v v="$value" '
    BEGIN { done=0 }
    /^\[servers\]/ { inhdr=1; print; next }
    /^\[/          { inhdr=0; print; next }
    inhdr && !done && $0 !~ /^[[:space:]]*#/ && /ansible_host=/ {
      found=0
      for (i=1; i<=NF; i++) if (index($i, k"=")==1) { $i=k"="v; found=1 }
      if (!found) $0 = $0 " " k"="v
      done=1; print; next
    }
    { print }
  ' ansible/hosts > "$tmp" && mv "$tmp" ansible/hosts
}

# is_placeholder <value> — true for empty or example/stub values that mean
# "not really set yet".
is_placeholder() {
  local v="$1"
  [[ -z "$v" ]] && return 0
  case "$v" in
    *REPLACE*|*YOUR_*|"<"*) return 0 ;;
    *) return 1 ;;
  esac
}

# --- gates ---------------------------------------------------------------
# A gate that fails is recorded, not fatal on the spot, so one run (and above
# all --dry-run) reports every missing piece at once. gates_report stops the
# run when any gate failed, except under --dry-run, which carries on and
# previews the remaining stages.
GATE_FAILS=()
gate_fail() { GATE_FAILS+=("$*"); printf '  %s✗%s %s\n' "$_C_RED" "$_C_RESET" "$*" >&2; }
gates_report() {
  ((${#GATE_FAILS[@]} == 0)) && return 0
  if [[ "${DRY_RUN:-0}" == "1" ]]; then
    warn "${#GATE_FAILS[@]} gate(s) would stop a real run (listed above); the dry run carries on to preview the stages."
    return 0
  fi
  local g
  printf '\n%sERROR:%s %d gate(s) failed. Fix each, then re-run the same command:\n' "$_C_RED" "$_C_RESET" "${#GATE_FAILS[@]}" >&2
  for g in "${GATE_FAILS[@]}"; do printf '  - %s\n' "$g" >&2; done
  exit 1
}

# The three site-play gates. deadman + log-export must be set (or explicitly
# waived); notify_ntfy_url is a known constant we can auto-seed.
validate_gates() {
  local v
  v="$(inv_get notify_ntfy_url)"
  if is_placeholder "$v"; then
    run inv_set_hostline notify_ntfy_url 'http://127.0.0.1:8080/alerts'
    ok "seeded notify_ntfy_url=http://127.0.0.1:8080/alerts (loopback; token wired post-deploy)"
  fi

  v="$(inv_get notify_deadman_url)"
  if is_placeholder "$v" && [[ "$(inv_get notify_deadman_accept_none)" != "true" ]]; then
    gate_fail "notify_deadman_url is unset in ansible/hosts. A person must create a check at a hosted heartbeat service (healthchecks.io's free tier, for example), set its alerts to email or phone (never to this server's ntfy), and put its ping URL here. Waiving it with notify_deadman_accept_none=true leaves the server's own death unreported; ask the person before doing that."
  elif deadman_is_ip_literal "$v"; then
    warn "notify_deadman_url points at an IP address ($(url_host "$v")). A receiver on a home or office line pages false outages when that line drops; a hosted receiver is recommended (docs/03-provisioning-a-server.md)."
  fi

  v="$(inv_get log_export_s3_uri)"
  if is_placeholder "$v" && [[ "$(inv_get log_export_accept_none)" != "true" ]]; then
    gate_fail "log_export_s3_uri is unset in ansible/hosts. Pass --aws-logs-bucket/--aws-logs-user to provision.sh (or run scripts/aws-logs-setup.py), or set log_export_accept_none=true to run without off-host logs, which the compliance pack must then record as an accepted gap."
  fi
}

# url_host <url> — the host part of a URL; deadman_is_ip_literal <url>.
url_host() { local h="${1#*://}"; h="${h%%/*}"; h="${h##*@}"; h="${h%%\?*}"; [[ "$h" == \[* ]] && { h="${h#[}"; h="${h%%]*}"; printf %s "$h"; return; }; printf %s "${h%%:*}"; }
deadman_is_ip_literal() {
  local h; h="$(url_host "$1")"
  [[ "$h" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ || "$h" == *:*:* ]]
}

# check_ssh_alias <alias> — ssh -G answers for any name, so compare the
# HostName it resolves to with the alias and with the inventory's address.
check_ssh_alias() {
  local alias="$1" hn want
  hn="$(ssh -G "$alias" 2>/dev/null | awk '$1 == "hostname" { print $2; exit }')"
  want="$(inv_get ansible_host)"
  if [[ -z "$hn" || ( "$hn" == "$alias" && ! "$alias" =~ ^[0-9.]+$ ) ]]; then
    gate_fail "the SSH config (~/.ssh/config) has no entry for '$alias'. Add one: Host $alias / HostName ${want:-<server IP>} / User deploy / IdentityFile <your key> (docs/01-prerequisites.md)."
  elif [[ -n "$want" && "$hn" != "$want" ]] && ! is_placeholder "$want"; then
    gate_fail "the SSH config (~/.ssh/config) sends '$alias' to $hn, but ansible/hosts says ansible_host=$want. Make the two agree."
  fi
}

# check_signing — commits to the server repo must be signed with an SSH key,
# because the server can be told to refuse an unsigned commit. Set up by
# scripts/setup.sh signing.
check_signing() {
  local sign fmt key
  sign="$(git config --get commit.gpgsign || true)"
  fmt="$(git config --get gpg.format || true)"
  key="$(git config --get user.signingkey || true)"
  if [[ "$sign" != "true" || "$fmt" != "ssh" || -z "$key" ]]; then
    gate_fail "commits here are not signed with an SSH key (commit.gpgsign=${sign:-unset}, gpg.format=${fmt:-unset}). Run: bash scripts/setup.sh signing (a person types the key's passphrase)."
    return
  fi
  key="${key/#\~/$HOME}"; key="${key%.pub}"
  if [[ -f "$key" ]] && ssh-keygen -y -P '' -f "$key" >/dev/null 2>&1; then
    warn "the signing key $key has no passphrase; anyone who copies the file can sign as you. Add one with: ssh-keygen -p -f $key"
  fi
}

# --- SOPS ------------------------------------------------------------------
owner_age_key_file() {
  local f
  for f in "${SOPS_AGE_KEY_FILE:-}" "$HOME/.config/sops/age/keys.txt" "$HOME/Library/Application Support/sops/age/keys.txt"; do
    [[ -n "$f" && -f "$f" ]] && { printf %s "$f"; return 0; }
  done
  return 1
}

# check_sops_ready — .sops.yaml carries the owner and recovery keys (the
# server's is added after bootstrap), and this laptop holds a recipient key.
check_sops_ready() {
  if [[ ! -f .sops.yaml ]]; then
    gate_fail "no .sops.yaml: provision.sh provisions servers that keep their secrets in SOPS (docs/13-secrets.md, secrets/README.md)."
    return
  fi
  local holders kf mine
  holders="$(grep -v '^[[:space:]]*#' .sops.yaml | grep -Eo '<(owner|recovery) public key>' | sort -u | tr '\n' ' ' || true)"
  [[ -z "$holders" ]] || gate_fail ".sops.yaml still holds ${holders% }. Put the owner and recovery public keys in place of the placeholders (secrets/README.md, 'Putting the keys in')."
  if ! kf="$(owner_age_key_file)"; then
    gate_fail "no age key on this laptop (SOPS_AGE_KEY_FILE or ~/.config/sops/age/keys.txt). Create the owner key: age-keygen -o ~/.config/sops/age/keys.txt"
    return
  fi
  mine="$(age-keygen -y "$kf" 2>/dev/null | head -1 || true)"
  if [[ -z "$holders" && -n "$mine" ]] && ! grep -q "$mine" .sops.yaml; then
    gate_fail "this laptop's age key ($mine) is not a recipient in .sops.yaml, so nothing here can be re-encrypted. Use the owner key that .sops.yaml names."
  fi
}

sops_root_value() {  # sops_root_value <KEY> — one value from secrets/.env.sops
  [[ -f secrets/.env.sops ]] || return 1
  sops --decrypt --input-type dotenv --output-type dotenv secrets/.env.sops 2>/dev/null \
    | sed -n "s/^$1=//p" | head -1
}

# check_root_settings — the first deploy needs DOMAIN in the root .env.
DOMAIN_VALUE=""
check_root_settings() {
  DOMAIN_VALUE="$(sops_root_value DOMAIN || true)"
  if [[ -z "$DOMAIN_VALUE" || "$DOMAIN_VALUE" == *example.com ]]; then
    DOMAIN_VALUE=""
    gate_fail "secrets/.env.sops has no DOMAIN. Set it: printf '%s' your-domain.example | bash scripts/set-app-secret.sh --root DOMAIN"
  fi
}

# check_data_class — what the server will hold decides where it may be
# hosted, so the inventory records it before the first play.
check_data_class() {
  local c; c="$(inv_get provision_data_class)"
  case "$c" in
    public) ok "data class: public (no personal information)" ;;
    personal)
      ok "data class: personal"
      [[ -f compliance/hosting-jurisdiction-record.md ]] || warn "personal information: record where the server is hosted in compliance/hosting-jurisdiction-record.md (from scaffold/docs/templates/)." ;;
    health)
      ok "data class: health"
      [[ -f compliance/hosting-jurisdiction-record.md ]] \
        || gate_fail "provision_data_class=health needs compliance/hosting-jurisdiction-record.md (copy it from scaffold/docs/templates/). A person records there that the VPS is hosted in Australia with its disk encrypted at rest; that choice is made when the VPS is bought and cannot be changed afterwards." ;;
    *)
      gate_fail "ansible/hosts does not set provision_data_class. Add provision_data_class=public, personal or health to the host line. A person decides it before the VPS is bought: identifiable health information needs Australian hosting, a disk encrypted at rest, and two-factor sign-in for administrators (docs/03-provisioning-a-server.md, Step 1)." ;;
  esac
}

# site_hosts — every site host Caddy will request a certificate for, from
# the committed route bundle, with {$DOMAIN} filled in.
site_hosts() {
  local domain="$1" f=.generated/caddy/route-access.tsv
  [[ -f "$f" ]] || return 0
  # Sorted after the domain is filled in, in the C locale, so the order does
  # not depend on the machine's locale.
  awk -F'\t' '!/^#/ && NF { print $1 }' "$f" | while read -r h; do
    h="${h#*://}"; h="${h%%:*}"; h="${h//\{\$DOMAIN\}/$domain}"
    [[ "$h" == *'{'* || "$h" == *'*'* || -z "$h" ]] && continue
    printf '%s\n' "$h"
  done | LC_ALL=C sort -u
}

# check_dns <domain> <ipv4> [ipv6] — every site host must answer with the
# server's address and nothing else. A proxied record (Cloudflare's orange
# cloud) answers with the proxy's addresses, including AAAA, and the
# certificate requests then fail.
check_dns() {
  local domain="$1" ip4="$2" ip6="${3:-}" h out bad=0
  [[ -n "$domain" ]] || return 0
  local hosts; hosts="$(site_hosts "$domain")"
  [[ -n "$hosts" ]] || { warn "no site hosts in .generated/caddy/route-access.tsv; render the routes first"; return 0; }
  while read -r h; do
    out="$(python3 -I - "$h" "$ip4" "$ip6" <<'PY'
import socket, sys
host, ip4, ip6 = sys.argv[1], sys.argv[2], sys.argv[3]
def addrs(fam):
    try:
        return sorted({a[4][0] for a in socket.getaddrinfo(host, None, fam, socket.SOCK_STREAM)})
    except socket.gaierror:
        return []
a, aaaa = addrs(socket.AF_INET), addrs(socket.AF_INET6)
probs = []
if not a:
    probs.append("has no A record")
elif a != [ip4]:
    probs.append("A answers " + ", ".join(a) + " instead of " + ip4)
if aaaa and (not ip6 or aaaa != [ip6]):
    probs.append("AAAA answers " + ", ".join(aaaa) + (" instead of " + ip6 if ip6 else " (remove it, or point it at the server's IPv6 address)"))
print("; ".join(probs))
PY
)"
    if [[ -n "$out" ]]; then
      bad=1
      gate_fail "DNS: $h $out. Point an A record for $h at $ip4, unproxied (no CDN or orange cloud). Caddy requests a certificate for every site when it starts."
    fi
  done <<< "$hosts"
  ((bad)) || ok "DNS: every site host answers with $ip4"
}

# --- recovery bundle currency ---------------------------------------------
# bundle_current — true when /opt/deploy/.recovery-bundle-last exists and no
# captured secret is newer than it (mirrors post-provision-smoke-test.sh).
bundle_current() {
  local state
  state="$(ssh_box 'm=/opt/deploy/.recovery-bundle-last; if [ ! -f "$m" ]; then echo MISSING; else n=$( { find /opt/deploy/.env /opt/deploy/apps -type f -name ".env" -newer "$m"; sudo find /etc/restic -type f -name "*.env" -newer "$m"; } 2>/dev/null | head -1 ); [ -n "$n" ] && echo STALE || echo OK; fi' 2>/dev/null || echo ERROR)"
  [[ "$state" == "OK" ]]
}

# ---------------------------------------------------------------------------
# SOPS recovery set (docs/13-secrets.md, Decision 2). A server that keeps its
# secrets in SOPS holds the inventory in secrets/recovery.sops (encrypted to
# the owner and recovery keys) and the restic configuration in secrets/backup/.
# These helpers let restore.sh rebuild such a server from the repo and one of
# those keys, with no bundle.
# ---------------------------------------------------------------------------
sops_dotenv() {  # sops_dotenv <file>  — decrypt one dotenv file to stdout
  sops --decrypt --input-type dotenv --output-type dotenv "$1"
}
# Write ansible/hosts (and, for a repo that still carries the /etc/restic
# tarball of the earlier layout, backup/) from secrets/recovery.sops, then
# render secrets/backup/*.sops into backup/ so ansible/backup.yml can install
# /etc/restic. Nothing else is decrypted on the laptop: the apps' env files are
# rendered on the box by its own key once the secrets are re-keyed to it.
# A repo with a tracked inventory (ansible/inventory.yml) needs no
# ANSIBLE_HOSTS_B64: ansible/hosts is built from the inventory and
# secrets/host/vars.env.sops, with the rebuild's access settings (docs/09).
inventory_from_tracked() {
  local plain_vars="/dev/null" tmp=""
  if [[ -f secrets/host/vars.env.sops ]]; then
    tmp="$(umask 077 && mktemp)"
    (umask 077; sops_dotenv secrets/host/vars.env.sops > "$tmp") \
      || { rm -f "$tmp"; die "could not decrypt secrets/host/vars.env.sops (is the owner or recovery age key in SOPS_AGE_KEY_FILE?)"; }
    plain_vars="$tmp"
  fi
  python3 -I "$(dirname "${BASH_SOURCE[0]}")/../inventory-to-ini.py" ansible/inventory.yml "$plain_vars" ansible/hosts --rebuild \
    || { [[ -z "$tmp" ]] || rm -f "$tmp"; die "could not build ansible/hosts from ansible/inventory.yml"; }
  [[ -z "$tmp" ]] || rm -f "$tmp"
  ok "wrote ansible/hosts (0600, gitignored) from ansible/inventory.yml and secrets/host/, set for the rebuild; delete it once the box serves"
}
recovery_set_from_sops() {
  local plain="" hosts_b64="" restic_b64=""
  if [[ -f secrets/recovery.sops ]]; then
    plain="$(sops_dotenv secrets/recovery.sops)" || die "could not decrypt secrets/recovery.sops (is the owner or recovery age key in SOPS_AGE_KEY_FILE?)"
    hosts_b64="$(printf '%s\n' "$plain" | sed -n 's/^ANSIBLE_HOSTS_B64=//p' | head -1)"
    restic_b64="$(printf '%s\n' "$plain" | sed -n 's/^RESTIC_ETC_TGZ_B64=//p' | head -1)"
  fi
  if [[ -f ansible/inventory.yml ]]; then
    inventory_from_tracked
  else
    [[ -f secrets/recovery.sops ]] || die "secrets/recovery.sops not found: this repo does not keep its recovery set in SOPS"
    [[ -n "$hosts_b64" ]] || die "secrets/recovery.sops carries no ANSIBLE_HOSTS_B64"
    (umask 077; printf '%s' "$hosts_b64" | base64 -d > ansible/hosts) || die "could not write ansible/hosts"
    ok "wrote ansible/hosts from secrets/recovery.sops (0600)"
  fi
  if [[ -n "$restic_b64" ]]; then
    mkdir -p backup/services
    (umask 077; printf '%s' "$restic_b64" | base64 -d | tar -xz -C backup --no-same-owner) \
      || die "could not unpack the restic configuration from secrets/recovery.sops"
    ok "unpacked backup/ from the restic tarball in secrets/recovery.sops"
  fi
  local f out n=0
  while IFS= read -r f; do
    out="${f#secrets/}"; out="${out%.sops}"
    mkdir -p "$(dirname "$out")"
    (umask 077; sops_dotenv "$f" > "$out") || die "could not decrypt $f"
    n=$((n+1))
  done < <(find secrets/backup -type f -name '*.sops' 2>/dev/null | sort)
  (( n == 0 )) || ok "rendered $n restic file(s) from secrets/backup/ into backup/ (0600)"
  [[ -f backup/config.env ]] || warn "no backup/config.env: ansible/backup.yml will have nothing to install; the restic repository password must come from somewhere"
}
# Put the server's age key on the secrets rule in .sops.yaml and re-encrypt
# every secrets file to it (updatekeys needs the owner or recovery key), then
# commit. Used by provision.sh for a new server and by restore.sh for a
# rebuilt one. The rule may carry a "<server public key>" placeholder, no
# server key yet (a new repo; the owner and recovery keys only), or the old
# server's key (a rebuild): the server key is the one on the general rule
# that the recovery rule does not carry. The commit must reach main before
# the box can render: the deploy pulls main (secrets_on_main checks that).
SERVER_AGE_PUB=""
read_server_age_pub() {
  SERVER_AGE_PUB="$(ssh_box 'sudo cat /etc/vps-scaffold/age/key.pub' 2>/dev/null | tr -d '[:space:]')"
  [[ "$SERVER_AGE_PUB" =~ ^age1[0-9a-z]+$ ]]
}
rekey_secrets_to_box() {
  local pub
  read_server_age_pub || die "could not read the server's age key (/etc/vps-scaffold/age/key.pub); bootstrap creates it, so has bootstrap run?"
  pub="$SERVER_AGE_PUB"
  if [[ "${DRY_RUN:-0}" == "1" ]]; then
    if grep -q "$pub" .sops.yaml; then info "[dry-run] .sops.yaml already names the server key $pub"; else info "[dry-run] would put the server key $pub on the secrets rule in .sops.yaml"; fi
    info "[dry-run] would run 'sops updatekeys -y' on every secrets file except recovery.sops and commit"
    return 0
  fi
  local result
  result="$(python3 -I - "$pub" <<'PY'
import re, sys
pub = sys.argv[1]
text = open(".sops.yaml").read()
if pub in text:
    print("present"); sys.exit(0)
# Rule boundaries: each "- path_regex:" line starts a rule.
starts = [m.start() for m in re.finditer(r"(?m)^\s*-\s+path_regex:", text)] + [len(text)]
rules = [(starts[i], starts[i + 1]) for i in range(len(starts) - 1)]
def head(r): return text[r[0]:r[1]].split("\n", 1)[0]
general = [r for r in rules if "recovery" not in head(r)]
recovery = [r for r in rules if "recovery" in head(r)]
if len(general) != 1:
    print("error: expected one general secrets rule in .sops.yaml"); sys.exit(0)
g0, g1 = general[0]
seg = text[g0:g1]
rec_keys = set()
for r in recovery:
    rec_keys |= set(re.findall(r"age1[0-9a-z]+", text[r[0]:r[1]]))
if "<server public key>" in seg:
    seg = seg.replace("<server public key>", pub, 1); how = "placeholder"
else:
    keys = re.findall(r"age1[0-9a-z]+", seg)
    server = [k for k in keys if k not in rec_keys]
    if len(server) == 1:
        seg = seg.replace(server[0], pub); how = "replaced"
    elif not server and keys:
        k = keys[0]
        i = seg.index(k)
        line_start = seg.rfind("\n", 0, i) + 1
        indent = seg[line_start:i]
        sep = ",\n" + indent if indent.strip() == "" else ","
        seg = seg[:i] + pub + sep + seg[i:]; how = "added"
    else:
        print("error: cannot tell which key on the secrets rule is the server's"); sys.exit(0)
open(".sops.yaml", "w").write(text[:g0] + seg + text[g1:])
print(how)
PY
)"
  case "$result" in
    present) ok ".sops.yaml already names the server key" ;;
    placeholder|added|replaced) ok ".sops.yaml: server key $pub ($result)" ;;
    *) die "${result#error: }; add $pub to the secrets rule by hand, run 'sops updatekeys -y' on every secrets file except recovery.sops, commit, and re-run" ;;
  esac
  local f n=0
  while IFS= read -r f; do
    sops updatekeys -y "$f" >/dev/null 2>&1 || die "sops updatekeys failed on $f (does this laptop's age key decrypt it?)"
    n=$((n+1))
  done < <(find secrets -type f -name '*.sops' ! -name recovery.sops 2>/dev/null | sort)
  ok "re-encrypted $n secrets file(s) to the server key"
  if ! git diff --quiet -- .sops.yaml secrets || [[ -n "$(git ls-files --others --exclude-standard -- secrets)" ]]; then
    git add .sops.yaml secrets
    git commit -q -m "secrets: encrypt to the server's age key ($HOST_ALIAS)" \
      || die "git commit failed; is commit signing set up? (bash scripts/setup.sh signing)"
    ok "committed the re-key"
  fi
}

# secrets_on_main <pub> — true when origin/main's .sops.yaml names the server
# key and every secrets file on origin/main (except recovery.sops) is
# encrypted to it. The sops metadata records each recipient in the clear.
secrets_on_main() {
  local pub="$1" f
  git fetch -q origin main 2>/dev/null || return 1
  git show origin/main:.sops.yaml 2>/dev/null | grep -q "$pub" || return 1
  while IFS= read -r f; do
    [[ "$f" == secrets/recovery.sops ]] && continue
    git show "origin/main:$f" | grep -q "$pub" || return 1
  done < <(git ls-tree -r --name-only origin/main -- secrets | grep '\.sops$')
  return 0
}

# seal_inventory — keep secrets/recovery.sops's copy of ansible/hosts current
# (ANSIBLE_HOSTS_B64), without printing either. Commits when it changed.
seal_inventory() {
  local want have
  want="$(base64 < ansible/hosts | tr -d '\n')"
  have=""
  [[ -f secrets/recovery.sops ]] && have="$(sops_dotenv secrets/recovery.sops 2>/dev/null | sed -n 's/^ANSIBLE_HOSTS_B64=//p' | head -1)"
  if [[ "$want" == "$have" ]]; then
    ok "secrets/recovery.sops holds the current inventory"
    return 0
  fi
  if [[ "${DRY_RUN:-0}" == "1" ]]; then
    info "[dry-run] would seal ansible/hosts into secrets/recovery.sops and commit it"
    return 0
  fi
  printf '%s' "$want" | SERVER_ROOT="$PWD" bash "$(dirname "${BASH_SOURCE[0]}")/../set-app-secret.sh" --recovery ANSIBLE_HOSTS_B64 >/dev/null \
    || die "could not seal the inventory into secrets/recovery.sops"
  git add secrets/recovery.sops
  git commit -q -m "secrets: seal the inventory into the recovery set ($HOST_ALIAS)" || die "git commit failed; is commit signing set up?"
  ok "sealed the inventory into secrets/recovery.sops and committed it; push it with your next change"
}

# github_ssh_url <url> — the SSH form of a GitHub remote, so a read-only
# deploy key can clone a private repository.
github_ssh_url() {
  local u="$1"
  case "$u" in
    https://github.com/*) u="${u#https://github.com/}"; u="${u%.git}"; printf 'git@github.com:%s.git' "$u" ;;
    *) printf %s "$u" ;;
  esac
}

# ensure_deploy_key <ssh-url> — the box clones the server repo with a
# read-only deploy key at ~deploy/.ssh/github-deploy (the path the release
# tree later copies, deploy_release_key_source). Make the key if missing, pin
# GitHub's host key, and test access. When GitHub does not accept the key
# yet, print its public half and stop: a person registers it.
ensure_deploy_key() {
  local url="$1" kh
  [[ "$url" == git@github.com:* ]] || { info "origin is not on GitHub; skipping deploy-key set-up"; return 0; }
  if [[ "${DRY_RUN:-0}" == "1" ]]; then
    if remote_test "git ls-remote $url HEAD"; then ok "the box can read $url"; else info "[dry-run] would make ~/.ssh/github-deploy on the box and stop for a person to register it as a read-only deploy key"; fi
    return 0
  fi
  kh="$(dirname "${BASH_SOURCE[0]}")/../../../ansible/roles/deploy-user/files/github_known_hosts"
  [[ -f "$kh" ]] || die "GitHub's pinned host key is missing ($kh)"
  ssh "${_SSH_OPTS[@]}" "$(_target)" 'umask 077; mkdir -p ~/.ssh; touch ~/.ssh/known_hosts; while IFS= read -r l; do case "$l" in github.com\ *) grep -qxF "$l" ~/.ssh/known_hosts || printf "%s\n" "$l" >> ~/.ssh/known_hosts;; esac; done' < "$kh"
  ssh_box 'umask 077; test -f ~/.ssh/github-deploy || ssh-keygen -q -t ed25519 -N "" -C "deploy@$(hostname) read-only" -f ~/.ssh/github-deploy; grep -q "^Host github.com" ~/.ssh/config 2>/dev/null || printf "Host github.com\n  IdentityFile ~/.ssh/github-deploy\n  IdentitiesOnly yes\n" >> ~/.ssh/config' >/dev/null
  if remote_test "git ls-remote $url HEAD"; then
    ok "the box can read $url with its deploy key"
    return 0
  fi
  local pubkey repo
  pubkey="$(ssh_box 'cat ~/.ssh/github-deploy.pub')"
  repo="${url#git@github.com:}"; repo="${repo%.git}"
  printf '\n%sCHECKPOINT (a person):%s register the server'"'"'s deploy key on GitHub, read-only.\n' "$_C_YELLOW" "$_C_RESET"
  info "Repository $repo, Settings, Deploy keys, Add deploy key; leave 'Allow write access' unticked. The key:"
  info "  $pubkey"
  info "Or, with the GitHub CLI signed in as a repository admin:"
  info "  ssh $HOST_ALIAS cat .ssh/github-deploy.pub | gh repo deploy-key add - --repo $repo --title '$HOST_ALIAS read-only'"
  info "Then re-run the same provision.sh command; the stages so far skip."
  exit 2
}
