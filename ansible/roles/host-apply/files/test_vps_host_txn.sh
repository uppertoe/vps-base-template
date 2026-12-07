#!/usr/bin/env bash
# shellcheck disable=SC2015,SC2001  # ok() cannot fail; sed reads clearer here
# Tests for vps-host-txn against a real systemd: the snapshot and its
# restore, the timer, the boot-time restore, the judge, the authority
# fingerprint and the external witness. It changes files under /etc and
# restores them, so run it only on a throwaway machine as root:
#   sudo bash ansible/roles/host-apply/files/test_vps_host_txn.sh
# The new-login, PAM and firewall checks need a provisioned server; the drill
# in docs/12 proves those. Skips (exit 0) without root or systemd.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ "$(id -u)" -ne 0 ]]; then
  if command -v sudo >/dev/null && sudo -n true 2>/dev/null; then exec sudo bash "$0" "$@"; fi
  echo "test_vps_host_txn: skipped (needs root)"; exit 0
fi
[[ -d /run/systemd/system ]] || { echo "test_vps_host_txn: skipped (no systemd)"; exit 0; }
[[ ! -e /var/lib/vps-host-txn/active ]] || { echo "test_vps_host_txn: a transaction is open here; refusing"; exit 1; }

pass=0; fail=0
ok() { pass=$((pass + 1)); }
bad() { fail=$((fail + 1)); echo "FAIL: $*"; }

B=/var/lib/vps-host-txn
T=/usr/local/sbin/vps-host-txn
install -m 0755 "$HERE/vps-host-txn" "$T"
install -m 0755 "$HERE/vps-host-txn-authority" /usr/local/sbin/vps-host-txn-authority
install -m 0755 "$HERE/vps-txn-witness-pull" /usr/local/sbin/vps-txn-witness-pull
NOTES=/tmp/test-host-txn-notify.log
: > "$NOTES"
had_notify=0; had_env=0
if [[ -e /usr/local/bin/vps-notify ]]; then cp -p /usr/local/bin/vps-notify /usr/local/bin/vps-notify.txn-test; had_notify=1; fi
printf '#!/bin/bash\nprintf "%%s\\n--\\n" "$*" >> %s\n' "$NOTES" > /usr/local/bin/vps-notify
chmod 0755 /usr/local/bin/vps-notify
mkdir -p /etc/vps-scaffold /etc/sudoers.d /etc/sysctl.d /etc/ssh/sshd_config.d
if [[ -f /etc/vps-scaffold/host-apply.env ]]; then cp -p /etc/vps-scaffold/host-apply.env /tmp/txn-test-env; had_env=1; fi
: > /etc/vps-scaffold/host-apply.env
echo "# original" > /etc/sysctl.d/90-txn-test.conf
ipf="$(sysctl -n net.ipv4.ip_forward)"
ssh_svc="$(systemctl is-enabled ssh.service 2>/dev/null || true)"; ssh_sock="$(systemctl is-enabled ssh.socket 2>/dev/null || true)"
# A stand-in for the checks: prints what /tmp/txn-test-verify holds, or a
# full passing set.
STUB=/usr/local/sbin/txn-test-verify
cat > "$STUB" <<'EOF'
#!/bin/bash
if [[ -f /tmp/txn-test-verify ]]; then cat /tmp/txn-test-verify; exit 0; fi
n=0
for c in sshd-config ssh-unit ssh-boot ssh-login admin-sudo pam-accept pam-refuse firewall-ssh firewall-boot no-widening origin packages txn-boot docker caddy; do
  echo "PASS $c: stub"; n=$((n + 1))
done
echo "SKIP external: unverified, stub"; n=$((n + 1))
echo "END $n"
EOF
chmod 0755 "$STUB"
cleanup() {
  systemctl stop vps-host-txn-rollback.timer >/dev/null 2>&1 || true
  rm -f "$B/active" /etc/sudoers.d/txn-test /etc/sysctl.d/90-txn-test.conf /etc/sysctl.d/98-txn-test.conf \
    /etc/ssh/sshd_config.d/txn-test.conf "$STUB" /tmp/txn-test-verify
  sysctl -qw "net.ipv4.ip_forward=$ipf" || true
  [[ "$ssh_svc" == enabled ]] && systemctl enable ssh.service >/dev/null 2>&1 || true
  [[ "$ssh_sock" == enabled ]] && systemctl enable ssh.socket >/dev/null 2>&1 || true
  if (( had_notify )); then mv -f /usr/local/bin/vps-notify.txn-test /usr/local/bin/vps-notify; else rm -f /usr/local/bin/vps-notify; fi
  if (( had_env )); then mv -f /tmp/txn-test-env /etc/vps-scaffold/host-apply.env; else rm -f /etc/vps-scaffold/host-apply.env; fi
  rm -rf /var/lib/vps-txn-witness /root/txnfakebin /opt/txn-test-witness /etc/ssh/txn-keys
  rm -f /etc/ssh/sshd_config.d/05-txn.conf /etc/ssh/sshd_config.d/zz-txn.conf /etc/sudoers.d/txn-a /etc/sudoers.d/txn-b /etc/sudoers.d/txn-w /etc/txn-origin-test.conf
  id txnadm >/dev/null 2>&1 && userdel -r txnadm >/dev/null 2>&1 || true
}
trap cleanup EXIT
SHA=0123456789abcdef0123456789abcdef01234567
export VPS_HOST_TXN_TEST_VERIFY="$STUB"
change() {
  echo "nobody ALL=(ALL) NOPASSWD: /bin/true" > /etc/sudoers.d/txn-test; chmod 0440 /etc/sudoers.d/txn-test
  echo "# changed" > /etc/sysctl.d/90-txn-test.conf
  echo "DenyUsers nobody-txn-test" > /etc/ssh/sshd_config.d/txn-test.conf
}
restored() {
  [[ ! -e /etc/sudoers.d/txn-test && ! -e /etc/ssh/sshd_config.d/txn-test.conf ]] \
    && [[ "$(cat /etc/sysctl.d/90-txn-test.conf)" == "# original" ]]
}
clear_hist() { rm -f /var/lib/vps-host-apply/last-failed /var/lib/vps-host-apply/rolled-back /var/lib/vps-host-apply/needs-person; }

# 1. begin prints the id and the transaction's own copy of the tool; commit
#    keeps the change and removes the timer.
out="$($T begin --scaffold "$SHA" --seconds 600 2>/dev/null)"
read -r id tool <<<"$out"
[[ "$id" =~ ^[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}$ && "$tool" == "$B/$id/vps-host-txn" && -x "$tool" ]] && ok || bad "begin printed '$out'"
grep -q '^snapshot_sha256=[0-9a-f]\{64\}$' "$B/active" && ok || bad "the snapshot's checksum is not recorded"
systemctl cat vps-host-txn-rollback.service 2>/dev/null | grep -q "ExecStart=.*$B/$id/vps-host-txn" && ok || bad "the timer does not run the transaction's copy"
[[ "$(stat -c %a "$B")" == 700 ]] && ok || bad "the snapshot directory is not root-only"
for p in etc/passwd etc/shadow etc/group usr/share/pam-configs etc/profile usr/local/sbin/vps-host-txn; do
  tar -tf "$B/$id/snapshot.tar" | grep "^$p" >/dev/null && ok || bad "the snapshot lacks /$p"
