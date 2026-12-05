#!/usr/bin/env bash
# setup.sh — the guided path to a first server, for a person or an assistant
# working with one. It changes nothing on its own: each run checks, in order,
# everything provision.sh needs, reports what is done, and gives the exact
# next action. Steps marked "a person" are human checkpoints (an account, a
# purchase, a passphrase, a decision); an assistant stops there and asks.
# When every step is done, it hands over to scripts/provision.sh.
#
#   bash scripts/setup.sh                 check every step; exit 0 when all done
#   bash scripts/setup.sh signing         set up SSH commit signing for this repo
#                                         (a person types the key's passphrase)
#   bash scripts/setup.sh seal-inventory  store ansible/hosts in secrets/recovery.sops
#
# Exit status: 0 all done, 3 a step is pending, 2 usage.
# See docs/03-provisioning-a-server.md.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091  # lives beside this file in scaffold/scripts/server/lib
# shellcheck source=lib/orchestrate.sh
source "$SCRIPT_DIR/lib/orchestrate.sh"
cd "${SERVER_ROOT:-$SCRIPT_DIR/../../..}"
export DRY_RUN=1   # the shared checks only read

usage() { sed -n '2,/^set -euo/p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//; $d'; }

# --- setup.sh signing --------------------------------------------------------
do_signing() {
  local key="${1:-$HOME/.ssh/git-signing}"
  [[ -t 0 && -t 1 ]] || die "signing needs a person at a terminal to type the key's passphrase; ask them to run: bash scripts/setup.sh signing"
  if [[ ! -f "$key" ]]; then
    info "Creating an SSH signing key at $key. Choose a passphrase and keep it in your password manager."
    ssh-keygen -t ed25519 -C "git signing $(git config --get user.email || true)" -f "$key"
  fi
  if ssh-keygen -y -P '' -f "$key" >/dev/null 2>&1; then
    die "$key has no passphrase, so anyone who copies the file can sign as you. Add one (ssh-keygen -p -f $key), then run this again."
  fi
  git config gpg.format ssh
  git config user.signingkey "$key.pub"
  git config commit.gpgsign true
  git config tag.gpgsign true
  ok "this repo now signs every commit with $key.pub"
  info "Add the key to the agent once per session so git does not ask for the passphrase each time:"
  info "  ssh-add $key        (macOS: ssh-add --apple-use-keychain $key)"
  info "Add $key.pub on GitHub as a signing key (Settings, SSH and GPG keys, New SSH key, type Signing)."
  info "When you later turn on signed deploys (docs/05-access-model.md), the inventory value is:"
  info "  deploy_allowed_signers='[\"$(git config --get user.email || echo you@example.org) $(cut -d' ' -f1,2 "$key.pub")\"]'"
}

case "${1:-}" in
  -h|--help) usage; exit 0 ;;
  signing) shift; do_signing "$@"; exit 0 ;;
  seal-inventory)
    require_inventory
    HOST_ALIAS="$(inv_host_alias)"; export HOST_ALIAS; DRY_RUN=0; seal_inventory; exit 0 ;;
  "") ;;
  *) usage >&2; exit 2 ;;
esac

