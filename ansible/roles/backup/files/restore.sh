#!/usr/bin/env bash
# =============================================================================
# restore.sh — Restore one or more services from Restic snapshots.
# =============================================================================
#
# USAGE
#   restore.sh [--service NAME]... [OPTIONS]
#
#   --service NAME   Service to restore. Can be repeated. Omit to restore ALL
#                    services (disaster-recovery mode).
#   --snapshot ID    Restic snapshot ID for the database restore (default: latest).
#                    Only valid when restoring a single service.
#   --target DB      Restore the database into this name instead of the live
#                    database. Safe for testing without touching production.
#                    Only valid when restoring a single service.
#   --list           List available snapshots for a service and exit.
#                    Requires exactly one --service.
#   --dry-run        Print commands without executing.
#   --no-files       Restore the database only; skip the BACKUP_PATHS file
#                    snapshot (which would otherwise be restored to /). Used by
#                    restore-drill.sh so a DB-only drill never touches live files.
#   --gateway-ledger-dir DIR
#                    After a host rebuild: DIR/<guard volume>/revocations.jsonl
#                    is the newest off-host copy of a sign-in gateway's record
#                    of removals (scaffold restore.sh extracts it from the log
#                    archive). It replaces the guard's ledger before the
#                    gateway starts on the restored database. See SIGN-IN
#                    GATEWAY below.
#
# CONFIGURATION
#   Global config:   $BACKUP_CONFIG_DIR/config.env     (default: /etc/restic/config.env)
#   Per-service:     $BACKUP_CONFIG_DIR/services/NAME.env
#
# SAFETY
#   When restoring to the live database, the script prints a warning and
#   requires interactive confirmation unless RESTORE_NO_CONFIRM=true is set.
#   Keep the PostgreSQL container running for restore.sh to use via docker exec.
#   Stop app containers and any other clients first so the live database has
#   no active connections before the script tries to rename it for rollback.
#
# FILE PATHS
#   If a service config sets BACKUP_PATHS, the most recent file snapshot
#   (tagged SERVICE_NAME-files) is restored to / after the database restore.
#   --snapshot does not apply to file restores; always uses latest.
#
# FILES-ONLY SERVICES
#   When a service config has DB_NAME empty (or unset), the service is treated
#   as files-only — only BACKUP_PATHS are restored, the DB rollback machinery
#   is skipped, and --target / --snapshot are rejected (they only apply to DB).
#
# SIGN-IN GATEWAY (docs/09, "The gateway after a restore")
#   A service whose BACKUP_PATHS lie in the data volume of a gateway, a compose
#   service that sets RESTORE_GUARD_DIR, is restored so that the gateway signs
#   everyone out and repeats the removals made since the backup:
#     1. docker compose stop <gateway>, holding the deploy lock throughout;
#     2. the database's -wal, -shm and -journal files are removed, and the
#        files are restored;
#     3. with --gateway-ledger-dir, the ledger copy replaces
#        <guard volume>/_data/ledger/revocations.jsonl (the guard's generation
#        file is never written);
#     4. docker compose run --rm --no-deps <gateway> -after-restore;
#     5. docker compose up -d <gateway>, then -check-revocations once it is
#        healthy, which must pass.
#   Only a restore of the live files does this: never with --no-files,
#   --target or --dry-run, so never in restore-drill.sh. The compose project is
#   the deployed release (RESTORE_DEPLOY_DIR, default /opt/deploy).
#
# EXAMPLES
#   # Restore one service (interactive confirmation for live DB)
#   restore.sh --service myapp
#
#   # Safe test restore into an alternate database
#   restore.sh --service myapp --target myapp_restore_test
#
#   # Restore from a specific snapshot
#   restore.sh --service myapp --snapshot abc1234
#
#   # Restore two services
#   restore.sh --service myapp --service planka
#
#   # Restore everything (disaster recovery)
#   restore.sh
#
#   # List available snapshots
#   restore.sh --service myapp --list
# =============================================================================

set -eEuo pipefail  # -E: ERR trap inherited by functions (required for rollback)

# ---------------------------------------------------------------------------
# Arguments
# ---------------------------------------------------------------------------