done
$T begin --scaffold "$SHA" --seconds 600 >/dev/null 2>&1 && bad "a second transaction opened" || ok
change
"$tool" commit
[[ ! -e "$B/active" ]] && ok || bad "commit left the transaction open"
systemctl is-active --quiet vps-host-txn-rollback.timer && bad "commit left the timer armed" || ok
[[ -e /etc/sudoers.d/txn-test ]] && ok || bad "commit undid the change"
rm -f /etc/sudoers.d/txn-test /etc/ssh/sshd_config.d/txn-test.conf; echo "# original" > /etc/sysctl.d/90-txn-test.conf

# 2. Lock contention: begin and commit fail instead of reporting success.
( exec 9>"$B/lock"; flock 9; sleep 8 ) & sleep 1
rc=0; VPS_HOST_TXN_LOCK_WAIT=2 $T begin --scaffold "$SHA" --seconds 600 >/dev/null 2>&1 || rc=$?
[[ $rc -ne 0 && ! -e "$B/active" ]] && ok || bad "begin under a held lock exited $rc"
wait
read -r id tool <<<"$($T begin --scaffold "$SHA" --seconds 600 2>/dev/null)"
( exec 9>"$B/lock"; flock 9; sleep 8 ) & sleep 1
rc=0; VPS_HOST_TXN_LOCK_WAIT=2 "$tool" commit >/dev/null 2>&1 || rc=$?
[[ $rc -ne 0 && -e "$B/active" ]] && ok || bad "commit under a held lock exited $rc and left active=$([[ -e $B/active ]] && echo yes)"
wait; "$tool" commit

# 3. A rollback restores added, changed and removed files, and alerts.
: > "$NOTES"; clear_hist
read -r id tool <<<"$($T begin --scaffold "$SHA" --seconds 600 2>/dev/null)"
change
"$tool" rollback --reason "a test" >/dev/null
restored && ok || bad "rollback did not restore the files"
grep -q "a test" "$NOTES" && ok || bad "rollback sent no alert"
[[ "$(cut -d' ' -f1,2 /var/lib/vps-host-apply/last-failed)" == "$SHA 1" ]] && ok || bad "rollback did not count the failed night"
clear_hist

# 4. A move that fails part-way (a full disk): the path stays as the play left
#    it, the transaction stays open, and a retry is armed.
: > "$NOTES"
read -r id tool <<<"$($T begin --scaffold "$SHA" --seconds 600 2>/dev/null)"
echo "x ALL=(ALL) NOPASSWD: ALL" > /etc/sudoers.d/txn-test; chmod 0440 /etc/sudoers.d/txn-test
# Not under /tmp, which a hardened server mounts noexec.
mkdir -p /root/txnfakebin
cat > /root/txnfakebin/mv <<'EOF'
#!/bin/bash
for a in "$@"; do case "$a" in */.vps-txn-stage-*/etc/sudoers.d) echo "mv: no space left on device" >&2; exit 1 ;; esac; done
exec /usr/bin/mv "$@"
EOF
chmod 0755 /root/txnfakebin/mv
rc=0; PATH="/root/txnfakebin:$PATH" "$tool" rollback --reason "full disk" >/dev/null 2>&1 || rc=$?
[[ -d /etc/sudoers.d && -e /etc/sudoers.d/txn-test ]] && ok || bad "a failed move lost /etc/sudoers.d"
[[ $rc -ne 0 && -e "$B/active" ]] && ok || bad "a failed restore closed the transaction (rc=$rc)"
systemctl is-active --quiet vps-host-txn-rollback.timer && ok || bad "a failed restore left no retry armed"
grep -q "could not complete; retrying" "$NOTES" && ok || bad "a failed restore sent no alert"
"$tool" rollback --reason "retry" >/dev/null
[[ ! -e /etc/sudoers.d/txn-test && ! -e "$B/active" ]] && ok || bad "the retried rollback did not restore"
clear_hist

# 5. A damaged snapshot is refused, by the rollback and at boot.
: > "$NOTES"
read -r id tool <<<"$($T begin --scaffold "$SHA" --seconds 600 2>/dev/null)"
echo "DenyUsers nobody-txn-test" > /etc/ssh/sshd_config.d/txn-test.conf
sz=$(stat -c %s "$B/$id/snapshot.tar"); head -c $((sz / 2)) "$B/$id/snapshot.tar" > "$B/$id/snapshot.half"; mv -f "$B/$id/snapshot.half" "$B/$id/snapshot.tar"
rc=0; "$tool" rollback --reason "damaged" >/dev/null 2>&1 || rc=$?
[[ $rc -ne 0 && -d /etc/ssh && -e /etc/ssh/sshd_config.d/txn-test.conf ]] && ok || bad "a damaged snapshot was applied (rc=$rc)"
grep -q "snapshot damaged" "$NOTES" && ok || bad "a damaged snapshot sent no alert"
rc=0; "$tool" boot-restore >/dev/null 2>&1 || rc=$?
[[ $rc -ne 0 ]] && grep -q '^damaged' "$B/pending-alert" && ok || bad "boot-restore applied a damaged snapshot"
rm -f "$B/active" "$B/pending-alert" /etc/ssh/sshd_config.d/txn-test.conf; systemctl stop vps-host-txn-rollback.timer >/dev/null 2>&1 || true

# 6. The timer rolls back an uncommitted transaction by itself.
: > "$NOTES"
read -r id tool <<<"$($T begin --scaffold "$SHA" --seconds 5 2>/dev/null)"
change
for _ in $(seq 1 90); do grep -q "time limit" "$NOTES" && break; sleep 1; done
restored && ok || bad "the timer did not restore the files"
grep -q "not committed within its time limit" "$NOTES" && ok || bad "the timer's rollback sent no alert"
clear_hist

# 7. A reboot: boot-restore puts the files back and leaves the alert for later.
: > "$NOTES"
read -r id tool <<<"$($T begin --scaffold "$SHA" --seconds 600 2>/dev/null)"
change
systemctl stop vps-host-txn-rollback.timer   # as a reboot would
"$tool" boot-restore
restored && ok || bad "boot-restore did not restore the files"
[[ -f "$B/pending-alert" ]] && ok || bad "boot-restore left no alert for postboot"
VPS_HOST_TXN_POSTBOOT_DELAY=0 $T postboot >/dev/null 2>&1 || true
grep -q "rolled back at boot" "$NOTES" && ok || bad "postboot sent no alert"
clear_hist

