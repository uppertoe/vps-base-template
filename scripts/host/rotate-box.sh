#!/usr/bin/env bash
# rotate-box.sh -- the box's side of credential rotation (docs/credential-rotation.md).
#
# scripts/server/rotate.py on the laptop runs this over SSH, as root, from the
# deployed release:
#
#   ssh <box> sudo -n bash /opt/deploy/scaffold/scripts/host/rotate-box.sh <op> [args]
#
# Root therefore runs only the reviewed scaffold the box itself verified and
# exported (docs/15). Every secret arrives on stdin, one per line, and is held
# in shell variables and pipes: none is written to disk, placed in an argument
# list (auditd records arguments, docs/16) or printed. What comes back is a
# word, a key ID, a salted digest, or a token the box has just minted.
#
#   status                              live=, held=, deploy_state=, deploy_result=
#   deploy-start                        start auto-deploy.service, without waiting
#   container-digest <svc> <KEY> <salt> sha256(salt + value) of KEY in the running
#                                       container's environment, or "absent"
#   restic-digest <svc> <salt>          the same for RESTIC_PASSWORD in
#                                       /etc/restic/services/<svc>.env
#   restic-try <svc>                    stdin: password. "opens <key-id>" or "refused"
#   restic-add <svc>                    stdin: a password that opens; the new one
#   restic-remove <svc>                 stdin: the new password; the old one
#   restic-backed-up <svc>              "yes" when a backup of <svc> has succeeded
#                                       since its settings file last changed
#   ntfy-check <svc> <user> password|token   stdin: the secret. accepted|refused
#   ntfy-password <svc> <user>          stdin: the new password
#   ntfy-token-add <svc> <user> <label> prints the new token
#   ntfy-token-revoke <svc> <user>      stdin: the token to revoke
#   pg-check <svc> <role> <database>    stdin: password. accepted|refused|unknown
#   pg-sync <svc> <role> <database> [<VAR>]   make the role accept the live
#                                       release's password (after a rollback)
#   notify <priority> <title>           stdin: the message; sent with vps-notify
#
# The paths can be moved for the test harness only (VPS_ROTATE_*); sudo resets
# the environment, so on a box they are the defaults.
set -euo pipefail
umask 077
export PATH=${VPS_ROTATE_TEST_PATH:+$VPS_ROTATE_TEST_PATH:}/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

DEPLOY_DIR="${VPS_ROTATE_DEPLOY_DIR:-/opt/deploy}"
RESTIC_DIR="${VPS_ROTATE_RESTIC_DIR:-/etc/restic}"
STAMP_DIR="${VPS_ROTATE_STAMP_DIR:-/var/lib/vps-backup/success}"
NTFY_URL="${VPS_ROTATE_NTFY_URL:-http://127.0.0.1:8080}"
PROJECT=deploy

die() { echo "rotate-box: $*" >&2; exit 1; }
name_ok() { [[ "$1" =~ ^[a-z0-9][a-z0-9_.-]*$ ]] || die "'$1' is not a service or user name"; }
key_ok() { [[ "$1" =~ ^[A-Z][A-Z0-9_]*$ ]] || die "'$1' is not a setting name"; }
salt_ok() { [[ "$1" =~ ^[0-9a-f]{32}$ ]] || die "the salt must be 32 hex characters"; }
# read_secret: print one line of stdin (for a command substitution, so the
# value stays in a variable); an empty value is refused. bash reads a pipe a
# byte at a time, so each call takes exactly one line.
read_secret() {
  local v=""
  IFS= read -r v || [[ -n "$v" ]] || die "expected a value on stdin"
  [[ -n "$v" ]] || die "an empty value was given on stdin"
  printf '%s' "$v"
}
digest() { printf '%s%s' "$1" "$2" | sha256sum | cut -d' ' -f1; }

container_of() {
  local c
  c="$(docker ps -q --filter "label=com.docker.compose.project=$PROJECT" \
        --filter "label=com.docker.compose.service=$1" | head -n1)"
  [[ -n "$c" ]] || die "no running container for the service $1"
  printf '%s' "$c"
}

# restic_env SERVICE: export the repository settings the backup itself uses.
# Both files are rendered from the reviewed commit, root-only, and backup.sh
# sources them the same way. RESTIC_PASSWORD is dropped: each call below
# names its password explicitly through a pipe.
restic_env() {
  local f="$RESTIC_DIR/services/$1.env"
  [[ -f "$f" ]] || die "no backup settings for the service $1 ($f)"
  set -a
  # shellcheck source=/dev/null
  [[ -f "$RESTIC_DIR/config.env" ]] && source "$RESTIC_DIR/config.env"
  # shellcheck source=/dev/null
  source "$f"
  set +a
  unset RESTIC_PASSWORD RESTIC_PASSWORD_FILE RESTIC_PASSWORD_COMMAND
  [[ -n "${RESTIC_REPOSITORY:-}" ]] || die "RESTIC_REPOSITORY is not set for the service $1"
  export XDG_CACHE_HOME="${XDG_CACHE_HOME:-/var/cache/restic}" HOME="${HOME:-/root}"
}

