#!/usr/bin/env bash
# =============================================================================
# version-drill.sh — Prove a repository can be rebuilt from S3 object versions.
# =============================================================================
#
# The monthly restore drill proves the latest snapshot restores from the
# repository as it stands. This drill proves the other path: recovering after
# the repository's current objects were deleted or overwritten, for example by
# an intruder's `restic forget --prune`. For each service's repository it:
#
#   1. rebuilds the repository as it stood VERSION_DRILL_AGE_DAYS ago (8 by
#      default, so the view reaches back past the last weekly prune) from the
#      bucket's object versions, into a scratch directory on disk, with
#      restic-versions.py. Objects deleted or replaced since then come from
#      their noncurrent versions;
#   2. runs `restic check` on the rebuilt repository;
#   3. restores its latest snapshot into the scratch directory and checks the
#      restore is not empty;
#   4. deletes the scratch directory.
#
# The live repository is only ever read: the box's key can list and read
# object versions, and nothing here writes to S3. Each run appends a report
# to $DRILL_STATE_DIR/versions-<stamp>.txt; a FAIL exits non-zero, so
# backup-version-drill.service raises its OnFailure=notify@ push.
#
# USAGE
#   version-drill.sh [--service NAME]... [--at TIME | --age-days N]
#
#   --service NAME   Drill only the named service(s). Default: all.
#   --at TIME        Rebuild as at this UTC time instead (ISO 8601).
#   --age-days N     Rebuild as at N days ago (default VERSION_DRILL_AGE_DAYS).
# =============================================================================

set -euo pipefail

CONFIG_DIR="${BACKUP_CONFIG_DIR:-/etc/restic}"
GLOBAL_CONFIG="$CONFIG_DIR/config.env"
SERVICES_DIR="$CONFIG_DIR/services"
DRILL_STATE_DIR="${DRILL_STATE_DIR:-/var/lib/backup-drill}"
DRILL_SCRATCH_DIR="${DRILL_SCRATCH_DIR:-$DRILL_STATE_DIR/scratch}"
DRILL_MIN_FREE_MB="${DRILL_MIN_FREE_MB:-1024}"
AGE_DAYS="${VERSION_DRILL_AGE_DAYS:-8}"
PYTHON="${VERSION_DRILL_PYTHON:-python3}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VERSIONS_PY="$SCRIPT_DIR/restic-versions.py"

AT=""
SERVICE_NAMES=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --service)  [[ -n "${2:-}" ]] || { echo "--service requires a NAME" >&2; exit 1; }
                SERVICE_NAMES+=("$2"); shift 2 ;;
    --at)       AT="${2:?--at requires a time}"; shift 2 ;;
    --age-days) AGE_DAYS="${2:?--age-days requires a number}"; shift 2 ;;
    *) echo "Usage: $0 [--service NAME]... [--at TIME | --age-days N]" >&2; exit 1 ;;
  esac
done

if [[ -f "$GLOBAL_CONFIG" ]]; then
  set -a
  # shellcheck source=/dev/null
  source "$GLOBAL_CONFIG"
  set +a
fi
export HOME="${HOME:-/root}"

log()  { echo "[$(date -u +%H:%M:%SZ)] $*"; }
info() { log "INFO  $*"; }
warn() { log "WARN  $*"; }
die()  { log "ERROR $*" >&2; exit 1; }

[[ -r "$VERSIONS_PY" ]] || die "restic-versions.py not found at $VERSIONS_PY"

if [[ -z "$AT" ]]; then
  AT="$("$PYTHON" -c 'import sys; from datetime import datetime, timedelta, timezone
print((datetime.now(timezone.utc) - timedelta(days=float(sys.argv[1]))).strftime("%Y-%m-%dT%H:%M:%SZ"))' "$AGE_DAYS")"
fi

mkdir -p "$DRILL_STATE_DIR" "$DRILL_SCRATCH_DIR"
chmod 750 "$DRILL_STATE_DIR"
chmod 700 "$DRILL_SCRATCH_DIR"
# A drill killed mid-run (timeout, reboot) skips its EXIT trap; clear what it left.
find "$DRILL_SCRATCH_DIR" -mindepth 1 -maxdepth 1 -name 'version-drill.*' -exec rm -rf {} +

RUN_STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
REPORT="$DRILL_STATE_DIR/versions-$RUN_STAMP.txt"

free_bytes() { df -Pk "$1" | awk 'NR == 2 { print $4 * 1024 }'; }