# 8. A transaction held for a planned reboot is not restored at boot; postboot
#    commits it when the checks pass, and rolls it back when they do not.
: > "$NOTES"
read -r id tool <<<"$($T begin --scaffold "$SHA" --seconds 600 2>/dev/null)"
change
"$tool" hold-for-reboot
systemctl is-active --quiet vps-host-txn-rollback.timer && bad "hold left the timer armed" || ok
"$tool" boot-restore
[[ -e /etc/sudoers.d/txn-test ]] && grep -q '^phase=rebooted' "$B/active" && ok || bad "boot-restore restored a held transaction"
VPS_HOST_TXN_POSTBOOT_DELAY=0 "$tool" postboot >/dev/null 2>&1 || true
[[ ! -e "$B/active" && -e /etc/sudoers.d/txn-test ]] && grep -q "Planned reboot verified" "$NOTES" && ok || bad "postboot did not commit a passing held transaction"
rm -f /etc/sudoers.d/txn-test /etc/ssh/sshd_config.d/txn-test.conf; echo "# original" > /etc/sysctl.d/90-txn-test.conf
read -r id tool <<<"$($T begin --scaffold "$SHA" --seconds 600 2>/dev/null)"
change
"$tool" hold-for-reboot
"$tool" boot-restore
printf 'PASS sshd-config: x\nFAIL ssh-login: refused\nEND 2\n' > /tmp/txn-test-verify
touch "$B/rebooted-after-rollback"   # so the test does not reboot this machine
VPS_HOST_TXN_POSTBOOT_DELAY=0 "$tool" postboot >/dev/null 2>&1 || true
rm -f /tmp/txn-test-verify "$B/rebooted-after-rollback"
restored && [[ ! -e "$B/active" ]] && ok || bad "postboot did not roll back a held transaction whose checks fail"
clear_hist

# 9. The judge: empty or partial output, a missing tool, a missing live-state
#    check and an unverified witness are all problems.
J() { printf '%b' "$1" > /tmp/judge-after; $T judge --after /tmp/judge-after "${@:2}" >/dev/null 2>&1; }
J '' && bad "empty output was judged fine" || ok
J 'PASS sshd-config: x\nPASS ssh-unit: x\nEND 2\n' && bad "partial output was judged fine" || ok
full="$("$STUB")"
J "$full\n" && ok || bad "a full passing set was judged a problem"
J "$(sed '$d' <<<"$full")\n" && bad "output without END was judged fine" || ok
J "$(sed 's/^PASS pam-accept: stub/FAIL pam-accept: the PAM probe is not installed/' <<<"$full")\n" && bad "a missing PAM probe was judged fine" || ok
J "$full\n" --live-state audit && bad "a live-state check that never ran was judged fine" || ok
J "$full\n" --require-witness && bad "an unverified witness passed a witness-required change" || ok
J "$(sed 's/^SKIP external: unverified, stub/FAIL external: down/' <<<"$full")\n" && bad "a witness that says down was judged fine" || ok
printf '%s\n' "$full" > /tmp/judge-before
J "$(sed 's/^PASS docker: stub/FAIL docker: down/' <<<"$full")\n" --baseline /tmp/judge-before && bad "Docker stopping was judged fine" || ok
unset VPS_HOST_TXN_TEST_VERIFY
out="$(TMPDIR=/nonexistent $T verify 2>/dev/null || true)"; printf '%s\n' "$out" > /tmp/judge-after
$T judge --after /tmp/judge-after >/dev/null 2>&1 && bad "verify with no usable TMPDIR was judged fine" || ok
tail -1 <<<"$out" | grep -q '^END [0-9]*$' && ok || bad "verify did not end with END"
export VPS_HOST_TXN_TEST_VERIFY="$STUB"

# 10. The witness: a root-owned executable under root-owned directories only;
#     exit 0, 1 and anything else give PASS, FAIL and SKIP.
unset VPS_HOST_TXN_TEST_VERIFY
W=/usr/local/sbin/txn-test-witness
for want in "0:PASS external" "1:FAIL external" "75:SKIP external"; do
  printf '#!/bin/sh\necho "witness says %s"\nexit %s\n' "${want%%:*}" "${want%%:*}" > $W; chmod 0755 $W
  echo "HOST_APPLY_EXTERNAL_CHECK=$W" > /etc/vps-scaffold/host-apply.env
  { $T verify 2>/dev/null || true; } | grep -q "^${want#*:}:" && ok || bad "a witness exiting ${want%%:*} should give ${want#*:}"
done
mkdir -p /opt/txn-test-witness; chown 1000:1000 /opt/txn-test-witness; cp $W /opt/txn-test-witness/check
echo "HOST_APPLY_EXTERNAL_CHECK=/opt/txn-test-witness/check" > /etc/vps-scaffold/host-apply.env
{ $T verify 2>/dev/null || true; } | grep -q "^SKIP external: unverified, the witness sits under" && ok || bad "a witness under a user-owned directory was run"
rm -f $W; : > /etc/vps-scaffold/host-apply.env
export VPS_HOST_TXN_TEST_VERIFY="$STUB"
P=/usr/local/sbin/vps-txn-witness-pull
rm -rf /var/lib/vps-txn-witness
rc=0; WITNESS_PULL_WAIT=2 $P --since "$(date +%s)" >/dev/null || rc=$?
[[ $rc -eq 75 ]] && ok || bad "a pull witness with no beats should be unverified (exit $rc)"
# Beats run outside this shell's SSH session (systemd-run), as a beat over a
# new connection would; a beat from an older session counts from its start.
beat() { systemd-run --quiet --wait --collect --pipe "$P" --beat >/dev/null; }
beat; s=$(( $(date +%s) + 1 ))
rc=0; WITNESS_PULL_WAIT=3 $P --since "$s" >/dev/null || rc=$?
[[ $rc -eq 1 ]] && ok || bad "silence after a recent beat should be down (exit $rc)"
s=$(( $(date +%s) - 1 )); (sleep 2; beat) &
rc=0; WITNESS_PULL_WAIT=10 $P --since "$s" >/dev/null || rc=$?
[[ $rc -eq 0 ]] && ok || bad "a beat after --since should be up (exit $rc)"
wait
# A beat through a connection opened before the check (a kept-open session,
# here a process named sshd that started earlier) does not count.
cp /bin/bash /root/txnfakebin/sshd 2>/dev/null || { mkdir -p /root/txnfakebin; cp /bin/bash /root/txnfakebin/sshd; }
beat
( /root/txnfakebin/sshd -c "sleep 3; $P --beat >/dev/null" ) &
sleep 2; s="$(date +%s)"
rc=0; WITNESS_PULL_WAIT=4 $P --since "$s" >/dev/null || rc=$?
wait
[[ $rc -eq 1 ]] && ok || bad "a beat from a connection older than the check counted (exit $rc)"

# 11. Boot checks: SSH that would not start at the next boot fails ssh-boot.
unset VPS_HOST_TXN_TEST_VERIFY
systemctl disable ssh.service ssh.socket >/dev/null 2>&1 || true
{ $T verify 2>/dev/null || true; } | grep -q '^FAIL ssh-boot:' && ok || bad "disabled SSH units did not fail ssh-boot"
[[ "$ssh_svc" == enabled ]] && systemctl enable ssh.service >/dev/null 2>&1 || true
[[ "$ssh_sock" == enabled ]] && systemctl enable ssh.socket >/dev/null 2>&1 || true
export VPS_HOST_TXN_TEST_VERIFY="$STUB"

