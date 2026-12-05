#!/usr/bin/env bash
# shellcheck disable=SC2015  # ok() cannot fail, so A && ok || bad is if-then-else here
# Tests for vps-host-apply against a real systemd, with a stand-in for
# ansible-playbook. It builds a fake release tree (/opt/deploy ->
# /opt/deploy-releases/<commit>), root's scaffold mirror, a stub vps-notify
# and a stub pinned Ansible, so run it only on a throwaway machine as root:
#   sudo bash ansible/roles/host-apply/files/test_vps_host_apply.sh
# Skips (exit 0) where there is no systemd, root, git or python3.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../../../.." && pwd)"
if [[ "$(id -u)" -ne 0 ]]; then
  if command -v sudo >/dev/null && sudo -n true 2>/dev/null; then exec sudo bash "$0" "$@"; fi
  echo "test_vps_host_apply: skipped (needs root)"; exit 0
fi
for c in git python3 systemd-run; do
  command -v "$c" >/dev/null || { echo "test_vps_host_apply: skipped (no $c)"; exit 0; }
done
[[ -d /run/systemd/system ]] || { echo "test_vps_host_apply: skipped (no systemd)"; exit 0; }
[[ ! -e /opt/deploy || -L /opt/deploy ]] || { echo "test_vps_host_apply: /opt/deploy is a real directory here; refusing"; exit 1; }

pass=0; fail=0
ok() { pass=$((pass + 1)); }
bad() { fail=$((fail + 1)); echo "FAIL: $*"; }

install -m 0755 "$HERE/vps-site-lock" /usr/local/sbin/vps-site-lock
install -m 0755 "$HERE/vps-host-apply" /usr/local/sbin/vps-host-apply
install -m 0755 "$ROOT/ansible/roles/deploy-user/files/vps-secrets-render" /usr/local/sbin/vps-secrets-render
NOTES=/tmp/test-host-apply-notify.log
: > "$NOTES"
cat > /usr/local/bin/vps-notify <<EOF
#!/bin/bash
printf '%s\n--\n' "\$*" >> $NOTES
EOF
chmod 0755 /usr/local/bin/vps-notify
mkdir -p /etc/vps-scaffold /etc/vps
cat > /etc/vps-scaffold/host-apply.env <<'EOF'
HOST_APPLY_ENABLED=true
HOST_APPLY_INVENTORY_HOST=testhost
HOST_APPLY_WINDOW=the test window
HOST_APPLY_CHECK_FIRST=true
HOST_APPLY_MEMORY_HIGH=256M
HOST_APPLY_MEMORY_MAX=512M
HOST_APPLY_RUNTIME_MAX=10min
EOF

# The stand-in Ansible: logs its arguments, checks the secret variables file,
# and on a real run records the scaffold of the release it was given, as the
# play's post_task does. STUB_FAIL makes the real run fail with a secret in
# its output.
VENV=/usr/local/lib/vps-ansible/abcdef012345
mkdir -p "$VENV/bin"
cat > "$VENV/bin/ansible-playbook" <<'EOF'
#!/bin/bash
echo "ARGS $*" >> /tmp/test-host-apply-play.log
vars=""; play=""; check=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    -e) [[ "$2" == @* ]] && vars="${2#@}"; shift 2 ;;
    --check) check=1; shift ;;
    -i|-l|-c) shift 2 ;;
    *) play="$1"; shift ;;
  esac
done
[[ "$(stat -c %a "$vars")" == 600 ]] || { echo "vars file mode is not 600"; exit 3; }
grep -q 's3cretvalue' "$vars" || { echo "secret variable missing"; exit 3; }
echo "TASK [demo] ****"
if [[ -e /etc/vps/stub-fail && $check -eq 0 ]]; then
  echo "fatal: [testhost]: FAILED! => {\"msg\": \"token s3cretvalue refused\"}"
  exit 2
fi
[[ $check -eq 1 ]] && exit 0
rel="$(dirname "$(dirname "$(dirname "$play")")")"
sed -n 's/^scaffold=//p' "$rel/.release" > /var/lib/vps-site-applied
EOF
chmod 0755 "$VENV/bin/ansible-playbook"
ln -sfn "$VENV" /usr/local/lib/vps-ansible/current