# restic_current PASSWORD: the ID of the key that PASSWORD opens, or nothing.
restic_current() {
  local json
  json="$(restic --no-cache --password-file <(printf '%s' "$1") key list --json 2>/dev/null)" || return 0
  printf '%s' "$json" | python3 -I -c '
import json, sys
for k in json.load(sys.stdin):
    if k.get("current"):
        print(k["id"]); break'
}
restic_count() {
  restic --no-cache --password-file <(printf '%s' "$1") key list --json 2>/dev/null \
    | python3 -I -c 'import json, sys; print(len(json.load(sys.stdin)))'
}

# ntfy_check USER MODE SECRET: accepted when the on-box ntfy signs USER in.
# The credential goes to curl as a config file on stdin, never in argv.
ntfy_check() {
  local cfg body
  if [[ "$2" == password ]]; then
    cfg="user = \"$1:$3\""
  else
    cfg="header = \"Authorization: Bearer $3\""
  fi
  if body="$(printf '%s\n' "$cfg" | curl -fsS --max-time 10 -K - "$NTFY_URL/v1/account" 2>/dev/null)" \
     && printf '%s' "$body" | python3 -I -c 'import json, sys; sys.exit(0 if json.load(sys.stdin).get("username") == sys.argv[1] else 1)' "$1"; then
    echo accepted
  else
    echo refused
  fi
}