# 12. A sysctl value set by a file the play added comes back at rollback.
sysctl -qw net.ipv4.ip_forward=1
read -r id tool <<<"$($T begin --scaffold "$SHA" --seconds 600 2>/dev/null)"
echo "net.ipv4.ip_forward = 0" > /etc/sysctl.d/98-txn-test.conf; sysctl -q --system >/dev/null 2>&1 || true
"$tool" rollback --reason sysctl >/dev/null
[[ ! -e /etc/sysctl.d/98-txn-test.conf && "$(sysctl -n net.ipv4.ip_forward)" == 1 ]] && ok || bad "the running ip_forward was not put back ($(sysctl -n net.ipv4.ip_forward))"
sysctl -qw "net.ipv4.ip_forward=$ipf"; clear_hist

# 13. No widening: a new sudo rule, a new authorized key or a new listening
#     port fails no-widening (16 tests a person's approval).
unset VPS_HOST_TXN_TEST_VERIFY
widen_check() { { "$tool" verify 2>/dev/null || true; } | grep -E '^(PASS|FAIL) no-widening:'; }
read -r id tool <<<"$($T begin --scaffold "$SHA" --seconds 600 2>/dev/null)"
widen_check | grep -q '^PASS' && ok || bad "no-widening failed with nothing changed: $(widen_check)"
echo "nobody ALL=(ALL) NOPASSWD: ALL" > /etc/sudoers.d/txn-test; chmod 0440 /etc/sudoers.d/txn-test
widen_check | grep -q '^FAIL.*sudoers' && ok || bad "a new sudo rule did not fail no-widening: $(widen_check)"
rm -f /etc/sudoers.d/txn-test
mkdir -p /root/.ssh; cp -a /root/.ssh/authorized_keys /tmp/txn-test-ak 2>/dev/null || : > /tmp/txn-test-ak
echo "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOv1Fv1E1u3rSnlKZ3KZ0dK4b2bq1Q6Q7rZcVQ5o7y5y txn-test" >> /root/.ssh/authorized_keys
widen_check | grep -q '^FAIL.*key root' && ok || bad "a new authorized key did not fail no-widening: $(widen_check)"
cp -a /tmp/txn-test-ak /root/.ssh/authorized_keys
python3 -c 'import socket,time; s=socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); s.bind(("0.0.0.0", 47123)); s.listen(); time.sleep(30)' & lpid=$!
sleep 1
widen_check | grep -q '^FAIL.*47123' && ok || bad "a new listening port did not fail no-widening: $(widen_check)"
kill $lpid 2>/dev/null || true; wait $lpid 2>/dev/null || true
"$tool" commit
export VPS_HOST_TXN_TEST_VERIFY="$STUB"

# 14. A rolled-back widening leaves a needs-person record for vps-host-apply.
read -r id tool <<<"$($T begin --scaffold "$SHA" --seconds 600 2>/dev/null)"
"$tool" rollback --reason "the change widens access, which needs a person (test)" >/dev/null
grep -q "^$SHA the change widens access" /var/lib/vps-host-apply/needs-person && ok || bad "no needs-person record after a widening"
clear_hist

