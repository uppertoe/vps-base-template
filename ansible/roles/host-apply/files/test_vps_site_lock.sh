#!/usr/bin/env bash
# shellcheck disable=SC2015  # ok() cannot fail, so A && ok || bad is if-then-else here
# Tests for vps-site-lock against a real systemd: the CI runner, as root.
# Installs the helper at /usr/local/sbin/vps-site-lock, so run it only on a
# throwaway machine:  sudo bash ansible/roles/host-apply/files/test_vps_site_lock.sh
# Skips (exit 0) where there is no systemd or no root.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ "$(id -u)" -ne 0 ]]; then
  if command -v sudo >/dev/null && sudo -n true 2>/dev/null; then exec sudo bash "$0" "$@"; fi
  echo "test_vps_site_lock: skipped (needs root)"; exit 0
fi
if [[ ! -d /run/systemd/system ]]; then echo "test_vps_site_lock: skipped (no systemd)"; exit 0; fi

install -m 0755 "$HERE/vps-site-lock" /usr/local/sbin/vps-site-lock
L=/usr/local/sbin/vps-site-lock
pass=0; fail=0
ok() { pass=$((pass + 1)); }
bad() { fail=$((fail + 1)); echo "FAIL: $*"; }
trap '$L release --force >/dev/null 2>&1 || true' EXIT
$L release --force >/dev/null

out="$($L acquire --owner "test one")" && [[ "$out" =~ ^acquired\ [0-9a-f]{32}$ ]] && ok || bad "first acquire: $out"
t1="${out#acquired }"

rc=0; out2="$($L acquire --owner "test two" 2>&1)" || rc=$?
[[ $rc -eq 75 && "$out2" == *"test one"* ]] && ok || bad "a second acquire should be refused naming the holder (rc=$rc: $out2)"

out3="$($L acquire --token "$t1")" && [[ "$out3" == "held $t1" ]] && ok || bad "the holder's token should re-enter: $out3"

rc=0; $L acquire --token 00000000000000000000000000000000 >/dev/null 2>&1 || rc=$?
[[ $rc -eq 75 ]] && ok || bad "a wrong token should be refused (rc=$rc)"

rc=0; $L release --token 00000000000000000000000000000000 >/dev/null 2>&1 || rc=$?
[[ $rc -ne 0 ]] && systemctl is-active --quiet vps-site-play-lock.service && ok || bad "a wrong token must not release"

# A process holding the flock without the helper also blocks an acquire.
$L release --token "$t1" >/dev/null && ok || bad "release with the token"
[[ "$($L status)" == free ]] && ok || bad "status after release: $($L status)"
( flock /run/vps-site-play.lock sleep 5 ) &
sleep 0.5
rc=0; $L acquire >/dev/null 2>&1 || rc=$?
[[ $rc -eq 75 ]] && ok || bad "a raw flock holder should block the acquire (rc=$rc)"
wait

# The release a play runs from is reported for vps-release prune.
R=/opt/deploy-releases/0123456789abcdef0123456789abcdef01234567
out="$($L acquire --release "$R")" || bad "acquire with a release"
[[ "$($L release-in-use)" == "$R" ]] && ok || bad "release-in-use: $($L release-in-use)"
$L release --force >/dev/null
[[ -z "$($L release-in-use)" ]] && ok || bad "release-in-use after release"
rc=0; $L acquire --release /etc >/dev/null 2>&1 || rc=$?
[[ $rc -ne 0 ]] && ok || bad "a release outside /opt/deploy-releases should be refused"

# A lock left behind times out by itself.
out="$($L acquire --max-seconds 60)" || bad "acquire with a short limit"
systemctl show vps-site-play-lock.service -p RuntimeMaxUSec --value | grep -q '1min' && ok || bad "RuntimeMaxSec not set"
$L release --force >/dev/null
[[ ! -e /run/vps-site-play.owner ]] && ok || bad "the owner record should go with the lock"

echo "vps-site-lock tests: $pass passed, $fail failed"
[[ $fail -eq 0 ]]