op="${1:-}"; shift || true
case "$op" in
  status)
    live="$(vps-release current 2>/dev/null || echo none)"
    held="$(vps-release held 2>/dev/null || true)"
    echo "live=${live:-none}"
    echo "held=${held:-none}"
    echo "deploy_state=$(systemctl show -p ActiveState --value auto-deploy.service 2>/dev/null || echo unknown)"
    echo "deploy_result=$(systemctl show -p Result --value auto-deploy.service 2>/dev/null || echo unknown)"
    [[ -L "$DEPLOY_DIR" ]] && echo "release_tree=yes" || echo "release_tree=no"
    ;;
  deploy-start)
    # auto-deploy fetches, deploys the tip unless it is held after a rollback,
    # and announces the result; --no-block keeps a dropped SSH session from
    # ending the deploy part-way.
    systemctl start --no-block auto-deploy.service
    echo started
    ;;
  container-digest)
    (( $# == 3 )) || die "usage: container-digest <service> <KEY> <salt>"
    name_ok "$1"; key_ok "$2"; salt_ok "$3"
    c="$(container_of "$1")"
    found=0 value=""
    while IFS= read -r line; do
      if [[ "$line" == "$2="* ]]; then value="${line#*=}"; found=1; fi
    done < <(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$c")
    if (( found )); then digest "$3" "$value"; else echo absent; fi
    ;;
  restic-digest)
    (( $# == 2 )) || die "usage: restic-digest <service> <salt>"
    name_ok "$1"; salt_ok "$2"
    f="$RESTIC_DIR/services/$1.env"
    [[ -f "$f" ]] || { echo absent; exit 0; }
    # shellcheck source=/dev/null
    value="$(set +u; set -a; source "$f" >/dev/null 2>&1; printf '%s' "${RESTIC_PASSWORD:-}")"
    if [[ -n "$value" ]]; then digest "$2" "$value"; else echo absent; fi
    ;;
  restic-try)
    (( $# == 1 )) || die "usage: restic-try <service>"
    name_ok "$1"; restic_env "$1"; pw="$(read_secret)"
    id="$(restic_current "$pw")"
    if [[ -n "$id" ]]; then echo "opens $id"; else echo refused; fi
    ;;
  restic-add)
    (( $# == 1 )) || die "usage: restic-add <service>"
    name_ok "$1"; restic_env "$1"; current="$(read_secret)"; new="$(read_secret)"
    if [[ -n "$(restic_current "$new")" ]]; then echo "present"; exit 0; fi
    [[ -n "$(restic_current "$current")" ]] || die "neither password opens the repository of $1; nothing changed"
    restic --no-cache --password-file <(printf '%s' "$current") key add \
      --new-password-file <(printf '%s' "$new") --host "$(hostname)" --user "rotate-$1" >/dev/null 2>&1 \
      || die "restic key add failed for $1; the existing key is unchanged"
    [[ -n "$(restic_current "$new")" ]] || die "the new key was added but does not open the repository of $1"
    echo added
    ;;
  restic-remove)
    (( $# == 1 )) || die "usage: restic-remove <service>"
    name_ok "$1"; restic_env "$1"; new="$(read_secret)"; old="$(read_secret)"
    new_id="$(restic_current "$new")"
    [[ -n "$new_id" ]] || die "the new password does not open the repository of $1; the old key stays"
    old_id="$(restic_current "$old")"
    if [[ -z "$old_id" ]]; then echo "absent"; exit 0; fi
    # Never the key in use, never the last key.
    [[ "$old_id" != "$new_id" ]] || die "the old and new passwords open the same key; nothing removed"
    count="$(restic_count "$new")"
    if ! [[ "$count" =~ ^[0-9]+$ ]] || (( count < 2 )); then
      die "the repository of $1 has only one key; nothing removed"
    fi
    restic --no-cache --password-file <(printf '%s' "$new") key remove "$old_id" >/dev/null 2>&1 \
      || die "restic key remove failed for $1; the old key is still valid"
    [[ -z "$(restic_current "$old")" ]] || die "the old key of $1 still opens the repository after removal"
    echo removed
    ;;
  restic-backed-up)
    (( $# == 1 )) || die "usage: restic-backed-up <service>"
    name_ok "$1"
    f="$RESTIC_DIR/services/$1.env"
    [[ -f "$f" ]] || die "no backup settings for the service $1"
    # vps-deploy waits for backup.service before it renders, so a success
    # stamped after the file changed came from a run that read the new file.
    stamp="$(cat "$STAMP_DIR/$1" 2>/dev/null || echo 0)"
    [[ "$stamp" =~ ^[0-9]+$ ]] || stamp=0
    if (( stamp > $(stat -c %Y "$f") )); then echo yes; else echo no; fi
    ;;
  ntfy-check)
    (( $# == 3 )) || die "usage: ntfy-check <service> <user> password|token"
    name_ok "$1"; name_ok "$2"; [[ "$3" == password || "$3" == token ]] || die "mode must be password or token"
    s="$(read_secret)"
    ntfy_check "$2" "$3" "$s"
    ;;
  ntfy-password)
    (( $# == 2 )) || die "usage: ntfy-password <service> <user>"
    name_ok "$1"; name_ok "$2"; pw="$(read_secret)"
    c="$(container_of "$1")"
    printf '%s\n' "$pw" | docker exec -i "$c" sh -c 'IFS= read -r p; NTFY_PASSWORD="$p" exec ntfy user change-pass "$1"' sh "$2" >/dev/null 2>&1 \
      || die "ntfy refused the password change for $2; the old password stands"
    [[ "$(ntfy_check "$2" password "$pw")" == accepted ]] || die "ntfy does not accept the new password for $2"
    echo changed
    ;;
  ntfy-token-add)
    (( $# == 3 )) || die "usage: ntfy-token-add <service> <user> <label>"
    name_ok "$1"; name_ok "$2"; [[ "$3" =~ ^[a-z0-9-]{1,40}$ ]] || die "the label must be lower case, digits and hyphens"
    c="$(container_of "$1")"
    out="$(docker exec "$c" ntfy token add --label "$3" "$2" 2>&1)" || die "ntfy could not create a token for $2"
    tok="$(printf '%s' "$out" | grep -oE 'tk_[A-Za-z0-9]{29}' | head -n1 || true)"
    [[ -n "$tok" ]] || die "ntfy created no recognisable token for $2"
    printf '%s\n' "$tok"
    ;;
  ntfy-token-revoke)
    (( $# == 2 )) || die "usage: ntfy-token-revoke <service> <user>"
    name_ok "$1"; name_ok "$2"; tok="$(read_secret)"
    [[ "$tok" =~ ^tk_[A-Za-z0-9]{29}$ ]] || die "the value on stdin is not an ntfy token"
    if [[ "$(ntfy_check "$2" token "$tok")" != accepted ]]; then echo absent; exit 0; fi
    # DELETE /v1/account/token removes the token that authenticated the call.
    printf 'header = "Authorization: Bearer %s"\n' "$tok" \
      | curl -fsS --max-time 10 -X DELETE -K - "$NTFY_URL/v1/account/token" >/dev/null 2>&1 \
      || die "ntfy refused to revoke the old token for $2; it is still valid"
    [[ "$(ntfy_check "$2" token "$tok")" == refused ]] || die "the old token for $2 still signs in after revocation"
    echo revoked
    ;;
  pg-check)
    (( $# == 3 )) || die "usage: pg-check <service> <role> <database>"
    pw="$(read_secret)"
    printf '%s\n' "$pw" | COMPOSE_PROJECT_NAME="$PROJECT" bash "$DEPLOY_DIR/scaffold/docker/pg-password-sync.sh" --check "$1" "$2" "$3"
    ;;
  pg-sync)
    (( $# == 3 || $# == 4 )) || die "usage: pg-sync <service> <role> <database> [<VAR>]"
    cd "$DEPLOY_DIR"
    COMPOSE_PROJECT_NAME="$PROJECT" bash "$DEPLOY_DIR/scaffold/docker/pg-password-sync.sh" "$@"
    ;;
  notify)
    (( $# == 2 )) || die "usage: notify <priority> <title>"
    [[ "$1" =~ ^(min|low|default|high|urgent)$ ]] || die "unknown priority $1"
    body="$(head -c 3500)"
    vps-notify "$2" "$body" "$1" key || true
    echo sent
    ;;
  *)
    die "unknown operation '${op}' (see the header of this script)"
    ;;
esac