# 16. The widening comparison (the final review's cases). Each change is made
#     inside a transaction and must fail no-widening; the rollback removes it.
if command -v sshd >/dev/null && [[ -d /etc/ssh ]]; then
  unset VPS_HOST_TXN_TEST_VERIFY
  id txnadm >/dev/null 2>&1 || useradd -m -s /bin/bash txnadm
  getent group docker >/dev/null || groupadd -r docker
  nw() { { "$T" verify 2>/dev/null || true; } | grep -E '^(PASS|FAIL) no-widening:'; }
  wbegin() { read -r id tool <<<"$($T begin --scaffold "$SHA" --seconds 900 2>/dev/null)"; }
  wcase() {  # wcase LABEL: no-widening must fail now; then roll back
    nw | grep -q '^FAIL' && ok || bad "a widening slipped through: $1 ($(nw | head -c 200))"
    "$tool" rollback --reason "test" >/dev/null 2>&1 || true
  }
  dropin() { [[ -d /etc/ssh/sshd_config.d ]] && grep -qiE '^\s*include\s+/etc/ssh/sshd_config.d' /etc/ssh/sshd_config; }
  if dropin; then
    printf 'AllowUsers root zed\n' > /etc/ssh/sshd_config.d/05-txn.conf
    wbegin; printf 'AllowUsers root txnadm zed\n' > /etc/ssh/sshd_config.d/05-txn.conf; wcase "AllowUsers gains a name in the middle"
    printf 'DenyUsers bad1 txnadm bad2\n' > /etc/ssh/sshd_config.d/05-txn.conf
    wbegin; printf 'DenyUsers bad1 bad2\n' > /etc/ssh/sshd_config.d/05-txn.conf; wcase "DenyUsers loses a name in the middle"
    rm -f /etc/ssh/sshd_config.d/05-txn.conf
    wbegin; printf 'Match Address 198.51.100.0/24\n  PasswordAuthentication yes\n' > /etc/ssh/sshd_config.d/zz-txn.conf; wcase "a Match Address block relaxes passwords"
    [[ ! -e /etc/ssh/sshd_config.d/zz-txn.conf ]] && ok || bad "the Match block survived the rollback"
    wbegin; printf 'Match User txnadm\n  AuthorizedKeysFile /etc/ssh/txn-keys/%%u\n' > /etc/ssh/sshd_config.d/zz-txn.conf
    mkdir -p /etc/ssh/txn-keys; echo "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOv1Fv1E1u3rSnlKZ3KZ0dK4b2bq1Q6Q7rZcVQ5o7y5y t" > /etc/ssh/txn-keys/txnadm
    wcase "a Match User block points at another key file"
    [[ ! -e /etc/ssh/txn-keys ]] && ok || bad "the other key file survived the rollback"
  fi
  wbegin; install -d -m 0700 /root/.ssh
  echo "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOv1Fv1E1u3rSnlKZ3KZ0dK4b2bq1Q6Q7rZcVQ5o7y5y t" >> /root/.ssh/authorized_keys2
  wcase "a key in authorized_keys2"
  [[ ! -e /root/.ssh/authorized_keys2 ]] && ok || bad "authorized_keys2 survived the rollback"
  wbegin; usermod -g docker txnadm; wcase "a login account's primary group becomes docker"
  [[ "$(id -gn txnadm)" == txnadm ]] && ok || bad "the primary group was not put back ($(id -gn txnadm))"
  wbegin; mkdir -p /etc/systemd/system/docker.socket.d; printf '[Socket]\nSocketMode=0666\n' > /etc/systemd/system/docker.socket.d/txn.conf
  systemctl daemon-reload; wcase "docker.socket opened to every user"; systemctl daemon-reload
  wbegin; mkdir -p /etc/polkit-1/rules.d
  printf 'polkit.addRule(function(a, s) { if (s.user == "txnadm") return polkit.Result.YES; });\n' > /etc/polkit-1/rules.d/00-txn.rules
  wcase "a polkit rule"
  [[ ! -e /etc/polkit-1/rules.d/00-txn.rules ]] && ok || bad "the polkit rule survived the rollback"
  wbegin; printf 'auth optional pam_group.so\n' >> /etc/pam.d/sshd; wcase "pam_group at sign-in"
  if command -v ufw >/dev/null && [[ -f /etc/ufw/before.rules ]]; then
    wbegin; sed -i 's/^# End required lines$/# End required lines\n-A ufw-before-input -p tcp --dport 8080 -j ACCEPT/' /etc/ufw/before.rules
    wcase "a raw ACCEPT in before.rules"
  fi
  # A person's approval covers only the lines it names.
  wbegin; echo "txnadm ALL=(ALL) NOPASSWD: ALL" > /etc/sudoers.d/txn-a; chmod 0440 /etc/sudoers.d/txn-a
  nw >/dev/null; cp "$B/$id/widening.txt" /tmp/txn-approved
  "$tool" rollback --reason test >/dev/null 2>&1 || true
  read -r id tool <<<"$($T begin --scaffold "$SHA" --seconds 900 --allow-widening /tmp/txn-approved 2>/dev/null)"
  echo "txnadm ALL=(ALL) NOPASSWD: ALL" > /etc/sudoers.d/txn-a; chmod 0440 /etc/sudoers.d/txn-a
  nw | grep -q '^PASS no-widening: widened only as a person approved' && ok || bad "the approved widening failed: $(nw)"
  echo "nobody ALL=(ALL) NOPASSWD: ALL" > /etc/sudoers.d/txn-b; chmod 0440 /etc/sudoers.d/txn-b
  nw | grep -q '^FAIL.*txn-b' && ok || bad "a second, unapproved widening passed with the approval: $(nw)"
  "$tool" rollback --reason test >/dev/null 2>&1 || true
  [[ ! -e /etc/sudoers.d/txn-a && ! -e /etc/sudoers.d/txn-b ]] && ok || bad "the sudoers files survived the rollback"
  # The origin check: with --strict, a configuration file changed outside the
  # snapshot fails it.
  read -r id tool <<<"$($T begin --scaffold "$SHA" --seconds 900 --strict 2>/dev/null)"
  { "$tool" verify 2>/dev/null || true; } | grep -q '^PASS origin:' && ok || bad "origin failed with nothing changed"
  echo "# txn" > /etc/txn-origin-test.conf
  { "$tool" verify 2>/dev/null || true; } | grep -q '^FAIL origin:.*txn-origin-test' && ok || bad "a file outside the snapshot passed origin"
  "$tool" commit
  read -r id tool <<<"$($T begin --scaffold "$SHA" --seconds 900 --strict 2>/dev/null)"
  # The same contents rewritten (a newer time only) is no change.
  cp -p /etc/txn-origin-test.conf /tmp/txn-o; cat /tmp/txn-o > /etc/txn-origin-test.conf; touch /etc/txn-origin-test.conf
  { "$tool" verify 2>/dev/null || true; } | grep -q '^PASS origin:' && ok || bad "a file rewritten with the same contents failed origin"
  # A file the play manages beside access (fail2ban) is saved, so covered.
  mkdir -p /etc/fail2ban/jail.d; echo "# txn" > /etc/fail2ban/jail.d/txn-test.conf
  { "$tool" verify 2>/dev/null || true; } | grep -q '^PASS origin:' && ok || bad "a fail2ban file failed origin: $("$tool" verify 2>/dev/null | grep origin)"
  "$tool" rollback --reason test >/dev/null 2>&1 || true
  [[ ! -e /etc/fail2ban/jail.d/txn-test.conf ]] && ok || bad "the rollback kept the new fail2ban file"
  rm -f /etc/txn-origin-test.conf /tmp/txn-o
  # A rollback puts back the files the origin check watches: a file the play
  # added is removed, and a changed one comes back as it was (the second
  # final review, M-A).
  echo "# keep" > /etc/txn-origin-keep.conf
  read -r id tool <<<"$($T begin --scaffold "$SHA" --seconds 900 --strict 2>/dev/null)"
  echo '* * * * * root /bin/true # txn' > /etc/cron.d/txn-origin
  echo "# changed" > /etc/txn-origin-keep.conf
  mkdir -p /etc/systemd/system/txn-adv.service.d; printf '[Service]\nUser=root\n' > /etc/systemd/system/txn-adv.service.d/x.conf
  { "$tool" verify 2>/dev/null || true; } | grep -q '^FAIL origin:.*txn-origin' && ok || bad "the origin changes were not found"
  : > "$NOTES"
  "$tool" rollback --reason "the play changed files outside the transaction's saved files, which needs a person (test)" >/dev/null 2>&1 || true
  [[ ! -e /etc/cron.d/txn-origin && ! -e /etc/systemd/system/txn-adv.service.d/x.conf ]] && ok || bad "a file the play added outside the saved groups survived the rollback"
  [[ "$(cat /etc/txn-origin-keep.conf)" == "# keep" ]] && ok || bad "a changed file outside the saved groups was not put back"
  grep -q "also put back the configuration files" "$NOTES" && ! grep -q "still differ" "$NOTES" && ok || bad "the alert does not say what was put back: $(head -c 600 "$NOTES")"
  grep -qx 'origin /etc/cron.d/txn-origin' /var/lib/vps-host-apply/needs-person.lines && ok || bad "the refused files are not in needs-person.lines"
  rm -rf /etc/txn-origin-keep.conf /etc/systemd/system/txn-adv.service.d /var/lib/vps-host-apply/needs-person /var/lib/vps-host-apply/needs-person.lines
  clear_hist
  # An approval names files; the origin check still runs and fails on any
  # other (M-B).
  printf 'origin /etc/cron.d/txn-ok\n' > /tmp/txn-approved
  read -r id tool <<<"$($T begin --scaffold "$SHA" --seconds 900 --strict --allow-widening /tmp/txn-approved 2>/dev/null)"
  echo '# approved' > /etc/cron.d/txn-ok
  { "$tool" verify 2>/dev/null || true; } | grep -q '^PASS origin: changed outside the saved files only as a person approved' && ok || bad "an approved file failed origin"
  echo '# not approved' > /etc/cron.d/txn-other
  o="$({ "$tool" verify 2>/dev/null || true; } | grep '^FAIL origin:' || true)"
  [[ "$o" == *txn-other* && "$o" != *txn-ok* ]] && ok || bad "an unapproved file beside an approved one: ${o:-passed}"
  "$tool" rollback --reason test >/dev/null 2>&1 || true
  [[ ! -e /etc/cron.d/txn-ok && ! -e /etc/cron.d/txn-other ]] && ok || bad "the rollback kept the approved run's files"
  rm -f /tmp/txn-approved /var/lib/vps-host-apply/needs-person /var/lib/vps-host-apply/needs-person.lines
  clear_hist
  # Unattended upgrades skip their run while a transaction is held for the
  # planned reboot (H-A).
  # A run the timer started already (a fresh VM upgrades itself) is not this
  # test's to judge: wait for it to end first, or skip.
  for _ in $(seq 1 120); do systemctl is-active --quiet apt-daily-upgrade.service || break; sleep 10; done
  if systemctl is-active --quiet apt-daily-upgrade.service; then
    echo "test_vps_host_txn: apt-daily-upgrade case skipped (an upgrade is already running)"
  elif systemctl cat apt-daily-upgrade.service >/dev/null 2>&1; then
    had_gate=0; [[ -e /etc/systemd/system/apt-daily-upgrade.service.d/host-txn.conf ]] && had_gate=1
    install -D -m 0644 "$HERE/apt-daily-upgrade-txn.conf" /etc/systemd/system/apt-daily-upgrade.service.d/host-txn.conf
    systemctl daemon-reload
    read -r id tool <<<"$($T begin --scaffold "$SHA" --seconds 900 2>/dev/null)"
    "$tool" hold-for-reboot >/dev/null 2>&1
    since="$(date '+%Y-%m-%d %H:%M:%S')"
    systemctl start apt-daily-upgrade.service || true
    journalctl -u apt-daily-upgrade.service --since "$since" --no-pager -o cat | grep "exec-condition" >/dev/null \
      && ok || bad "apt-daily-upgrade ran while a transaction was held"
    { "$tool" verify 2>/dev/null || true; } | grep -q '^PASS no-widening' && ok || bad "the held transaction sees a widening after the skipped upgrade"
    "$tool" commit
    rm -f /run/vps-job-notes/apt-daily-upgrade.service
    (( had_gate )) || { rm -f /etc/systemd/system/apt-daily-upgrade.service.d/host-txn.conf; systemctl daemon-reload; }
    clear_hist
  fi
  # A fresh server has no /usr/local/lib/systemd; begin --strict must still open.
  moved=0; [[ -d /usr/local/lib/systemd ]] && { mv /usr/local/lib/systemd /usr/local/lib/systemd.txn-test; moved=1; }
  read -r id tool <<<"$($T begin --scaffold "$SHA" --seconds 900 --strict 2>/dev/null)"
  [[ -n "${id:-}" && -s "$B/$id/manifest-before.txt" ]] && ok || bad "begin --strict failed with a manifest directory missing"
  [[ -n "${tool:-}" ]] && "$tool" commit
  (( moved )) && mv /usr/local/lib/systemd.txn-test /usr/local/lib/systemd
  rm -f "$B/$id/allowed.txt" /tmp/txn-approved
  clear_hist
  export VPS_HOST_TXN_TEST_VERIFY="$STUB"