# Runs in a subshell: settings never bleed between services, and the EXIT
# trap removes the scratch copy however the subshell ends.
drill_repo() {
  local env_file="$1" svc
  svc="$(basename "$env_file" .env)"
  local RESTIC_REPOSITORY="" RESTIC_PASSWORD=""
  # shellcheck source=/dev/null
  source "$env_file"
  [[ -n "$RESTIC_REPOSITORY" && -n "$RESTIC_PASSWORD" ]] \
    || { warn "[$svc] Incomplete service config; cannot drill."; echo "$svc | FAIL (incomplete config)" >> "$REPORT"; return 1; }
  export RESTIC_PASSWORD
  unset RESTIC_REPOSITORY_FILE RESTIC_CACHE_DIR

  local scratch start out rebuilt
  scratch="$(mktemp -d "$DRILL_SCRATCH_DIR/version-drill.XXXXXX")"
  # shellcheck disable=SC2064  # expand scratch now, not at trap time
  trap "rm -rf '$scratch'" EXIT
  start="$(date +%s)"

  info "[$svc] Rebuilding the repository as at $AT from object versions..."
  if ! out="$("$PYTHON" "$VERSIONS_PY" materialise --repo "$RESTIC_REPOSITORY" --at "$AT" \
                --to-dir "$scratch/repo" --min-free-mb "$DRILL_MIN_FREE_MB" 2>&1)"; then
    warn "[$svc] Rebuild failed: $out"
    echo "$svc | at=$AT | FAIL (rebuild: $(tail -n1 <<<"$out"))" >> "$REPORT"
    return 1
  fi
  rebuilt="$(grep '^at=' <<<"$out" | tail -n1)"
  info "[$svc] $rebuilt"

  if ! restic -r "$scratch/repo" --no-cache check > "$scratch/check.log" 2>&1; then
    warn "[$svc] restic check failed on the rebuilt repository:"
    tail -n 5 "$scratch/check.log" >&2 || true
    echo "$svc | $rebuilt | FAIL (restic check)" >> "$REPORT"
    return 1
  fi

  local snap
  snap="$(restic -r "$scratch/repo" --no-cache snapshots --json --latest 1 2>/dev/null | "$PYTHON" -c '
import json, sys
s = json.load(sys.stdin) or []
s.sort(key=lambda x: x["time"])
print(s[-1]["short_id"] + " " + s[-1]["time"][:19] + "Z" if s else "NONE")')"
  if [[ "$snap" == "NONE" ]]; then
    echo "$svc | $rebuilt | FAIL (no snapshot in the rebuilt repository)" >> "$REPORT"
    return 1
  fi

  local need free
  need="$(restic -r "$scratch/repo" --no-cache stats --json --mode restore-size latest 2>/dev/null \
          | "$PYTHON" -c 'import json,sys; print(int(json.load(sys.stdin)["total_size"]))' 2>/dev/null || true)"
  free="$(free_bytes "$scratch")"
  if [[ -n "$need" && -n "$free" ]] && (( need + DRILL_MIN_FREE_MB * 1048576 > free )); then
    echo "$svc | $rebuilt | snapshot=$snap | FAIL (no room to restore: needs $(( need / 1048576 + 1 )) MB)" >> "$REPORT"
    return 1
  fi

  if ! restic -r "$scratch/repo" --no-cache restore latest --target "$scratch/restore" > /dev/null 2>&1 \
     || ! find "$scratch/restore" -type f -print -quit | grep -q .; then
    warn "[$svc] Restoring the rebuilt repository's latest snapshot failed or was empty."
    echo "$svc | $rebuilt | snapshot=$snap | FAIL (restore)" >> "$REPORT"
    return 1
  fi

  local took note=""
  took="$(( $(date +%s) - start ))s"
  [[ "$rebuilt" == *" noncurrent=0 "* ]] \
    && note=" (nothing had been deleted or replaced since; the next drill will reach older versions)"
  info "[$svc] Drill passed in $took."
  echo "$svc | $rebuilt | snapshot=$snap | took=$took | PASS$note" >> "$REPORT"
}

main() {
  local files=() f
  if [[ ${#SERVICE_NAMES[@]} -gt 0 ]]; then
    for f in "${SERVICE_NAMES[@]}"; do
      [[ -f "$SERVICES_DIR/$f.env" ]] || die "Service config not found: $SERVICES_DIR/$f.env"
      files+=("$SERVICES_DIR/$f.env")
    done
  else
    for f in "$SERVICES_DIR"/*.env; do [[ -f "$f" ]] && files+=("$f"); done
    [[ ${#files[@]} -gt 0 ]] || die "No service configs found in $SERVICES_DIR/"
  fi

  {
    echo "Object-version restore drill — $(hostname) — $RUN_STAMP"
    echo "rebuilt as at: $AT | services: ${#files[@]}"
    echo "---"
  } > "$REPORT"

  local failed=0
  for f in "${files[@]}"; do
    ( drill_repo "$f" ) || failed=$((failed + 1))
  done
  {
    echo "---"
    echo "RESULT: $([[ $failed -eq 0 ]] && echo PASS || echo "FAIL ($failed service(s))")"
  } >> "$REPORT"
  ln -sf "$(basename "$REPORT")" "$DRILL_STATE_DIR/versions-latest.txt"
  cat "$REPORT"
  [[ $failed -eq 0 ]] || die "Object-version drill failed for $failed service(s); see $REPORT"
}

main
