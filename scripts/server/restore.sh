#!/usr/bin/env bash
# restore.sh — one-shot rebuild of a lost box from the recovery set + offsite
# restic backups. Automates the docs/09 disaster-recovery drill end to end.
#
# Run from a FRESH clone of this server repo (git clone --recurse-submodules).
# Follows the mandatory docs/09 order: provision -> place secrets -> install
# restic -> deploy -> restore data. Resumable: re-run the same command after a
# mid-way failure; completed stages skip.
#
# The recovery set is in the repo, in SOPS (docs/09, docs/13): the tracked
# ansible/inventory.yml with secrets/host/ (or, on an older repo,
# secrets/recovery.sops) and secrets/backup/ (restic). Needs sops and the
# owner or recovery age key in SOPS_AGE_KEY_FILE. After the box is hardened,
# the secrets are re-keyed to its new server key and that commit must reach
# main before the deploy stage. The older encrypted recovery bundle is retired
# (2026-12-06); every server keeps its recovery set in SOPS.
#
# Prompt: the root password (bootstrap, stage 3; --ask-pass), unless the
# provider gave a root key and --root-key names it.
#
# Manual bookend: cut DNS over to the new IP (stage 9 prints the instruction).
#
# Usage:
#   scripts/restore.sh [--dry-run] [--force-data] [--root-key FILE] <new-ip>
#     --dry-run        print what would run; mutate nothing. Works on a fresh
#                      clone: the preview reads ansible/inventory.yml without
#                      decrypting anything
#     --force-data     re-run the data restore even if already done this rebuild
#     --root-key FILE  bootstrap as root with this private key instead of
#                      asking for the root password (a provider that gives a
#                      root key)
#     --from-sops      accepted for older instructions; SOPS is the only source
#
# Every ssh call, and Ansible, uses the inventory's ansible_ssh_private_key_file.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091  # lives beside this file in scaffold/scripts/server/lib
# shellcheck source=lib/orchestrate.sh
source "$SCRIPT_DIR/lib/orchestrate.sh"
cd "${SERVER_ROOT:-$SCRIPT_DIR/../../..}"

usage() { sed -n '2,/^set -euo/p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//; $d'; }

DRY_RUN=0 FORCE_DATA=0
NEW_IP="" ROOT_KEY=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --dry-run) DRY_RUN=1 ;;
    --force-data) FORCE_DATA=1 ;;
    --from-sops) ;;
    --root-key) [[ $# -ge 2 ]] || die "--root-key needs the path of the root private key"; ROOT_KEY="$2"; shift ;;
    --list) die "--list read a recovery bundle, which is retired; the recovery set is in secrets/ (scaffold/docs/09-recovery.md)" ;;
    --*) die "unknown option: $1 (see --help)" ;;
    *) if [[ -z "$NEW_IP" ]]; then NEW_IP="$1"; else die "unexpected arg: $1 (restore.sh takes only the new box IP; the recovery bundle is retired, see scaffold/docs/09-recovery.md)"; fi ;;
  esac
  shift
done
export DRY_RUN