SERVICE_NAMES=()
SNAPSHOT="latest"
TARGET_DB_ARG=""
LIST_ONLY=false
DRY_RUN=false
NO_FILES=false
GATEWAY_LEDGER_DIR=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --service)  [[ -n "${2:-}" ]] || { echo "--service requires a NAME argument" >&2; exit 1; }
                SERVICE_NAMES+=("$2"); shift 2 ;;
    --snapshot) SNAPSHOT="$2";     shift 2 ;;
    --target)   TARGET_DB_ARG="$2"; shift 2 ;;
    --list)     LIST_ONLY=true;    shift ;;
    --dry-run)  DRY_RUN=true;      shift ;;
    --no-files) NO_FILES=true;     shift ;;
    --gateway-ledger-dir)
                [[ -n "${2:-}" && -d "${2:-}" ]] || { echo "--gateway-ledger-dir requires a directory" >&2; exit 1; }
                GATEWAY_LEDGER_DIR="$2"; shift 2 ;;
    *)
      echo "Unknown argument: $1" >&2
      echo "Usage: $0 [--service NAME]... [--snapshot ID] [--target DB] [--list] [--dry-run] [--no-files] [--gateway-ledger-dir DIR]" >&2
      exit 1
      ;;
  esac
done

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

CONFIG_DIR="${BACKUP_CONFIG_DIR:-/etc/restic}"
GLOBAL_CONFIG="$CONFIG_DIR/config.env"
SERVICES_DIR="$CONFIG_DIR/services"
RESTIC_CACHE_DIR="${RESTIC_CACHE_DIR:-/var/cache/restic}"

if [[ -f "$GLOBAL_CONFIG" ]]; then
  set -a
  # shellcheck source=/dev/null
  source "$GLOBAL_CONFIG"
  set +a
fi

export XDG_CACHE_HOME="${XDG_CACHE_HOME:-$RESTIC_CACHE_DIR}"
export HOME="${HOME:-/root}"

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

log()  { echo "[$(date -u +%H:%M:%SZ)] $*"; }
info() { log "INFO  $*"; }
warn() { log "WARN  $*"; }
die()  { log "ERROR $*" >&2; exit 1; }

run() {
  if "$DRY_RUN"; then
    echo "DRY-RUN: $*"
  else
    "$@"
  fi
}

# place_sqlite_copies SERVICE moves the consistent SQLite copies that
# backup.sh staged (SQLITE_STAGING_DIR/<service>/<original path>) back to their
# original paths, keeping the existing file's owner and mode, and removes any
# stale -wal/-shm/-journal beside them so SQLite cannot replay an old log
# onto the restored database.
place_sqlite_copies() {
  local stage="${SQLITE_STAGING_DIR:-/var/lib/vps-backup/sqlite}/$1"
  [[ -d "$stage" ]] || return 0
  python3 - "$stage" <<'PY'
import os, shutil, sys
stage = os.path.abspath(sys.argv[1])
for root, _, files in os.walk(stage):
    for name in files:
        src = os.path.join(root, name)
        dest = src[len(stage):]
        parent = os.path.dirname(dest)
        os.makedirs(parent, exist_ok=True)
        ref = dest if os.path.exists(dest) else parent
        st = os.stat(ref)
        tmp = dest + ".restore-tmp"
        shutil.copyfile(src, tmp)
        os.chmod(tmp, (st.st_mode & 0o777) if ref == dest else 0o644)
        try:
            os.chown(tmp, st.st_uid, st.st_gid)
        except PermissionError:
            pass
        for side in ("-wal", "-shm", "-journal"):
            if os.path.exists(dest + side):
                os.remove(dest + side)
        os.replace(tmp, dest)
        print("placed " + dest)
PY
  rm -rf -- "$stage"
}