fi

# 17. The judge: a check printed twice fails, and a live-state check is
#     matched by its exact name.
recount() { awk '/^END / { next } { print; n++ } END { print "END " n }'; }
dupe="$(sed 's/^PASS ssh-login: stub/FAIL ssh-login: x\nPASS ssh-login: stub/' <<<"$("$STUB")" | recount)"
J "$dupe\n" && bad "a check printed FAIL then PASS was judged fine" || ok
ls_out="$( { "$STUB"; echo "PASS live-state-auditd: x"; } | recount)"
J "$ls_out\n" --live-state audit && bad "live-state audit was satisfied by live-state-auditd" || ok

# 18. A rollback whose reason is a widening never returns to the play's state,
#     however the restored state fares.
read -r id tool <<<"$($T begin --scaffold "$SHA" --seconds 600 2>/dev/null)"
echo "txnadm ALL=(ALL) NOPASSWD: ALL" > /etc/sudoers.d/txn-w; chmod 0440 /etc/sudoers.d/txn-w 2>/dev/null || true
"$STUB" | sed 's/^PASS no-widening: stub/FAIL no-widening: widened/' > /tmp/txn-after
printf 'FAIL ssh-login: x\nFAIL pam-accept: x\nEND 2\n' > /tmp/txn-test-verify
"$tool" rollback --reason "the change widens access, which needs a person (test)" --after /tmp/txn-after >/dev/null 2>&1 || true
rm -f /tmp/txn-test-verify /tmp/txn-after
[[ ! -e /etc/sudoers.d/txn-w ]] && ok || bad "a widened state was put back after its rollback"
rm -f /etc/sudoers.d/txn-w; clear_hist

# 19. The snapshot is compressed, three closed transactions are kept, and a
#     begin with too little free space refuses before it saves anything.
read -r id tool <<<"$($T begin --scaffold "$SHA" --seconds 600 2>/dev/null)"
magic="$(head -c4 "$B/$id/snapshot.tar" | od -An -tx1 | tr -d ' \n')"
[[ "$magic" == 28b52ffd || "$magic" == 1f8b* ]] && ok || bad "the snapshot is not compressed (magic $magic)"
"$tool" rollback --reason "test" >/dev/null 2>&1 || true
[[ ! -e "$B/active" ]] && ok || bad "a compressed snapshot did not roll back"
read -r id tool <<<"$($T begin --scaffold "$SHA" --seconds 600 2>/dev/null)"
"$tool" commit
n="$(find "$B" -mindepth 1 -maxdepth 1 -type d -name '2*' | wc -l)"
(( n <= 4 )) && ok || bad "more than three closed transactions were kept ($n directories)"
before="$(find "$B" -mindepth 1 -maxdepth 1 -type d -name '2*' | wc -l)"
out="$(VPS_HOST_TXN_MIN_FREE_MB=999999999 "$T" begin --scaffold "$SHA" --seconds 600 2>&1)" && bad "begin opened with too little free space" || ok
[[ "$out" == *"MB is free under"*"no transaction was opened"* ]] && ok || bad "the refusal does not say why: $out"
[[ ! -e "$B/active" && "$(find "$B" -mindepth 1 -maxdepth 1 -type d -name '2*' | wc -l)" -le "$before" ]] && ok || bad "a refused begin left a transaction or a partial snapshot"
clear_hist

