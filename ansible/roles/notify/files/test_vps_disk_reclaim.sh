#!/usr/bin/env bash
# shellcheck disable=SC2015  # ok never fails, so A && ok || bad is if-then-else here
# Tests for vps-disk-reclaim, with stub df, docker, du, journalctl, apt-get,
# vps-release, vps-heavy-lock and vps-notify. No Docker or root needed.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
fails=0
ok() { echo "ok   $*"; }
bad() { echo "FAIL $*"; fails=$((fails + 1)); }

B="$TMP/bin"; S="$TMP/state"; R="$TMP/releases"; L="$TMP/log"; X="$TMP/export"
mkdir -p "$B" "$S" "$R" "$L" "$X/pending" "$TMP/vol/orchestrator_work" "$TMP/vol/db_data" "$TMP/jd"
echo 'SystemMaxUse=200M' > "$TMP/jd/99.conf"

# df: percentage and bytes used come from files, so a test sets the disk.
cat > "$B/df" <<STUB
#!/bin/sh
case "\$*" in
  *--output=pcent*) printf 'Use%%\n%s%%\n' "\$(cat "$TMP/pct")" ;;
  *--output=used*) printf 'Used\n%s\n' "\$(cat "$TMP/used")" ;;
  *--output=target*) printf 'Mounted on\n/\n' ;;
  *) printf 'Filesystem Size Used Avail Use%% Mounted on\n/dev/vda1 10G 9G 1G %s%% /\n' "\$(cat "$TMP/pct")" ;;
esac
STUB
# Every call is recorded; the ones that free space lower the "used" figure.
cat > "$B/docker" <<STUB
#!/bin/sh
echo "docker \$*" >> "$TMP/calls"
case "\$1 \$2" in
  "info --format") echo "$TMP/dockerroot" ;;
  "container ls") echo c1 ;;
  "container inspect") echo sha256:usedimage ;;
  "image ls") cat "$TMP/images" ;;
  "volume ls") printf 'orchestrator_work\ndb_data\n' ;;
  "volume inspect") for a; do v=\$a; done; echo "$TMP/vol/\$v" ;;
  "image rm") echo "\$3" >> "$TMP/removed" ;;
esac
exit 0
STUB
mkdir -p "$TMP/dockerroot"
cat > "$B/du" <<STUB
#!/bin/sh
for a; do p=\$a; done
case "\$p" in
  *orchestrator_work) echo "9800000000	\$p" ;;
  *db_data) echo "300000000	\$p" ;;
  *dockerroot) echo "1200000000	\$p" ;;
  /var/log) echo "400000000	\$p" ;;
  *) echo "1000	\$p" ;;