[[ "$NEW_IP" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "the argument must be the new box IP (got: '${NEW_IP:-}'); a recovery bundle is no longer read (scaffold/docs/09-recovery.md)"
[[ -f secrets/recovery.sops || -f ansible/inventory.yml ]] || die "restore.sh needs ansible/inventory.yml (with secrets/host/) or secrets/recovery.sops in this repo"

PREVIEW_INVENTORY=""
on_exit() {
  local rc=$?
  [[ -z "$PREVIEW_INVENTORY" ]] || rm -f "$PREVIEW_INVENTORY"
  [[ $rc -ne 0 ]] && printf '\n%sInterrupted at:%s %s — fix, then re-run the same command; completed stages skip.\n' \
    "$_C_YELLOW" "$_C_RESET" "${CURRENT_STAGE:-preflight}" >&2
  return 0
}
trap on_exit EXIT

# --- 0/10 preflight --------------------------------------------------------
stage "0/10 Preflight"
require_repo_root
require_cmd ansible-playbook ansible-galaxy ssh scp git python3 tar sops base64
[[ -f "${SOPS_AGE_KEY_FILE:-$HOME/.config/sops/age/keys.txt}" ]] \
  || die "no age key at ${SOPS_AGE_KEY_FILE:-$HOME/.config/sops/age/keys.txt}; put the owner or recovery key there (or set SOPS_AGE_KEY_FILE)"
ensure_galaxy
if [[ -n "$ROOT_KEY" ]]; then
  ROOT_KEY="${ROOT_KEY/#\~/$HOME}"
  [[ -f "$ROOT_KEY" ]] || die "--root-key: no file at $ROOT_KEY"
fi
ok "recovery set: SOPS (secrets/)  ->  new box: $NEW_IP"

# --- 1/10 the recovery set -------------------------------------------------
stage "1/10 Recover the inventory and restic configuration"
if [[ -f .restore-decrypted ]]; then
  skip "recovery set already placed this rebuild (.restore-decrypted)"
elif [[ "$DRY_RUN" == "1" ]]; then
  if [[ -f ansible/inventory.yml ]]; then
    info "[dry-run] would build ansible/hosts from ansible/inventory.yml and secrets/host/vars.env.sops (rebuild settings), and decrypt secrets/backup/*.sops into backup/"
  else
    info "[dry-run] would decrypt secrets/recovery.sops into ansible/hosts and secrets/backup/*.sops into backup/"
  fi
else
  recovery_set_from_sops
  : > .restore-decrypted
fi

# --- 2/10 point inventory at the new IP -----------------------------------
stage "2/10 Retarget inventory + clear stale host key"
# A dry run on a fresh clone has no ansible/hosts yet (stage 1 only says what
# it would decrypt), so it previews from the tracked inventory with the
# rebuild settings and no secrets. The preview file is removed on exit.
if [[ "$DRY_RUN" == "1" && ! -f ansible/hosts ]]; then
  if [[ -f ansible/inventory.yml ]]; then
    PREVIEW_INVENTORY="$(umask 077 && mktemp)"
    python3 -I "$SCRIPT_DIR/inventory-to-ini.py" ansible/inventory.yml /dev/null "$PREVIEW_INVENTORY" --rebuild >/dev/null \
      || die "could not read ansible/inventory.yml for the preview"
    export INVENTORY_FILE="$PREVIEW_INVENTORY"
    info "[dry-run] previewing from ansible/inventory.yml (the secret variables in secrets/host/ are not decrypted)"
  else
    info "[dry-run] ansible/hosts would come from secrets/recovery.sops, which a dry run does not decrypt; the preview stops here"
    exit 0
  fi
fi
require_inventory
HOST_ALIAS="$(inv_host_alias)"
[[ -n "$HOST_ALIAS" ]] || die "no host in the decrypted ansible/hosts"
use_inventory_identity
run inv_set_hostline ansible_host "$NEW_IP"
run ssh-keygen -R "$NEW_IP"
SSH_TARGET="$(inv_get ansible_user)@$NEW_IP"; [[ "$SSH_TARGET" == "@$NEW_IP" ]] && SSH_TARGET="deploy@$NEW_IP"
export SSH_TARGET
# The rebuild below clones /opt/deploy as the connecting account and runs
# ./deploy from its home, which is the default access model with a checkout
# (docs/09). A restricted-mode or release-tree inventory would make it clone
# as admin into a directory the deploy account owns, so stop here and say what
# to change; the settings go back once the box serves.
for flag in deploy_restricted_mode deploy_release_tree; do
  case "$(inv_get "$flag" | tr '[:upper:]' '[:lower:]')" in
    true|yes|1)
      die "ansible/hosts sets $flag. restore.sh rebuilds in the default access model with a checkout at /opt/deploy: set deploy_restricted_mode and deploy_release_tree to false and ansible_user=deploy for the rebuild, then restore them and run site-quick.yml as admin once the box serves (scaffold/docs/09-recovery.md)." ;;
  esac
done
[[ "$SSH_TARGET" == "deploy@$NEW_IP" ]] || die "ansible_user is '${SSH_TARGET%@*}'; restore.sh clones /opt/deploy and runs ./deploy as the deploy account, so set ansible_user=deploy for the rebuild (scaffold/docs/09-recovery.md)."
ok "host $HOST_ALIAS -> $NEW_IP (ssh as $SSH_TARGET${SSH_IDENTITY:+ with $SSH_IDENTITY})"

# --- 3/10 bootstrap (prompt #2) -------------------------------------------
stage "3/10 Bootstrap the fresh box"
if deploy_reachable; then
  skip "connect user reachable with sudo — bootstrap already done"
elif [[ -n "$ROOT_KEY" ]]; then
  # The root key replaces the inventory's key for this play only. The deploy
  # account must still get the deploy key: the inventory's
  # deploy_user_public_key when it sets one, or else the public half of the
  # inventory's key, which the deploy-user role would otherwise look up
  # beside the root key.
  deploy_pub=""
  if [[ -z "$(inv_get deploy_user_public_key)" ]]; then
    deploy_pub="${SSH_IDENTITY:-$HOME/.ssh/id_ed25519}.pub"
    [[ -f "$deploy_pub" ]] || die "no $deploy_pub: bootstrap installs it for the deploy account"
  fi
  if [[ "$DRY_RUN" == "1" ]]; then
    what="$deploy_pub"; [[ -n "$what" ]] || what="deploy_user_public_key from the inventory"
    info "[dry-run] would run bootstrap.yml as root with $ROOT_KEY against $NEW_IP, installing $what for deploy"
  else
    extra="$(umask 077 && mktemp)"
    python3 -I -c '
import json, sys
v = {"ansible_ssh_private_key_file": sys.argv[1]}
if sys.argv[2]:
    v["deploy_user_public_key"] = open(sys.argv[2]).read().strip()
json.dump(v, open(sys.argv[3], "w"))' "$ROOT_KEY" "$deploy_pub" "$extra"
    rc=0; ans scaffold/ansible/bootstrap.yml -e "@$extra" || rc=$?
    rm -f "$extra"
    ((rc == 0)) || die "bootstrap.yml failed (exit $rc)"
  fi
elif [[ "$DRY_RUN" == "1" ]]; then
  info "[dry-run] would run bootstrap.yml --ask-pass against $NEW_IP"
else
  ans scaffold/ansible/bootstrap.yml --ask-pass
fi

# --- 4/10 site hardening ---------------------------------------------------
stage "4/10 Site hardening (full first-run)"
if [[ "$DRY_RUN" == "1" ]] && ! deploy_reachable; then
  info "[dry-run] would run site-first-run.yml"
elif remote_test 'sudo test -f /var/lib/aide/aide.db'; then
  skip "AIDE DB present — hardening already applied"
else
  ans scaffold/ansible/site-first-run.yml
fi

# --- 5/10 /opt/deploy clone + secrets --------------------------------------
stage "5/10 /opt/deploy clone + secrets"
if remote_test 'test -d /opt/deploy/.git'; then
  skip "/opt/deploy already a clone"
else
  origin="$(git remote get-url origin 2>/dev/null || true)"
  if [[ -z "$origin" && "$DRY_RUN" == "1" ]]; then
    info "[dry-run] would clone the origin remote into /opt/deploy, once this clone has one"
  else
    [[ -n "$origin" ]] || die "no git 'origin' remote — cannot clone /opt/deploy"
    clone_url="$(github_ssh_url "$origin")"
    ensure_deploy_key "$clone_url"
    run_box "git clone --recurse-submodules $clone_url /opt/deploy"
  fi
fi
# The box renders its own env files from secrets/ at deploy, once they are
# encrypted to its new server key; that commit has to be on main first.
if [[ "$DRY_RUN" == "1" ]]; then
  info "[dry-run] would re-key secrets/ to the new server key, commit, and wait for that commit on main"
else
  rekey_secrets_to_box
  if ! secrets_on_main "$SERVER_AGE_PUB"; then
    warn "the re-key commit is not on main yet. Push it (a PR if main is protected), merge, then re-run this same command; the stages so far skip."
    warn "  git push origin HEAD:restore/rekey-$NEW_IP"
    exit 2
  fi
  ok "the re-key commit is on main; the deploy stage can render on the box"
fi

# --- 6/10 backups (restic) -------------------------------------------------
# On a SOPS server the backup role installs restic, the scripts and the
# timers, but not /etc/restic: the first deploy renders it from
# secrets/backup/ with the box's own key (docs/13). So the configuration is
# checked after the deploy, not here.
stage "6/10 Install restic and the backup units"
ans ansible/backup.yml

# --- 7/10 deploy the stack (Postgres must be up before data restore) -------
stage "7/10 Deploy the stack (./deploy)"
run_box './deploy'
if [[ "$DRY_RUN" != "1" ]]; then
  remote_test 'sudo test -f /etc/restic/config.env' \
    || die "/etc/restic/config.env is missing after the deploy, so there is nothing to restore from. The deploy renders it from secrets/backup/config.env.sops; check that the file exists on main and that the deploy rendered the secrets."
  ok "restic configuration in place"
fi

# --- 8/10 restore data from restic (disaster mode) -------------------------
stage "8/10 Restore data from backups"
if [[ "$FORCE_DATA" != "1" ]] && remote_test 'test -f /opt/deploy/.restore-data-done'; then
  skip "data already restored this rebuild (--force-data to repeat)"
elif [[ "$DRY_RUN" == "1" ]]; then
  info "[dry-run] would run: sudo RESTORE_NO_CONFIRM=true /opt/backup/restore.sh (restore ALL)"
else
  info "restoring all services from the latest snapshots..."
  run_box 'sudo RESTORE_NO_CONFIRM=true /opt/backup/restore.sh && touch /opt/deploy/.restore-data-done'
  ok "data restored"
fi

# --- 9/10 DNS cutover (manual bookend) ------------------------------------
stage "9/10 DNS cutover (manual)"
info "Point DNS at $NEW_IP (lower TTLs ahead of time for a faster switch):"
info "  - the apex + app subdomains -> $NEW_IP"
info "Then confirm the dead-man's switch + ntfy alerts reference the NEW host."

# --- 10/10 verify ----------------------------------------------------------
stage "10/10 Verify (smoke --strict)"
if [[ "$DRY_RUN" == "1" ]]; then
  info "[dry-run] would run: scripts/post-provision-smoke-test.sh $SSH_TARGET --require-backup --strict${SSH_IDENTITY:+ --identity $SSH_IDENTITY}"
else
  bash scripts/post-provision-smoke-test.sh "$SSH_TARGET" --require-backup --strict ${SSH_IDENTITY:+--identity "$SSH_IDENTITY"} || \
    warn "smoke test reported issues — review above (some checks depend on DNS cutover)."
fi

stage "Done"
ok "Rebuild complete. Record the time-to-serving in scaffold/docs/09-recovery.md (RTO log)."