# 20. Packages (the fourth review, H-B and H-C): a transaction never undoes a
#     package change. A changed version or installed state fails the
#     packages check and asks for a person; the rollback restores the
#     configuration as for any other refusal, never purges, never shields a
#     file, and names the packages. A hold alone is no change. After every
#     rollback, a widening that remains is an urgent alert.
if command -v dpkg-deb >/dev/null; then
  unset VPS_HOST_TXN_TEST_VERIFY
  W=/root/txndebs; rm -rf "$W"; mkdir -p "$W"
  mk() {   # mk NAME VERSION DEPENDS WORD
    local d="$W/$1-$2"; mkdir -p "$d/DEBIAN" "$d/etc/$1" "$d/usr/lib/systemd/system"
    printf 'Package: %s\nVersion: %s\nArchitecture: all\nMaintainer: t <t@example.invalid>\nDescription: t\n' "$1" "$2" > "$d/DEBIAN/control"
    [[ -n "$3" ]] && echo "Depends: $3" >> "$d/DEBIAN/control"
    echo "$4" > "$d/etc/$1/$1.conf"; echo "/etc/$1/$1.conf" > "$d/DEBIAN/conffiles"
    printf '[Service]\nExecStart=/bin/true\n' > "$d/usr/lib/systemd/system/$1.service"
    dpkg-deb -b --root-owner-group "$d" "$W/$1_$2.deb" >/dev/null
  }
  st() { local p; for p in "$@"; do printf '%s=%s ' "$p" "$(dpkg-query -W -f='${Version}/${db:Status-Abbrev}' "$p" 2>/dev/null || echo absent)"; done; }
  mk advold 1 "" v1; mk advold 2 advnew v2; mk advnew 1 "" n1; mk advdep 1 advold d1
  dpkg --purge advdep advold advnew >/dev/null 2>&1 || true
  dpkg -i "$W/advold_1.deb" "$W/advdep_1.deb" >/dev/null
  # Q1/Q2: advold 1 (advdep depends on it) upgraded to 2, which newly
  # depends on advnew. The rollback purges nothing and removes no package.
  read -r id tool <<<"$($T begin --scaffold "$SHA" --seconds 900 --strict 2>/dev/null)"
  dpkg -i "$W/advnew_1.deb" "$W/advold_2.deb" >/dev/null
  { "$tool" verify 2>/dev/null || true; } | grep -q '^FAIL packages: the play changed packages, which needs a person: .*advnew.*advold' \
    && ok || bad "a package change did not fail the packages check: $("$tool" verify 2>/dev/null | grep packages)"
  : > "$NOTES"
  "$tool" rollback --reason "the play changed packages, which needs a person (test)" >/dev/null 2>&1 || true
  after="$(st advold advnew advdep)"
  [[ "$after" == *"advold=2/ii"* && "$after" == *"advnew=1/ii"* && "$after" == *"advdep=1/ii"* ]] \
    && ok || bad "the rollback changed packages: $after"
  grep -q "changed these packages, and the rollback left them as the play left them.*advnew.*advold" "$NOTES" \
    && ok || bad "the alert does not name the changed packages: $(head -c 600 "$NOTES")"
  grep -q "^[0-9a-f]\{40\} the play changed packages" /var/lib/vps-host-apply/needs-person && ok || bad "a package change did not wait for a person"
  dpkg --purge advdep advold advnew >/dev/null 2>&1 || true
  rm -f /var/lib/vps-host-apply/needs-person /var/lib/vps-host-apply/needs-person.lines; clear_hist
  # Q4: a hold alone is no package change, and nothing shields an access
  # file: /etc/sudoers comes back.
  if command -v sudo >/dev/null && dpkg -s sudo >/dev/null 2>&1; then
    cp -a /etc/sudoers /root/txn-sudoers.bak
    read -r id tool <<<"$($T begin --scaffold "$SHA" --seconds 900 2>/dev/null)"
    echo "sudo hold" | dpkg --set-selections
    { "$tool" verify 2>/dev/null || true; } | grep -q '^PASS packages' && ok || bad "a hold alone counted as a package change"
    echo "txnadm4 ALL=(ALL) NOPASSWD:ALL" >> /etc/sudoers
    "$tool" rollback --reason "test sudoers" >/dev/null 2>&1 || true
    cmp -s /etc/sudoers /root/txn-sudoers.bak && ok || bad "/etc/sudoers was left as the play left it"
    echo "sudo install" | dpkg --set-selections; cp -a /root/txn-sudoers.bak /etc/sudoers; rm -f /root/txn-sudoers.bak
    clear_hist
  fi
  # A widening that remains after a rollback is an urgent alert.
  printf '#!/bin/sh\necho "txnadm5 ALL=(ALL) NOPASSWD: ALL" > /etc/sudoers.d/txn-late; chmod 0440 /etc/sudoers.d/txn-late\n' > /root/txn-after-restore
  chmod 0755 /root/txn-after-restore
  read -r id tool <<<"$($T begin --scaffold "$SHA" --seconds 900 2>/dev/null)"
  : > "$NOTES"
  VPS_HOST_TXN_TEST_VERIFY="$STUB" VPS_HOST_TXN_TEST_AFTER_RESTORE=/root/txn-after-restore "$tool" rollback --reason "test residual" >/dev/null 2>&1 || true
  grep -q "Host rollback left access wider than before" "$NOTES" && grep -q "txn-late" "$NOTES" \
    && ok || bad "a widening left after the rollback was not alerted: $(head -c 400 "$NOTES")"
  rm -f /etc/sudoers.d/txn-late
  # M-D: a comparison that cannot be made counts as wider.
  read -r id tool <<<"$($T begin --scaffold "$SHA" --seconds 900 2>/dev/null)"
  printf '#!/bin/sh\nchmod -x %s/%s/vps-host-txn-authority /usr/local/sbin/vps-host-txn-authority\n' "$B" "$id" > /root/txn-after-restore
  : > "$NOTES"
  VPS_HOST_TXN_TEST_VERIFY="$STUB" VPS_HOST_TXN_TEST_AFTER_RESTORE=/root/txn-after-restore "$tool" rollback --reason "test residual broken" >/dev/null 2>&1 || true
  chmod +x "$B/$id/vps-host-txn-authority" /usr/local/sbin/vps-host-txn-authority
  grep -q "Host rollback left access wider than before" "$NOTES" && grep -q "could not be made" "$NOTES" \
    && ok || bad "a residual check that could not run read as nothing wider: $(head -c 400 "$NOTES")"
  # M-E: the packages check fails on its own error.
  read -r id tool <<<"$($T begin --scaffold "$SHA" --seconds 900 2>/dev/null)"
  mkdir "$B/$id/packages-now.txt"   # the current list cannot be written
  { "$tool" verify 2>/dev/null || true; } | grep -q '^FAIL packages: .*comparison failed' \
    && ok || bad "the packages check passed although its comparison failed"
  rmdir "$B/$id/packages-now.txt"
  mv "$B/$id/packages-before.txt" "$B/$id/packages-before.txt.off"
  { "$tool" verify 2>/dev/null || true; } | grep -q '^FAIL packages: the package record taken at begin is missing' \
    && ok || bad "the packages check passed without its record"
  mv "$B/$id/packages-before.txt.off" "$B/$id/packages-before.txt"
  "$tool" commit
  rm -f /etc/sudoers.d/txn-late /root/txn-after-restore; rm -rf "$W"; clear_hist
  export VPS_HOST_TXN_TEST_VERIFY="$STUB"
fi

# 22. H-D: a restored configuration that the installed program rejects (a
#     play that upgraded sshd or sudo) never reaches the service. The play's
#     files for that group come back, unless the play's state widened access;
#     sshd is never restarted, and keeps serving.
if command -v sshd >/dev/null && systemctl is-active --quiet ssh.service && command -v dpkg-divert >/dev/null; then
  unset VPS_HOST_TXN_TEST_VERIFY
  real_sshd="$(command -v sshd)"
  cp -a /etc/ssh/sshd_config /root/txn-sshd_config.bak
  read -r id tool <<<"$($T begin --scaffold "$SHA" --seconds 900 2>/dev/null)"
  # The play: a "new" sshd that refuses any config without its marker line.
  dpkg-divert --local --rename --add "$real_sshd" >/dev/null
  cat > "$real_sshd" <<WRAP