esac
STUB
printf '#!/bin/sh\nshift 2; exec "$@"\n' > "$B/nice"
printf '#!/bin/sh\nshift; exec "$@"\n' > "$B/ionice"
for c in journalctl apt-get; do printf '#!/bin/sh\necho "%s $*" >> "%s/calls"\n' "$c" "$TMP" > "$B/$c"; done
printf '#!/bin/sh\necho "vps-release $*" >> "%s/calls"\n' "$TMP" > "$B/vps-release"
cat > "$B/vps-notify" <<STUB
#!/bin/sh
printf '%s|%s\n' "\$1" "\$2" >> "$TMP/sent"
echo "-----" >> "$TMP/sent"
STUB
# vps-heavy-lock run --owner X --wait N -- COMMAND...: free, or busy (exit 75).
cat > "$B/vps-heavy-lock" <<STUB
#!/bin/sh
if [ -e "$TMP/lock-busy" ]; then exit 75; fi
while [ "\$1" != "--" ]; do shift; done; shift; exec "\$@"
STUB
chmod +x "$B"/*

# Images: id, repository, tag, digest (tab separated), as docker prints them.
# used: running container's image.  kept: named by a kept release's compose file.
# gone: unused and unreferenced, so removable.  untagged: dangling.
printf 'sha256:usedimage\tghcr.io/x/app\tlatest\tsha256:aaa\nsha256:keptimage\tghcr.io/x/prev\tv1\tsha256:bbb\nsha256:goneimage\tghcr.io/x/old\tv0\tsha256:ccc\nsha256:dangling\t<none>\t<none>\tsha256:ddd\n' > "$TMP/images"
mkdir -p "$R/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/apps/web"
printf 'services:\n  web:\n    image: ghcr.io/x/prev:v1@sha256:bbb\n    other: image: not-me\n' > "$R/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/apps/web/docker-compose.yml"

# shellcheck disable=SC2120
run() {
  : > "$TMP/calls"; : > "$TMP/sent"; : > "$TMP/removed"
  env PATH="$B:$PATH" VPS_NOTIFY_STATE_DIR="$S" VPS_DISK_RECLAIM_RELEASES="$R" VPS_DISK_RECLAIM_LOG_DIR="$L" \
    VPS_DISK_RECLAIM_EXPORT_STATE="$X" VPS_DISK_RECLAIM_EXPORT_ENV="$X/log-export.env" \
    VPS_DISK_RECLAIM_JOURNALD_DIR="$TMP/jd" VPS_DISK_RECLAIM_HEAVY_LOCK="$B/vps-heavy-lock" \
    VPS_DISK_RECLAIM_RELEASE_TOOL="$B/vps-release" "$@" \
    bash "$HERE/vps-disk-reclaim" > "$TMP/out" 2>&1 || true
}
# docker info only asks where Docker keeps its data; it changes nothing.
calls() { grep -v '^docker info' "$TMP/calls" || true; }
sent() { cat "$TMP/sent"; }

# 1. Below 80% nothing runs.
echo 79 > "$TMP/pct"; echo 5000000000 > "$TMP/used"
run
[ -z "$(calls)" ] && [ ! -s "$TMP/sent" ] && ok "below 80% nothing is run and nothing is sent" || bad "ran below 80%: $(calls)"

# 2. At 80%: every safe step runs, an unused unreferenced image goes, and the
# others stay. The disk falls below 85%, so no alert.
echo 80 > "$TMP/pct"
run
calls | grep -q 'vps-release prune' && ok "old releases go through vps-release prune" || bad "no release prune: $(calls)"
calls | grep -q 'journalctl --vacuum-size=200M' && ok "the journal is vacuumed to its configured cap" || bad "no vacuum: $(calls)"
calls | grep -q 'apt-get clean' && ok "the apt cache is cleaned" || bad "no apt clean"
calls | grep -q 'docker builder prune' && ok "the build cache is pruned" || bad "no builder prune"
grep -qx 'ghcr.io/x/old:v0' "$TMP/removed" && ok "an unused, unreferenced image is removed" || bad "old image kept: $(cat "$TMP/removed")"
grep -q 'ghcr.io/x/app\|keptimage\|ghcr.io/x/prev' "$TMP/removed" && bad "a used or referenced image was removed: $(cat "$TMP/removed")" \
  || ok "an image a container uses, or a kept release names, stays"
grep -qx 'ghcr.io/x/old:v0' "$TMP/removed" && grep -qx 'sha256:dangling' "$TMP/removed" && ok "a dangling image is removed by id" || bad "dangling image kept: $(cat "$TMP/removed")"
grep -q 'freed' "$TMP/out" && ok "each step logs what it freed" || bad "no freed lines: $(cat "$TMP/out")"
[ ! -s "$TMP/sent" ] && ok "below 85% after clean-up sends no alert" || bad "alerted below 85%: $(sent)"

# A silly cap (0, or a few KiB) is never vacuumed to; a gigabyte cap is.
for cap in 0 0M 1K 8M; do
  echo "SystemMaxUse=$cap" > "$TMP/jd/99.conf"; run
  calls | grep -q 'journalctl --vacuum-size' && bad "vacuumed to a cap of $cap" || ok "a journal cap of $cap is not vacuumed to"
done
echo "SystemMaxUse=2G # a comment" > "$TMP/jd/99.conf"; run
calls | grep -q 'journalctl --vacuum-size' && bad "a cap with a trailing comment was used" || ok "a cap with a trailing comment is not guessed at"
echo 'SystemMaxUse=1G' > "$TMP/jd/99.conf"; run
calls | grep -q 'journalctl --vacuum-size=1G' && ok "a 1G cap is vacuumed to" || bad "1G cap not used: $(calls)"
echo 'SystemMaxUse=200M' > "$TMP/jd/99.conf"

# 3. NEVER: no call may remove a volume, run a system or volume prune, or touch /opt/deploy.
if calls | grep -qE 'volume (rm|prune)|system prune|docker .* -v|image prune|opt/deploy( |$)'; then bad "an unsafe call was made: $(calls)"; else ok "no volume, system prune or /opt/deploy call is ever made"; fi

# 4. Still 90% after the clean-up: one alert, naming the five largest consumers.
echo 90 > "$TMP/pct"
rm -f "$S/disk-reclaim.alerted"
run
n="$(grep -c '^Disk 90% full' "$TMP/sent")"
[ "$n" -eq 1 ] && ok "one alert is sent at 90% after clean-up" || bad "alerts sent: $n: $(sent)"
grep -q '1. Docker volume orchestrator_work: 9.8 GB' "$TMP/sent" && ok "the largest consumer is a volume, named" || bad "no named volume: $(sent)"
grep -q '4\. ' "$TMP/sent" && ok "the alert lists several consumers" || bad "short list: $(sent)"
[ "$(grep -c '^[0-9]\. ' "$TMP/sent")" -le 5 ] && ok "no more than five consumers" || bad "too many consumers"
grep -q 'freed\|already removed' "$TMP/sent" && ok "the alert says what was reclaimed" || bad "no reclaim summary: $(sent)"

# 5. Repeat limit: a second run within six hours stays quiet; after six hours it speaks.
run
[ ! -s "$TMP/sent" ] && ok "a second run within six hours sends nothing" || bad "alert repeated: $(sent)"
echo $(( $(date +%s) - 21500 )) > "$S/disk-reclaim.alerted"
run
[ "$(grep -c '^Disk 90% full' "$TMP/sent")" -eq 1 ] && bad "alerted before six hours" || ok "no alert 100 seconds short of six hours"
echo $(( $(date +%s) - 21700 )) > "$S/disk-reclaim.alerted"
run
[ "$(grep -c '^Disk 90% full' "$TMP/sent")" -eq 1 ] && ok "the alert repeats after six hours" || bad "no repeat after six hours: $(sent)"

# 6. A busy heavy-operation lock skips images and releases but not the rest.
echo 82 > "$TMP/pct"; : > "$TMP/lock-busy"
run
calls | grep -q 'vps-release\|docker image rm\|builder prune' && bad "images or releases ran while the lock was busy: $(calls)" || ok "a busy lock skips images and releases"
calls | grep -q 'journalctl' && ok "the journal step still runs when the lock is busy" || bad "journal step skipped"
rm -f "$TMP/lock-busy"

# 7. Rotated logs: removed only when the export is current, and only the safe names.
now="$(date +%s)"
mk() { : > "$L/$1"; touch -d "@$2" "$L/$1"; }
old=$((now - 30 * 86400)); young=$((now - 2 * 86400))
mk syslog.3.gz "$old"; mk auth.log.2.gz "$old"; mk syslog.1 "$young"; mk wtmp.1 "$old"; mk btmp.1 "$old"; mk syslog "$old"
mkdir -p "$L/audit" "$L/apt"; : > "$L/audit/audit.log.1"; touch -d "@$old" "$L/audit/audit.log.1"; : > "$L/apt/history.log.1.gz"; touch -d "@$old" "$L/apt/history.log.1.gz"
ln -sf /etc/passwd "$L/kern.log.1"; touch -h -d "@$old" "$L/kern.log.1"
: > "$X/last-run.stamp"; touch -d "@$((now - 600))" "$X/last-run.stamp"
printf 'LOG_EXPORT_S3_URI=s3://bucket/host\n' > "$X/log-export.env"
echo 82 > "$TMP/pct"
# stale export first
touch -d "@$((now - 7 * 3600))" "$X/last-run.stamp"
run
[ -e "$L/syslog.3.gz" ] && ok "a stale export removes no logs" || bad "logs removed after a stale export"
# a file waiting to be uploaded
touch -d "@$((now - 600))" "$X/last-run.stamp"; : > "$X/pending/archive.tar.zst"
run
[ -e "$L/syslog.3.gz" ] && ok "a pending upload removes no logs" || bad "logs removed with an upload pending"
rm -f "$X/pending/archive.tar.zst"
# no log export configured
: > "$X/log-export.env"
run
[ -e "$L/syslog.3.gz" ] && ok "no configured export removes no logs" || bad "logs removed with no export configured"
printf 'LOG_EXPORT_S3_URI=s3://bucket/host\n' > "$X/log-export.env"
# an old file newer than the stamp has not been exported
touch -d "@$((now - 40 * 86400))" "$X/last-run.stamp"; touch -d "@$((now - 600))" "$X/last-run.stamp"
run
[ ! -e "$L/syslog.3.gz" ] && [ ! -e "$L/auth.log.2.gz" ] && ok "an old rotated syslog and auth log go once exported" || bad "old rotated logs kept"
[ -e "$L/syslog.1" ] && ok "a young rotated log stays" || bad "a young log was removed"
[ -e "$L/wtmp.1" ] && [ -e "$L/btmp.1" ] && ok "wtmp and btmp stay" || bad "wtmp or btmp removed"
[ -e "$L/syslog" ] && ok "the live log stays" || bad "the live log was removed"
[ -e "$L/audit/audit.log.1" ] && [ -e "$L/apt/history.log.1.gz" ] && ok "audit and apt logs stay" || bad "audit or apt log removed"
[ -L "$L/kern.log.1" ] && ok "a symlink is never followed or removed" || bad "symlink removed"
[ -e /etc/passwd ] && ok "nothing outside the log directory was touched" || bad "outside file gone"

# 8. A file newer than the export stamp stays even when it is old by name and age.
mk syslog.9.gz "$old"; touch -d "@$((now - 300))" "$L/syslog.9.gz"
touch -d "@$((now - 4000))" "$X/last-run.stamp"
run
[ -e "$L/syslog.9.gz" ] && ok "a file modified after the last export stays" || bad "an unexported log was removed"

# 9. Docker down: the script survives and still finishes the other steps.
printf '#!/bin/sh\nexit 1\n' > "$B/docker"; chmod +x "$B/docker"
run
calls | grep -q 'journalctl' && ok "a Docker that does not answer does not stop the other steps" || bad "stopped without Docker: $(cat "$TMP/out")"

[ "$fails" -eq 0 ] && echo "all vps-disk-reclaim tests passed" || { echo "$fails failed"; exit 1; }