# Root's scaffold mirror with three commits: c1, c2 (an Auto-apply: yes
# entry) and c3 (an Auto-apply: no entry).
work="$(mktemp -d)"
git -C "$work" init -q -b main
git -C "$work" config user.email t@example.invalid
git -C "$work" config user.name t
mkdir -p "$work/scripts" "$work/ansible"
cp "$ROOT/scripts/upgrading-notes.py" "$work/scripts/"
echo "# stub" > "$work/ansible/site-quick.yml"
printf '# U\n\n## 2026-01-01 — One\n\nAuto-apply: yes\n' > "$work/UPGRADING.md"
git -C "$work" add -A; git -C "$work" commit -qm c1; c1="$(git -C "$work" rev-parse HEAD)"
printf '# U\n\n## 2026-01-02 — Two\n\nAuto-apply: yes\n\n## 2026-01-01 — One\n\nAuto-apply: yes\n' > "$work/UPGRADING.md"
git -C "$work" commit -qam c2; c2="$(git -C "$work" rev-parse HEAD)"
printf '# U\n\n## 2026-01-03 — Three\n\nAuto-apply: no — rotate the widget key\n\n## 2026-01-02 — Two\n\nAuto-apply: yes\n\n## 2026-01-01 — One\n\nAuto-apply: yes\n' > "$work/UPGRADING.md"
git -C "$work" commit -qam c3; c3="$(git -C "$work" rev-parse HEAD)"
rm -rf /var/lib/vps-deploy/scaffold.git
mkdir -p /var/lib/vps-deploy
git clone -q --bare "$work" /var/lib/vps-deploy/scaffold.git

# A release whose scaffold is $1. The secret variables are plaintext here
# because the test has no sops: the renderer is pointed at a stand-in.
release_for() {
  local sc="$1" id rel
  id="$(printf '%s' "$sc" | sha1sum | cut -c1-40)"
  rel="/opt/deploy-releases/$id"
  rm -rf "$rel"; mkdir -p "$rel/scaffold" "$rel/ansible"
  git -C "$work" archive "$sc" | tar -x -C "$rel/scaffold"
  printf 'commit=%s\nscaffold=%s\n' "$id" "$sc" > "$rel/.release"
  echo "all: {hosts: {testhost: {}}}" > "$rel/ansible/inventory.yml"
  ln -sfn "$rel" /opt/deploy
}
# vps-secrets-render needs sops; give the host-vars path a stand-in renderer
# that writes the file the real one would.
mv /usr/local/sbin/vps-secrets-render /usr/local/sbin/vps-secrets-render.real
cat > /usr/local/sbin/vps-secrets-render <<'EOF'
#!/usr/bin/python3 -I
import json, os, sys
out = sys.argv[sys.argv.index("--host-vars") + 1]
fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
os.write(fd, json.dumps({"notify_ntfy_token": "s3cretvalue"}).encode())
os.close(fd)
EOF
chmod 0755 /usr/local/sbin/vps-secrets-render
cleanup() {
  mv -f /usr/local/sbin/vps-secrets-render.real /usr/local/sbin/vps-secrets-render 2>/dev/null || true
  rm -rf "$work"
  /usr/local/sbin/vps-site-lock release --force >/dev/null 2>&1 || true
}
trap cleanup EXIT

H=/usr/local/sbin/vps-host-apply
rm -rf /var/lib/vps-host-apply /etc/vps/host-auto-apply.hold /etc/vps/stub-fail
: > /tmp/test-host-apply-play.log