# --- the checklist -----------------------------------------------------------
# step <title> <who> <check function...>: run the check; its gate messages
# become the step's to-do list. who is "you" (the assistant can do it) or
# "a person" (a human checkpoint).
PENDING=0 NEXT=""
step() {
  local title="$1" who="$2"; shift 2
  local before=${#GATE_FAILS[@]}
  printf '\n%s%s%s\n' "$_C_BOLD" "$title" "$_C_RESET"
  "$@" 2>/dev/null || true
  if (( ${#GATE_FAILS[@]} > before )); then
    PENDING=$((PENDING + 1))
    [[ -n "$NEXT" ]] || NEXT="$title"
    printf '  %sTo do (%s):%s\n' "$_C_YELLOW" "$who" "$_C_RESET"
    local i
    for (( i = before; i < ${#GATE_FAILS[@]}; i++ )); do printf '    - %s\n' "${GATE_FAILS[$i]}"; done
  else
    ok "done"
  fi
}

check_tools() {
  local c missing=()
  for c in git ssh ssh-keygen python3 ansible-playbook ansible-galaxy sops age-keygen; do
    command -v "$c" >/dev/null 2>&1 || missing+=("$c")
  done
  ((${#missing[@]} == 0)) || gate_fail "install ${missing[*]} (macOS: brew install ansible sops age). See docs/01-prerequisites.md."
  python3 -c 'import boto3' 2>/dev/null || info "boto3 is not installed; the AWS steps need it (pip install boto3)"
  command -v gh >/dev/null 2>&1 || info "the GitHub CLI (gh) is optional; it can register the server's deploy key"
}

check_codeowners() {
  local f=.github/CODEOWNERS owner
  [[ -f "$f" ]] || return 0
  owner="$(git remote get-url origin 2>/dev/null | sed -E 's#^(https://github.com/|git@github.com:)##; s#/.*##')"
  if grep -v '^[[:space:]]*#' "$f" | grep -q '@uppertoe' && [[ "$owner" != uppertoe ]]; then
    gate_fail "$f still names the template's owner (@uppertoe). Replace it with the GitHub user or team who reviews deploy hooks here, for example: sed -i.bak 's/@uppertoe/@your-handle/' $f && rm $f.bak"
  fi
}

check_recovery_key_note() {
  [[ -f recovery-key.txt || -n "$(find . -maxdepth 2 -name 'recovery-key*.txt' 2>/dev/null)" ]] \
    && gate_fail "a recovery key file is in the repo directory. Store the whole file in the password manager, then delete it from this computer (secrets/README.md)."
  return 0
}

check_inventory() {
  if [[ ! -f ansible/hosts ]]; then
    gate_fail "a person buys the VPS: Ubuntu 24.04 LTS, at least 2 GB of memory. If provision_data_class will be health, choose an Australian region and a disk encrypted at rest (docs/03, Step 1). Then: cp ansible/hosts.example ansible/hosts and set the host's alias and ansible_host."
    return
  fi
  local ip; ip="$(inv_get ansible_host)"
  if is_placeholder "$ip" || [[ "$ip" == YOUR_SERVER_IP ]]; then
    gate_fail "set ansible_host in ansible/hosts to the VPS's IPv4 address."
  fi
  check_data_class
  check_ssh_alias "$(inv_host_alias)"
}

check_outside_services() {
  [[ -f ansible/hosts ]] || { gate_fail "the inventory comes first (above)."; return; }
  local v
  v="$(inv_get notify_deadman_url)"
  if is_placeholder "$v" && [[ "$(inv_get notify_deadman_accept_none)" != "true" ]]; then
    gate_fail "a person creates a heartbeat check at a hosted monitor (healthchecks.io's free tier: period 5 minutes, grace 15), sets it to alert by email or phone, and gives you its ping URL for notify_deadman_url in ansible/hosts."
  elif deadman_is_ip_literal "$v"; then
    gate_fail "notify_deadman_url points at an IP address. Use a hosted receiver, so a home or office line dropping does not page a false outage."
  fi
  v="$(inv_get log_export_s3_uri)"
  if is_placeholder "$v" && [[ "$(inv_get log_export_accept_none)" != "true" ]]; then
    gate_fail "off-host logs and backups need an AWS account. A person creates one (or uses the organisation's), makes an administrator profile on this laptop (aws configure --profile <name>), and chooses the region; for Australian data that is ap-southeast-2. provision.sh then creates the buckets with --aws-profile <name> --aws-backup-bucket ... --aws-logs-bucket ... ."
  fi
}

check_email() {
  grep -Eq '^[[:space:]]*-[[:space:]]*apps/auth/docker-compose.yml' docker-compose.yml 2>/dev/null || return 0
  local f=secrets/apps/auth/.env.sops
  if [[ ! -f "$f" ]] || ! sops_dotenv "$f" 2>/dev/null | grep -Eq '^(SMTP_HOST|RESEND_API_KEY)=.'; then
    gate_fail "the sign-in gateway sends sign-in codes by email, and nobody, the first administrator included, can sign in without it. With AWS: run scripts/aws-ses-setup.py (it writes the settings into $f unseen), add the DNS records it prints, and a person requests SES production access in the SES console, because a new account sends only to verified addresses."
  fi
}

check_dns_step() {
  [[ -f ansible/hosts && -n "$DOMAIN_VALUE" ]] || { gate_fail "DOMAIN and the inventory come first (above)."; return; }
  check_dns "$DOMAIN_VALUE" "$(inv_get ansible_host)" ""
}

printf '%sSetting up a server: %s%s\n' "$_C_BOLD" "$(basename "$PWD")" "$_C_RESET"
require_repo_root
step "1. Tools on this laptop" "you" check_tools
step "2. Signed commits" "a person: bash scripts/setup.sh signing" check_signing
step "3. Code owners" "you" check_codeowners
step "4. Encryption keys (owner and recovery)" "a person" check_sops_ready
step "   The recovery key is off this computer" "a person" check_recovery_key_note
step "5. The VPS, its data class and the inventory" "a person, then you" check_inventory
step "6. The domain" "you" check_root_settings
step "7. Dead-man monitor, AWS and off-host logs" "a person" check_outside_services
step "8. Email for sign-in codes" "a person, then you" check_email
step "9. DNS for every site" "a person" check_dns_step

printf '\n'
if (( PENDING )); then
  printf '%s%d step(s) pending. Next: %s%s\n' "$_C_YELLOW" "$PENDING" "$NEXT" "$_C_RESET"
  echo "Do that step (stop and ask the person where it says so), then run this again."
  exit 3
fi
ok "Everything provision.sh needs is in place. Next:"
info "  scripts/provision.sh --dry-run $(inv_host_alias)"
info "  scripts/provision.sh $(inv_host_alias) [--aws-* options]"
info "It stops twice for a person: to push the re-encrypted secrets, and to register the server's deploy key."