#!/bin/sh
for a in "\$@"; do case "\$a" in -t|-T) grep -q '^#NEWBIN' /etc/ssh/sshd_config || { echo "unsupported option (new binary)" >&2; exit 255; } ;; esac; done
exec $real_sshd.distrib "\$@"
WRAP
  chmod 0755 "$real_sshd"
  echo '#NEWBIN' >> /etc/ssh/sshd_config; systemctl reload ssh.service
  : > "$NOTES"
  "$tool" rollback --reason "the play changed packages, which needs a person (test)" >/dev/null 2>&1 || true
  systemctl is-active --quiet ssh.service && [[ "$(ss -ltnH 'sport = :22' | wc -l)" -ge 1 ]] \
    && ok || bad "SSH stopped after a rollback whose restored config the new sshd rejects"
  grep -q '^#NEWBIN' /etc/ssh/sshd_config && ok || bad "the play's sshd_config was not put back for the new sshd"
  grep -q "refused the restored configuration of: ssh" "$NOTES" && ok || bad "the alert does not say the restored ssh config was refused"
  rm -f "$real_sshd"; dpkg-divert --local --rename --remove "$real_sshd" >/dev/null
  cp -a /root/txn-sshd_config.bak /etc/ssh/sshd_config; systemctl reload ssh.service || true
  clear_hist
  # M-F: the same new sshd, but the play widened (PermitRootLogin yes), so
  # its files do not come back. sshd keeps the play's settings in memory;
  # the alert says so and that SSH will not start after a reboot, shows no
  # "-> (none)" lines, and every automatic reboot is held until sshd -t
  # passes.
  read -r id tool <<<"$($T begin --scaffold "$SHA" --seconds 900 2>/dev/null)"
  dpkg-divert --local --rename --add "$real_sshd" >/dev/null
  cat > "$real_sshd" <<WRAP
#!/bin/sh
for a in "\$@"; do case "\$a" in -t|-T) grep -q '^#NEWBIN' /etc/ssh/sshd_config || { echo "unsupported option (new binary)" >&2; exit 255; } ;; esac; done
exec $real_sshd.distrib "\$@"
WRAP
  chmod 0755 "$real_sshd"
  printf '#NEWBIN\nPermitRootLogin yes\n' | cat - /root/txn-sshd_config.bak > /etc/ssh/sshd_config; systemctl reload ssh.service
  : > "$NOTES"
  VPS_HOST_TXN_TEST_VERIFY="$STUB" "$tool" rollback --reason "the change widens access, which needs a person (test)" >/dev/null 2>&1 || true
  ! grep -q '^PermitRootLogin yes' /etc/ssh/sshd_config && systemctl is-active --quiet ssh.service && ok || bad "the widened sshd_config came back, or SSH stopped"
  grep -q "Host rollback left access wider than before" "$NOTES" && grep -q "sshd is still running the play's settings, which widen access" "$NOTES" \
    && grep -q "SSH will not start after the next reboot" "$NOTES" && ok || bad "the alert does not name the in-memory settings and the reboot risk: $(head -c 700 "$NOTES")"
  grep -q -- "-> (none)" "$NOTES" && bad "the alert lists '-> (none)' lines" || ok
  grep -q "SSH is not accepting logins" "$NOTES" && bad "the alert says SSH refuses logins while sshd still serves" || ok
  [[ -f "$B/reboot-hold" && -f /etc/apt/apt.conf.d/99vps-host-txn-reboot-hold ]] && grep -q 'Automatic-Reboot "false"' /etc/apt/apt.conf.d/99vps-host-txn-reboot-hold \
    && ok || bad "no reboot hold after a refused SSH configuration"
  "$T" clear-reboot-hold >/dev/null 2>&1 && bad "the reboot hold was released while sshd still refuses the configuration" || ok
  "$T" status | grep -q "Automatic reboots are held" && ok || bad "status does not mention the reboot hold"
  rm -f "$real_sshd"; dpkg-divert --local --rename --remove "$real_sshd" >/dev/null
  cp -a /root/txn-sshd_config.bak /etc/ssh/sshd_config; rm -f /root/txn-sshd_config.bak; systemctl reload ssh.service || true
  for _ in 1 2 3 4 5; do "$T" clear-reboot-hold >/dev/null 2>&1 && break; sleep 1; done   # sshd may still be reloading
  [[ ! -e "$B/reboot-hold" && ! -e /etc/apt/apt.conf.d/99vps-host-txn-reboot-hold ]] \
    && ok || bad "the reboot hold stayed after sshd accepted the configuration"
  clear_hist
  # The same for sudo, and a play state that widened is never put back.
  if command -v visudo >/dev/null; then
    real_visudo="$(command -v visudo)"; cp -a /etc/sudoers /root/txn-sudoers.bak
    for widened in no yes; do
      read -r id tool <<<"$($T begin --scaffold "$SHA" --seconds 900 2>/dev/null)"
      dpkg-divert --local --rename --add "$real_visudo" >/dev/null
      printf '#!/bin/sh\ngrep -q "^#NEWSUDO" /etc/sudoers || { echo "syntax error (new sudo)" >&2; exit 1; }\nexec %s.distrib "$@"\n' "$real_visudo" > "$real_visudo"
      chmod 0755 "$real_visudo"
      echo '#NEWSUDO' >> /etc/sudoers
      [[ $widened == yes ]] && echo "txnadm6 ALL=(ALL) NOPASSWD: ALL" >> /etc/sudoers
      : > "$NOTES"
      reason="the play changed packages, which needs a person (test)"
      [[ $widened == yes ]] && reason="the change widens access, which needs a person (test)"
      VPS_HOST_TXN_TEST_VERIFY="$STUB" "$tool" rollback --reason "$reason" >/dev/null 2>&1 || true
      if [[ $widened == no ]]; then
        grep -q '^#NEWSUDO' /etc/sudoers && grep -q "refused the restored configuration of: sudo" "$NOTES" \
          && ok || bad "the play's sudoers was not kept for the new sudo"
      else
        ! grep -q 'txnadm6' /etc/sudoers && grep -q "their services were not reloaded" "$NOTES" \
          && ok || bad "a widened sudoers was put back, or the alert does not say the restored one was refused"
      fi
      rm -f "$real_visudo"; dpkg-divert --local --rename --remove "$real_visudo" >/dev/null
      cp -a /root/txn-sudoers.bak /etc/sudoers
      clear_hist
    done
    rm -f /root/txn-sudoers.bak
  fi
  export VPS_HOST_TXN_TEST_VERIFY="$STUB"
fi

# 15. Nothing open: rollback and boot-restore do nothing.
$T rollback --reason nothing >/dev/null && ok || bad "rollback with nothing open failed"
$T boot-restore && ok || bad "boot-restore with nothing open failed"

echo "vps-host-txn tests: $pass passed, $fail failed"
[[ $fail -eq 0 ]]