# 1. Applied c1, deployed c2 (an Auto-apply: yes entry): applies.
release_for "$c2"; echo "$c1" > /var/lib/vps-site-applied
[[ "$($H --status)" == *"apply the host layer itself in the test window"* ]] && ok || bad "status before an automatic apply: $($H --status)"
$H >/dev/null 2>&1 && ok || bad "the apply exited non-zero"
[[ "$(cat /var/lib/vps-site-applied)" == "$c2" ]] && ok || bad "the applied scaffold was not recorded"
[[ "$(grep -c '^ARGS' /tmp/test-host-apply-play.log)" -eq 2 ]] && grep -q -- '--check' /tmp/test-host-apply-play.log && ok || bad "expected a check run and a real run"
grep -q -- '-c local' /tmp/test-host-apply-play.log && grep -q -- "-l testhost" /tmp/test-host-apply-play.log && ok || bad "the play was not run locally for the inventory host"
grep -q "Host layer applied" "$NOTES" && ok || bad "no 'applied' notice"
ls /run/vps-host-apply.* >/dev/null 2>&1 && bad "the secret variables directory was left in /run" || ok
[[ "$(/usr/local/sbin/vps-site-lock status)" == free ]] && ok || bad "the lock was not released"

# 2. Nothing to do: quiet.
: > "$NOTES"; : > /tmp/test-host-apply-play.log
out="$($H 2>&1)"; [[ -z "$out" && ! -s "$NOTES" && ! -s /tmp/test-host-apply-play.log ]] && ok || bad "a current host should be quiet: $out"

# 3. Deployed c3 (an Auto-apply: no entry): one alert naming the action, no play.
release_for "$c3"
$H >/dev/null 2>&1 || true
grep -q "Host play needs you" "$NOTES" && grep -q "rotate the widget key" "$NOTES" && ok || bad "no 'needs you' alert naming the action"
[[ ! -s /tmp/test-host-apply-play.log ]] && ok || bad "the play ran despite a flagged entry"
n="$(grep -c 'Host play needs you' "$NOTES")"; $H >/dev/null 2>&1 || true
[[ "$(grep -c 'Host play needs you' "$NOTES")" -eq "$n" ]] && ok || bad "the 'needs you' alert was repeated for the same scaffold"

# 4. A hold stops even a --notes-done run.
touch /etc/vps/host-auto-apply.hold
$H --notes-done >/dev/null 2>&1 || true
[[ ! -s /tmp/test-host-apply-play.log ]] && ok || bad "the play ran despite the hold"
rm -f /etc/vps/host-auto-apply.hold

# 5. A failure: one alert with the secret removed, then no retry until --retry.
touch /etc/vps/stub-fail; : > "$NOTES"
$H --notes-done >/dev/null 2>&1 || true
grep -q "Host play failed" "$NOTES" && ok || bad "no 'failed' alert"
grep -q "s3cretvalue" "$NOTES" && bad "the failure alert carried the secret value" || ok
grep -q "<secret>" "$NOTES" && ok || bad "the failure alert did not show the redacted line"
: > /tmp/test-host-apply-play.log
$H --notes-done >/dev/null 2>&1 || true
[[ ! -s /tmp/test-host-apply-play.log ]] && ok || bad "a failed scaffold was retried without --retry"
rm -f /etc/vps/stub-fail
$H --notes-done --retry >/dev/null 2>&1 || true
[[ "$(cat /var/lib/vps-site-applied)" == "$c3" ]] && ok || bad "--retry did not apply"

# 6. Another play holds the lock: the apply waits for the next window.
release_for "$c2"; echo "$c1" > /var/lib/vps-site-applied; : > /tmp/test-host-apply-play.log
tok="$(/usr/local/sbin/vps-site-lock acquire --owner "a laptop play")"
out="$($H 2>&1)" || true
[[ "$out" == *"a laptop play"* && ! -s /tmp/test-host-apply-play.log ]] && ok || bad "the apply did not yield to a held lock: $out"
/usr/local/sbin/vps-site-lock release --token "${tok#acquired }" >/dev/null

# 7. A deployed scaffold that does not descend from the applied one needs a person.
release_for "$c1"; echo "$c2" > /var/lib/vps-site-applied
[[ "$($H --status)" == *"does not descend"* ]] && ok || bad "a rollback should need a person: $($H --status)"

# 8. A checkout server needs a person.
rm -f /opt/deploy; mkdir -p /opt/deploy
[[ "$($H --status)" == *"checkout"* ]] && ok || bad "a checkout server should need a person"
rmdir /opt/deploy

echo "vps-host-apply tests: $pass passed, $fail failed"
[[ $fail -eq 0 ]]