resolve_container_name() {
  local requested="$1"

  if docker inspect "$requested" >/dev/null 2>&1; then
    echo "$requested"
    return 0
  fi

  local -a matches=()
  local name=""
  while IFS= read -r name; do
    [[ -n "$name" ]] || continue
    case "$name" in
      "$requested"|"$requested"-*|*"-$requested"|*"-$requested-"*)
        matches+=("$name")
        ;;
    esac
  done < <(docker ps -a --format '{{.Names}}')

  if [[ ${#matches[@]} -eq 1 ]]; then
    echo "${matches[0]}"
    return 0
  fi

  if [[ ${#matches[@]} -gt 1 ]]; then
    warn "[$requested] Multiple container matches found: ${matches[*]}"
    return 1
  fi

  warn "[$requested] No matching Docker container found."
  return 1
}

container_is_running() {
  local container_name="$1"
  [[ "$(docker inspect --format '{{.State.Running}}' "$container_name" 2>/dev/null || echo 'false')" == "true" ]]
}

# ---------------------------------------------------------------------------
# The sign-in gateway (see SIGN-IN GATEWAY above)
# ---------------------------------------------------------------------------

VOLUMES_DIR="${BACKUP_DOCKER_VOLUMES_DIR:-/var/lib/docker/volumes}"
VOLUMES_DIR="${VOLUMES_DIR%/}"
RESTORE_DEPLOY_DIR="${RESTORE_DEPLOY_DIR:-/opt/deploy}"
RESTORE_DEPLOY_LOCK="${RESTORE_DEPLOY_LOCK:-/run/vps-deploy.lock}"
RESTORE_GUARD_OWNER="${RESTORE_GUARD_OWNER:-65532:65532}"
GATEWAY_HEALTH_WAIT="${GATEWAY_HEALTH_WAIT:-180}"
# The gateway being restored, while it is stopped; read by _gateway_on_exit.
GATEWAY_STOPPED=""

# compose ARGS...: docker compose on the deployed release, as vps-deploy runs
# it (the real directory, the fixed project name). RESTORE_COMPOSE replaces
# "docker compose" in tests.
compose() {
  local dir
  dir="$(cd -P "$RESTORE_DEPLOY_DIR" 2>/dev/null && pwd)" || return 1
  # shellcheck disable=SC2086  # RESTORE_COMPOSE is a command and its words
  (cd "$dir" && COMPOSE_PROJECT_NAME=deploy ${RESTORE_COMPOSE:-docker compose} "$@")
}

# gateways: one line per compose service that sets RESTORE_GUARD_DIR,
# "service TAB guard-volume TAB data-volume..." with Docker's volume names.
# Only names are printed: the configuration holds the gateway's secrets.
gateways() {
  compose config --format json 2>/dev/null | python3 -c '
import json, sys
try:
    cfg = json.load(sys.stdin)
except ValueError:
    sys.exit(1)
vols = cfg.get("volumes") or {}
def real(name):
    v = vols.get(name) or {}
    return v.get("name") or name
for svc, s in sorted((cfg.get("services") or {}).items()):
    env = s.get("environment") or {}
    if isinstance(env, list):
        env = dict(e.split("=", 1) if "=" in e else (e, None) for e in env)
    guard = env.get("RESTORE_GUARD_DIR")
    if not guard:
        continue
    guard = guard.rstrip("/") or "/"
    gvol, data = "", []
    for m in s.get("volumes") or []:
        if m.get("type") != "volume" or not m.get("source"):
            continue
        if (m.get("target") or "").rstrip("/") == guard:
            gvol = real(m["source"])
        else:
            data.append(real(m["source"]))
    print("\t".join([svc, gvol or "-"] + data))
'
}

# gateway_for_paths PATHS: the gateway whose data volume holds one of the
# colon-separated PATHS, as "service TAB guard-volume TAB data-volume", or
# nothing. Warns when the release cannot be read.
gateway_for_paths() {
  local list line p svc gvol vol
  local -a fields
  if ! list="$(gateways)"; then
    case "$1" in
      "$VOLUMES_DIR"/*_data*)
        warn "[$SERVICE_NAME] The deployed release's compose configuration cannot be read in $RESTORE_DEPLOY_DIR, so restore.sh cannot tell whether this is a sign-in gateway. If it is, run its -after-restore by hand before it starts (docs/09, \"The gateway after a restore\")." ;;
    esac
    return 0
  fi
  while IFS= read -r line; do
    [[ -n "$line" ]] || continue
    IFS=$'\t' read -r -a fields <<< "$line"
    svc="${fields[0]}" gvol="${fields[1]}"
    for vol in "${fields[@]:2}"; do
      while IFS= read -r -d: p || [[ -n "$p" ]]; do
        [[ -n "$p" ]] || continue
        p="${p%/}"
        if [[ "$p" == "$VOLUMES_DIR/$vol" || "$p" == "$VOLUMES_DIR/$vol/"* ]]; then
          printf '%s\t%s\t%s\n' "$svc" "$gvol" "$vol"
          return 0
        fi
      done <<< "$1:"
    done
  done <<< "$list"
}

# The deploy lock (vps-deploy's), held from the stop to the start, so that no
# deploy starts the gateway on a half-restored database.
gateway_lock() {
  if ! command -v flock >/dev/null 2>&1; then
    warn "flock is not installed, so the deploy lock is not held during the gateway's restore."
    return 0
  fi
  exec 8>>"$RESTORE_DEPLOY_LOCK" || die "cannot open the deploy lock $RESTORE_DEPLOY_LOCK"
  info "Waiting for the deploy lock ($RESTORE_DEPLOY_LOCK)..."
  flock -w 1800 8 || die "a deploy has held $RESTORE_DEPLOY_LOCK for 30 minutes; nothing has been stopped. Try again once it has finished."
}
gateway_unlock() { exec 8>&- 2>/dev/null || true; }

_gateway_on_exit() {
  [[ -n "$GATEWAY_STOPPED" ]] || return 0
  warn "The sign-in gateway '$GATEWAY_STOPPED' is stopped, and the restore did not finish. Once its data is in place, run these from the deployed release (cd -P /opt/deploy; COMPOSE_PROJECT_NAME=deploy):"
  warn "  docker compose run --rm --no-deps -T $GATEWAY_STOPPED -after-restore"
  warn "  docker compose up -d $GATEWAY_STOPPED"
}
trap '_gateway_on_exit' EXIT

# gateway_stop SERVICE DATA-VOLUME: stop the gateway, and remove its SQLite
# side files, so that a write-ahead log from after the backup is never applied
# to the restored database (a restore leaves files the snapshot lacks).
gateway_stop() {
  local svc="$1" data="$VOLUMES_DIR/$2/_data"
  gateway_lock
  info "[$SERVICE_NAME] Stopping the sign-in gateway '$svc' for the restore..."
  compose stop "$svc" || die "[$SERVICE_NAME] could not stop the gateway '$svc'; nothing has been restored."
  GATEWAY_STOPPED="$svc"
  if [[ -d "$data" ]]; then
    find "$data" -maxdepth 2 -type f \( -name '*.db-wal' -o -name '*.db-shm' -o -name '*.db-journal' \) -print -delete \
      | sed 's/^/  removed /'
  fi
}

# gateway_install_ledger GUARD-VOLUME: after a rebuild, the off-host copy of
# the record of removals replaces the guard's own. Only ledger/ is written,
# never the guard's generation file, and the copy is never merged.
gateway_install_ledger() {
  local gvol="$1" src dst owner group
  [[ -n "$GATEWAY_LEDGER_DIR" ]] || return 0
  src="$GATEWAY_LEDGER_DIR/$gvol/revocations.jsonl"
  if [[ ! -f "$src" ]]; then
    warn "[$SERVICE_NAME] No copy of the ledger for $gvol in $GATEWAY_LEDGER_DIR. The gateway will ask the administrators to repeat every removal made since the backup."
    return 0
  fi
  [[ -d "$VOLUMES_DIR/$gvol/_data" ]] || die "[$SERVICE_NAME] the guard volume $gvol does not exist; deploy the gateway once before the restore."
  dst="$VOLUMES_DIR/$gvol/_data/ledger"
  owner="${RESTORE_GUARD_OWNER%%:*}" group="${RESTORE_GUARD_OWNER##*:}"
  install -o "$owner" -g "$group" -m 700 -d "$dst"
  install -o "$owner" -g "$group" -m 600 "$src" "$dst/revocations.jsonl.restore-tmp"
  mv -f "$dst/revocations.jsonl.restore-tmp" "$dst/revocations.jsonl"
  info "[$SERVICE_NAME] Ledger installed from the off-host copy: $(wc -l < "$dst/revocations.jsonl" | tr -d ' ') lines."
}

# gateway_container_health SERVICE: the gateway's health, or nothing.
gateway_container_health() {
  local id
  id="$(compose ps -q "$1" 2>/dev/null | head -n1)"
  [[ -n "$id" ]] || return 0
  docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{end}}' "$id" 2>/dev/null || true
}

# gateway_finish SERVICE GUARD-VOLUME: mark the restored database, start the
# gateway, and check that every recorded removal holds once it has started.
gateway_finish() {
  local svc="$1" gvol="$2" out rc health waited=0
  [[ "$gvol" == "-" ]] || gateway_install_ledger "$gvol"
  info "[$SERVICE_NAME] Marking the restored database (-after-restore)..."
  rc=0
  out="$(compose run --rm --no-deps -T "$svc" -after-restore 2>&1)" || rc=$?
  printf '%s\n' "$out" | sed 's/^/  /'
  if [[ $rc -ne 0 ]]; then
    if grep -q 'flag provided but not defined' <<< "$out"; then
      # A gateway image from before restore detection: it cannot be told,
      # and starting it is what a restore did before. Said loudly.
      warn "[$SERVICE_NAME] The gateway image predates restore detection, so it cannot sign everyone out after this restore. Sign everyone out from its admin pages, and repeat any removal made since the backup."
    else
      die "[$SERVICE_NAME] -after-restore failed (exit $rc), so the gateway '$svc' has been left stopped."
    fi
  fi
  info "[$SERVICE_NAME] Starting the gateway '$svc'; it signs everyone out and repeats the recorded removals."
  compose up -d "$svc" || die "[$SERVICE_NAME] could not start the gateway '$svc'."
  GATEWAY_STOPPED=""
  gateway_unlock
  while health="$(gateway_container_health "$svc")"; [[ "$health" == starting ]] && (( waited < GATEWAY_HEALTH_WAIT )); do
    sleep 5; waited=$((waited + 5))
  done
  if [[ -n "$health" && "$health" != healthy ]]; then
    warn "[$SERVICE_NAME] The gateway '$svc' is $health after ${waited}s; check its log before relying on the restore."
    return 1
  fi
  rc=0
  out="$(compose run --rm --no-deps -T "$svc" -check-revocations 2>&1)" || rc=$?
  printf '%s\n' "$out" | sed 's/^/  /'
  if [[ $rc -ne 0 ]] && grep -q 'flag provided but not defined' <<< "$out"; then
    warn "[$SERVICE_NAME] The gateway image cannot run -check-revocations."
    return 0
  fi
  if [[ $rc -ne 0 ]]; then
    warn "[$SERVICE_NAME] -check-revocations failed (exit $rc): not every recorded removal holds."
    if grep -qi 'cannot be read' <<< "$out"; then
      warn "[$SERVICE_NAME] Some ledger lines cannot be read. If DATA_ENCRYPTION_KEY was rotated after the copy was made, set DATA_ENCRYPTION_KEY_PREVIOUS to the earlier key in the gateway's settings, deploy, and restore again."
    fi
    return 1
  fi
}

# ---------------------------------------------------------------------------
# Per-service state — updated by restore_service(), read by _rollback_db.
# Not declared local so the ERR trap can access them from any call depth.
# ---------------------------------------------------------------------------

ROLLBACK_DB=""
TARGET_DB=""
SERVICE_NAME=""
CONTAINER_NAME=""
DB_NAME=""
DB_USER=""
DB_PASSWORD=""
RESTIC_REPOSITORY=""
RESTIC_PASSWORD=""
STDIN_FILENAME=""
BACKUP_PATHS=""

# ---------------------------------------------------------------------------
# PostgreSQL helpers (via docker exec)
# ---------------------------------------------------------------------------

_psql_admin() {
  # Admin operations (CREATE/DROP/ALTER DATABASE). No stdin needed.
  docker exec -e PGPASSWORD="${DB_PASSWORD:-}" "$CONTAINER_NAME" \
    psql --username "$DB_USER" --no-password "$@" < /dev/null
}

_psql_app() {
  # App user queries. Uses -i so stdin can be piped (e.g. SQL dump from restic).
  docker exec -e PGPASSWORD="${DB_PASSWORD:-}" -i "$CONTAINER_NAME" \
    psql --username "$DB_USER" --no-password "$@"
}

db_exists() {
  local db="$1"
  _psql_admin --tuples-only \
    --command "SELECT 1 FROM pg_database WHERE datname='$db'" \
    postgres 2>/dev/null | grep -q 1
}

# ---------------------------------------------------------------------------
# Rollback trap
# ---------------------------------------------------------------------------
# If restore fails after the original database was renamed, this trap drops
# the partial restore and renames the original back.
# Uses script-level globals set by restore_service().

_rollback_db() {
  trap - ERR
  [[ -n "$ROLLBACK_DB" ]] || return 0

  warn "Restore failed — rolling back '$TARGET_DB' to pre-restore state..."

  _psql_admin postgres \
    --command "DROP DATABASE IF EXISTS \"$TARGET_DB\";" 2>/dev/null || true

  if db_exists "$ROLLBACK_DB"; then
    _psql_admin postgres \
      --command "ALTER DATABASE \"$ROLLBACK_DB\" RENAME TO \"$TARGET_DB\";"
    warn "Rollback complete — '$TARGET_DB' is back to its pre-restore state."
  else
    warn "Rollback source '$ROLLBACK_DB' not found — manual recovery required."
    warn "  Recover with: ALTER DATABASE \"$ROLLBACK_DB\" RENAME TO \"$TARGET_DB\";"
  fi
}

trap '_rollback_db' ERR

# ---------------------------------------------------------------------------
# Confirm destructive operations
# ---------------------------------------------------------------------------

confirm_destructive() {
  local target="$1" real="$2"
  [[ "$target" == "$real" ]] || return 0

  if [[ "${RESTORE_NO_CONFIRM:-false}" == "true" ]]; then
    warn "RESTORE_NO_CONFIRM=true — skipping confirmation prompt."
    return 0
  fi

  echo ""
  echo "  ╔══════════════════════════════════════════════════════════╗"
  echo "  ║              ⚠  DESTRUCTIVE OPERATION  ⚠                ║"
  echo "  ║                                                          ║"
  printf "  ║  You are about to overwrite the database '%s'.\n" "$target"
  echo "  ║  ALL EXISTING DATA WILL BE REPLACED.                     ║"
  echo "  ║                                                          ║"
  printf "  ║  Snapshot: %s\n" "$SNAPSHOT"
  echo "  ║                                                          ║"
  echo "  ║  To restore safely without this prompt, use --target     ║"
  echo "  ║  with a different database name, verify the data, then   ║"
  echo "  ║  swap databases manually.                                ║"
  echo "  ╚══════════════════════════════════════════════════════════╝"
  echo ""
  read -r -p "  Type the database name to confirm: " confirmation

  [[ "$confirmation" == "$target" ]] || die "Confirmation did not match — aborting."
}

log_live_restore_prereqs() {
  local target="$1" real="$2"
  [[ "$target" == "$real" ]] || return 0

  warn "Live restore prerequisites:"
  warn "  - Keep the PostgreSQL container running for docker exec."
  warn "  - Stop app containers and any other database clients first."
  warn "  - Restore will fail if the live database still has active sessions."
}

# ---------------------------------------------------------------------------
# Per-service restore
# ---------------------------------------------------------------------------

restore_service() {
  local env_file="$1"
  local resolved_container_name=""

  # Reset per-service state. Not declared local — _rollback_db must see these.
  ROLLBACK_DB=""
  SERVICE_NAME="" CONTAINER_NAME="" DB_NAME="" DB_USER="" DB_PASSWORD=""
  RESTIC_REPOSITORY="" RESTIC_PASSWORD="" STDIN_FILENAME="" BACKUP_PATHS=""

  [[ -f "$env_file" ]] || { warn "Service config not found: $env_file"; return 1; }

  # shellcheck source=/dev/null
  source "$env_file"

  # Files-only mode: triggered by an empty (or unset) DB_NAME.
  local files_only="false"
  if [[ -z "${DB_NAME:-}" ]]; then
    files_only="true"
  fi

  # Validate required variables.
  local var missing=0
  local -a required_vars=(SERVICE_NAME RESTIC_REPOSITORY RESTIC_PASSWORD)
  if "$files_only"; then
    required_vars+=(BACKUP_PATHS)
  else
    required_vars+=(CONTAINER_NAME DB_USER STDIN_FILENAME)
  fi
  for var in "${required_vars[@]}"; do
    if [[ -z "${!var:-}" ]]; then
      warn "[$env_file] \$$var is not set — skipping."
      missing=1
    fi
  done
  [[ $missing -eq 0 ]] || return 1

  if "$files_only"; then
    if "$NO_FILES"; then
      warn "[$SERVICE_NAME] --no-files with a files-only service leaves nothing to restore."
      return 1
    fi
    if [[ -n "$TARGET_DB_ARG" ]]; then
      warn "[$SERVICE_NAME] --target does not apply to files-only services."
      return 1
    fi
    if [[ "$SNAPSHOT" != "latest" ]]; then
      warn "[$SERVICE_NAME] --snapshot does not apply to files-only services (always uses latest)."
      return 1
    fi

    export RESTIC_REPOSITORY RESTIC_PASSWORD

    info "================================================================="
    info "Restoring service: $SERVICE_NAME (files-only)"
    info "  File paths: $BACKUP_PATHS"
    "$DRY_RUN" && info "  (dry-run mode — no changes will be made)"
    info "================================================================="

    local gw="" gw_svc="" gw_guard="" gw_data=""
    gw="$(gateway_for_paths "$BACKUP_PATHS")"
    [[ -z "$gw" ]] || IFS=$'\t' read -r gw_svc gw_guard gw_data <<< "$gw"

    if "$DRY_RUN"; then
      [[ -z "$gw_svc" ]] || echo "DRY-RUN: docker compose stop $gw_svc (the sign-in gateway), and remove its database's -wal and -shm"
      echo "DRY-RUN: restic restore latest --tag ${SERVICE_NAME}-files --target /"
      if [[ -n "$gw_svc" ]]; then
        [[ -z "$GATEWAY_LEDGER_DIR" ]] || echo "DRY-RUN: install $GATEWAY_LEDGER_DIR/$gw_guard/revocations.jsonl as the guard's ledger"
        echo "DRY-RUN: docker compose run --rm --no-deps -T $gw_svc -after-restore; docker compose up -d $gw_svc; -check-revocations"
      fi
      return 0
    fi

    info "[$SERVICE_NAME] Checking for file snapshots..."
    local file_snap_count
    file_snap_count="$(restic snapshots --tag "${SERVICE_NAME}-files" --json 2>/dev/null \
      | python3 -c 'import json,sys; print(len(json.load(sys.stdin)))')"

    if [[ "$file_snap_count" -lt 1 ]]; then
      warn "[$SERVICE_NAME] No file snapshots found — nothing to restore."
      return 1
    fi

    [[ -z "$gw_svc" ]] || gateway_stop "$gw_svc" "$gw_data"
    info "[$SERVICE_NAME] Restoring file paths (latest snapshot)..."
    restic restore latest --tag "${SERVICE_NAME}-files" --target /
    place_sqlite_copies "$SERVICE_NAME"
    info "[$SERVICE_NAME] File paths restored."
    [[ -z "$gw_svc" ]] || gateway_finish "$gw_svc" "$gw_guard"

    info "================================================================="
    info "Restore complete — $SERVICE_NAME (files-only)."
    info "================================================================="
    return 0
  fi

  if ! resolved_container_name="$(resolve_container_name "$CONTAINER_NAME")"; then
    warn "[$SERVICE_NAME] Container '$CONTAINER_NAME' could not be resolved."
    return 1
  fi
  CONTAINER_NAME="$resolved_container_name"

  if ! container_is_running "$CONTAINER_NAME"; then
    warn "[$SERVICE_NAME] Container '$CONTAINER_NAME' is not running."
    warn "[$SERVICE_NAME] Keep the PostgreSQL container up for restore.sh and stop app containers instead."
    return 1
  fi

  export RESTIC_REPOSITORY RESTIC_PASSWORD

  # TARGET_DB: honour --target for single-service runs, else use the real DB name.
  TARGET_DB="${TARGET_DB_ARG:-$DB_NAME}"

  info "================================================================="
  info "Restoring service: $SERVICE_NAME"
  info "  Container: $CONTAINER_NAME"
  info "  Snapshot:  $SNAPSHOT"
  info "  Target DB: $TARGET_DB"
  [[ -n "${BACKUP_PATHS:-}" ]] && info "  File paths: $BACKUP_PATHS"
  "$DRY_RUN" && info "  (dry-run mode — no changes will be made)"
  info "================================================================="

  log_live_restore_prereqs "$TARGET_DB" "$DB_NAME"
  confirm_destructive "$TARGET_DB" "$DB_NAME"

  if "$DRY_RUN"; then
    echo "DRY-RUN: restic dump $SNAPSHOT --tag $SERVICE_NAME /$STDIN_FILENAME | psql $TARGET_DB"
    [[ -n "${BACKUP_PATHS:-}" ]] && ! "$NO_FILES" && \
      echo "DRY-RUN: restic restore latest --tag ${SERVICE_NAME}-files --target /"
    return 0
  fi

  # Preserve the existing database for rollback.
  if db_exists "$TARGET_DB"; then
    local rollback_db
    rollback_db="${TARGET_DB}_pre_restore_$(date -u +%Y%m%dT%H%M%SZ)"
    info "Preserving '$TARGET_DB' -> '$rollback_db' for rollback safety..."
    _psql_admin postgres \
      --command "ALTER DATABASE \"$TARGET_DB\" RENAME TO \"$rollback_db\";"
    ROLLBACK_DB="$rollback_db"
  fi

  info "Creating database '$TARGET_DB'..."
  _psql_admin postgres --command "CREATE DATABASE \"$TARGET_DB\";"

  # Restore the database from the restic snapshot.
  restic dump "$SNAPSHOT" --tag "$SERVICE_NAME" "/$STDIN_FILENAME" \
    | _psql_app --dbname "$TARGET_DB" > /dev/null

  # Verify the restore produced a non-empty database.
  info "Verifying restore..."
  local table_count
  table_count="$(_psql_app --dbname "$TARGET_DB" --tuples-only \
    --command "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = 'public'" \
    | tr -d ' \n')"
  info "  Tables in restored database: $table_count"
  [[ "$table_count" -gt 0 ]] || \
    die "[$SERVICE_NAME] Restore verification failed — no tables found in '$TARGET_DB'."
  info "  Verification passed."

  # Restore file paths if configured (skipped with --no-files: the drill and
  # DB-only recoveries must never write into live file paths under /).
  if "$NO_FILES" && [[ -n "${BACKUP_PATHS:-}" ]]; then
    info "[$SERVICE_NAME] --no-files: skipping file snapshot restore."
  elif [[ -n "${BACKUP_PATHS:-}" ]]; then
    info "[$SERVICE_NAME] Checking for file snapshots..."
    local file_snap_count
    file_snap_count="$(restic snapshots --tag "${SERVICE_NAME}-files" --json 2>/dev/null \
      | python3 -c 'import json,sys; print(len(json.load(sys.stdin)))')"

    if [[ "$file_snap_count" -gt 0 ]]; then
      # A gateway is handled only when its live files are restored, which
      # here means the live database too (restore-drill.sh passes --target
      # and --no-files, and never reaches this).
      local gw="" gw_svc="" gw_guard="" gw_data=""
      if [[ "$TARGET_DB" == "$DB_NAME" ]]; then
        gw="$(gateway_for_paths "$BACKUP_PATHS")"
        [[ -z "$gw" ]] || IFS=$'\t' read -r gw_svc gw_guard gw_data <<< "$gw"
      fi
      [[ -z "$gw_svc" ]] || gateway_stop "$gw_svc" "$gw_data"
      info "[$SERVICE_NAME] Restoring file paths (latest snapshot)..."
      restic restore latest --tag "${SERVICE_NAME}-files" --target /
      place_sqlite_copies "$SERVICE_NAME"
      info "[$SERVICE_NAME] File paths restored."
      [[ -z "$gw_svc" ]] || gateway_finish "$gw_svc" "$gw_guard"
    else
      warn "[$SERVICE_NAME] No file snapshots found — skipping file restore."
    fi
  fi

  # Clear rollback marker on success so the trap does nothing on exit.
  local _preserved="$ROLLBACK_DB"
  ROLLBACK_DB=""

  info "================================================================="
  info "Restore complete — $SERVICE_NAME -> $TARGET_DB."
  info "================================================================="

  if [[ -n "$_preserved" ]]; then
    echo ""
    echo "  Pre-restore database preserved as: '$_preserved'"
    echo "  Verify the restore, then drop it:"
    printf "    docker exec -e PGPASSWORD=... %s psql -U %s -d postgres -c 'DROP DATABASE \"%s\";'\n" \
      "$CONTAINER_NAME" "$DB_USER" "$_preserved"
    echo ""
  fi

  if [[ "$TARGET_DB" != "$DB_NAME" ]]; then
    echo ""
    echo "  Restored into '$TARGET_DB' (not the live database '$DB_NAME')."
    echo "  To promote to live, stop the app then run:"
    echo ""
    echo "    DROP DATABASE \"$DB_NAME\";"
    echo "    ALTER DATABASE \"$TARGET_DB\" RENAME TO \"$DB_NAME\";"
    echo ""
  fi
}

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

main() {
  # Collect service env files.
  local service_files=()

  if [[ ${#SERVICE_NAMES[@]} -gt 0 ]]; then
    for name in "${SERVICE_NAMES[@]}"; do
      local f="$SERVICES_DIR/${name}.env"
      [[ -f "$f" ]] || die "Service config not found: $f"
      service_files+=("$f")
    done
  else
    for f in "$SERVICES_DIR"/*.env; do
      [[ -f "$f" ]] && service_files+=("$f")
    done
    [[ ${#service_files[@]} -gt 0 ]] || die "No service configs found in $SERVICES_DIR/"
  fi

  # Options that only make sense for a single service.
  if [[ ${#service_files[@]} -gt 1 ]]; then
    [[ -z "$TARGET_DB_ARG" ]] || \
      die "--target can only be used with a single --service"
    [[ "$SNAPSHOT" == "latest" ]] || \
      die "--snapshot can only be used with a single --service"
  fi

  # List mode — show snapshots for one service and exit.
  if "$LIST_ONLY"; then
    [[ ${#service_files[@]} -eq 1 ]] || die "--list requires exactly one --service"
    # shellcheck source=/dev/null
    source "${service_files[0]}"
    export RESTIC_REPOSITORY RESTIC_PASSWORD
    if [[ -z "${DB_NAME:-}" ]]; then
      info "Snapshots for service '$SERVICE_NAME' (files-only, repository: $RESTIC_REPOSITORY):"
      restic snapshots --tag "${SERVICE_NAME}-files"
    else
      info "Snapshots for service '$SERVICE_NAME' (repository: $RESTIC_REPOSITORY):"
      restic snapshots --tag "$SERVICE_NAME"
    fi
    exit 0
  fi

  if [[ ${#service_files[@]} -eq 1 ]]; then
    # Single service: direct call so the ERR trap and rollback work at this level.
    restore_service "${service_files[0]}"
  else
    # Multiple services: run each in a subshell. The ERR trap is inherited (-E)
    # so rollback fires correctly inside each subshell. Failures are accumulated.
    local failed_services=()
    for env_file in "${service_files[@]}"; do
      if ! ( restore_service "$env_file" ); then
        failed_services+=("$(basename "$env_file" .env)")
      fi
    done

    if [[ ${#failed_services[@]} -gt 0 ]]; then
      warn "================================================================="
      warn "The following services failed to restore:"
      for svc in "${failed_services[@]}"; do
        warn "  - $svc"
      done
      warn "================================================================="
      exit 1
    fi
  fi
}

main
