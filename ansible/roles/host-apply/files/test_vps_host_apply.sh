#!/usr/bin/env bash
# shellcheck disable=SC2015  # ok() cannot fail, so A && ok || bad is if-then-else here
# Tests for vps-host-apply against a real systemd, with a stand-in for
# ansible-playbook. It builds a fake release tree (/opt/deploy ->
# /opt/deploy-releases/<id>), root's scaffold and repo mirrors, a stub
# vps-notify and a stub pinned Ansible, and installs vps-host-apply.service,
# so run it only on a throwaway machine as root:
#   sudo bash ansible/roles/host-apply/files/test_vps_host_apply.sh
# Skips (exit 0) where there is no systemd, root, git, curl or python3 with
# PyYAML.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../../../.." && pwd)"
if [[ "$(id -u)" -ne 0 ]]; then
  if command -v sudo >/dev/null && sudo -n true 2>/dev/null; then exec sudo bash "$0" "$@"; fi
  echo "test_vps_host_apply: skipped (needs root)"; exit 0
fi
for c in git python3 systemd-run curl; do
  command -v "$c" >/dev/null || { echo "test_vps_host_apply: skipped (no $c)"; exit 0; }
done
python3 -c 'import yaml' 2>/dev/null || { echo "test_vps_host_apply: skipped (no PyYAML)"; exit 0; }
[[ -d /run/systemd/system ]] || { echo "test_vps_host_apply: skipped (no systemd)"; exit 0; }
[[ ! -e /opt/deploy || -L /opt/deploy ]] || { echo "test_vps_host_apply: /opt/deploy is a real directory here; refusing"; exit 1; }

pass=0; fail=0
ok() { pass=$((pass + 1)); }
bad() { fail=$((fail + 1)); echo "FAIL: $*"; }

install -m 0755 "$HERE/vps-site-lock" /usr/local/sbin/vps-site-lock
install -m 0755 "$HERE/vps-host-apply" /usr/local/sbin/vps-host-apply
install -m 0755 "$ROOT/ansible/roles/notify/files/vps-intervention" /usr/local/sbin/vps-intervention
LEDGER=/var/lib/vps-notify/interventions.jsonl
rm -f "$LEDGER"
NOTES=/tmp/test-host-apply-notify.log
PLAYLOG=/tmp/test-host-apply-play.log
: > "$NOTES"
cat > /usr/local/bin/vps-notify <<EOF
#!/bin/bash
printf '%s\n--\n' "\$*" >> $NOTES
EOF
chmod 0755 /usr/local/bin/vps-notify
mkdir -p /etc/vps-scaffold /etc/vps
cat > /etc/vps-scaffold/host-apply.env <<'EOF'
HOST_APPLY_ENABLED=true
HOST_APPLY_INVENTORY_HOST=myserver
HOST_APPLY_WINDOW=the test window
HOST_APPLY_CHECK_FIRST=true
HOST_APPLY_MEMORY_HIGH=256M
HOST_APPLY_MEMORY_MAX=512M
HOST_APPLY_MEMORY_SWAP_MAX=64M
HOST_APPLY_RUNTIME_MAX_SEC=600
HOST_APPLY_ADMIN_USER=admin
EOF
cat > /etc/systemd/system/vps-host-apply.service <<'EOF'
[Service]
Type=oneshot
ExecStart=/usr/local/sbin/vps-host-apply
Environment=VPS_HOST_APPLY_SERVICE=1
RuntimeDirectory=vps-host-apply
RuntimeDirectoryMode=0700
TimeoutStartSec=1800
EOF
systemctl daemon-reload

# The stand-in Ansible: logs its arguments, checks the secret variables file,
# and on a real run records the commits of the release it was given, as the
# play's post_tasks do. /etc/vps/stub-fail makes the real run fail with a
# secret in its message; /etc/vps/stub-break stops the stand-in web server.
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
# Ansible refuses an extra-vars file that is not a mapping (comments only).
grep -qvE '^[[:space:]]*(#|$)' "$vars" || { echo "vars file could not be made into a dictionary"; exit 3; }
[[ -e /etc/vps/stub-novars ]] || grep -q '^notify_ntfy_token: !unsafe "s3cretvalue"$' "$vars" || { echo "secret variable missing"; exit 3; }
echo "TASK [deploy-user : Install the authorized keys] ****"
if [[ -e /etc/vps/stub-gated-change && $check -eq 1 ]]; then
  echo "changed: [myserver] => {\"changed\": true}"
else
  echo "ok: [myserver] => {\"changed\": false}"
fi
echo "TASK [demo task] ****"
echo "ok: [myserver] => {\"msg\": \"the token is s3cretvalue\"}"
if [[ -e /etc/vps/stub-fail && $check -eq 0 ]]; then
  if [[ -s /etc/vps/stub-fail ]]; then echo "TASK [$(cat /etc/vps/stub-fail)] ****"; fi
  echo "fatal: [myserver]: FAILED! => {\"changed\": false, \"msg\": \"token s3cretvalue refused\", \"other\": \"s3cretvalue\"}"
  exit 2
fi
echo "PLAY RECAP ****"
echo "myserver : ok=1 changed=0 failed=0"
[[ $check -eq 1 ]] && exit 0
[[ -e /etc/vps/stub-break ]] && pkill -f 'http.server 80' || true
rel="$(dirname "$(dirname "$(dirname "$play")")")"
sed -n 's/^scaffold=//p' "$rel/.release" > /var/lib/vps-site-applied
sed -n 's/^commit=//p' "$rel/.release" > /var/lib/vps-site-applied-repo
EOF
chmod 0755 "$VENV/bin/ansible-playbook"
ln -sfn "$VENV" /usr/local/lib/vps-ansible/current

# A stand-in renderer that writes what vps-secrets-render --host-vars would.
if [[ -f /usr/local/sbin/vps-secrets-render ]]; then
  cp -p /usr/local/sbin/vps-secrets-render /usr/local/sbin/vps-secrets-render.real
fi
cat > /usr/local/sbin/vps-secrets-render <<'EOF'
#!/usr/bin/python3 -I
import os, sys
out = sys.argv[sys.argv.index("--host-vars") + 1]
fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
if os.path.exists("/etc/vps/stub-novars"):
    os.write(fd, b'# Written by vps-secrets-render --host-vars for one site play.\n')
else:
    os.write(fd, b'notify_ntfy_token: !unsafe "s3cretvalue"\n')
os.close(fd)
EOF
chmod 0755 /usr/local/sbin/vps-secrets-render

H=$'# U\n\n---\n\n'
scaf="$(mktemp -d)"; repo="$(mktemp -d)"
cleanup() {
  if [[ -f /usr/local/sbin/vps-secrets-render.real ]]; then
    mv -f /usr/local/sbin/vps-secrets-render.real /usr/local/sbin/vps-secrets-render
  fi
  rm -rf "$scaf" "$repo"
  pkill -f 'http.server 80' 2>/dev/null || true
  /usr/local/sbin/vps-site-lock release --force >/dev/null 2>&1 || true
}
trap cleanup EXIT

g() { git -C "$1" "${@:2}"; }
for d in "$scaf" "$repo"; do
  g "$d" init -q -b main; g "$d" config user.email t@example.invalid; g "$d" config user.name t
done
commit() { g "$1" add -A; g "$1" commit -qm "$2"; g "$1" rev-parse HEAD; }

# The scaffold: the real notes parser, inventory check and needs-person list.
mkdir -p "$scaf/scripts/server" "$scaf/ansible/roles/x/tasks" "$scaf/ansible/roles/ssh-hardening/tasks" "$scaf/ansible/roles/firewall/tasks" "$scaf/ansible/roles/deploy-user/tasks"
cp "$ROOT/scripts/upgrading-notes.py" "$scaf/scripts/"
mkdir -p "$scaf/scripts/host"; cp "$ROOT/scripts/host/gated-changes.py" "$scaf/scripts/host/"
cp "$ROOT/scripts/server/check-inventory.sh" "$scaf/scripts/server/"
cp "$ROOT/ansible/host-apply-needs-person.tsv" "$ROOT/ansible/host-apply-transaction.tsv" "$scaf/ansible/"
echo "# stub" > "$scaf/ansible/site-quick.yml"
echo "---" > "$scaf/ansible/roles/x/tasks/main.yml"
echo "---" > "$scaf/ansible/roles/ssh-hardening/tasks/main.yml"
echo "---" > "$scaf/ansible/roles/deploy-user/tasks/main.yml"
# The upgrade notes: note_old writes the single UPGRADING.md the scaffold had
# until December 2026; note writes one file per note in upgrading.d/.
note_old() { printf '%s' "$H" > "$scaf/UPGRADING.md"; for e in "$@"; do printf '%s\n\n' "$e" >> "$scaf/UPGRADING.md"; done; }
note() {
  printf '# U\n\nThe notes are in upgrading.d/.\n' > "$scaf/UPGRADING.md"
  rm -rf "$scaf/upgrading.d"; mkdir -p "$scaf/upgrading.d"
  for e in "$@"; do printf '%s\n' "$e" > "$scaf/upgrading.d/${e:3:10}-note.md"; done
}
N1=$'## 2026-01-01 — One\n\nAuto-apply: yes'
N2=$'## 2026-01-02 — Two\n\nAuto-apply: yes'
N3=$'## 2026-01-03 — Three\n\nAuto-apply: no — rotate the widget key'
N4=$'## 2026-01-04 — Four\n\nAuto-apply: yes'
# c1 and c2 are in the old layout; a server that applied c2 has done N3.
note_old "$N1"; c1="$(commit "$scaf" c1)"
echo "# c2" >> "$scaf/ansible/roles/x/tasks/main.yml"; note_old "$N3" "$N1"; c2="$(commit "$scaf" c2)"
echo "# c3" >> "$scaf/ansible/roles/x/tasks/main.yml"; note "$N3" "$N2" "$N1"; c3="$(commit "$scaf" c3)"
echo "# silent" >> "$scaf/ansible/roles/x/tasks/main.yml"; c4="$(commit "$scaf" c4)"
echo "# ssh" >> "$scaf/ansible/roles/ssh-hardening/tasks/main.yml"; note "$N4" "$N3" "$N2" "$N1"; c5="$(commit "$scaf" c5)"
N5=$'## 2026-01-05 — Five\n\nAuto-apply: yes'
echo "# fw" >> "$scaf/ansible/roles/firewall/tasks/main.yml"; note "$N5" "$N4" "$N3" "$N2" "$N1"; c6="$(commit "$scaf" c6)"
# cg: a change to a person-gated role (deploy-user) alone, with its note.
N6=$'## 2026-01-06 — Six\n\nAuto-apply: yes'
echo "# keys" >> "$scaf/ansible/roles/deploy-user/tasks/main.yml"; note "$N6" "$N5" "$N4" "$N3" "$N2" "$N1"; cg="$(commit "$scaf" cg)"
rm -rf /var/lib/vps-deploy/scaffold.git /var/lib/vps-deploy/repo.git; mkdir -p /var/lib/vps-deploy
git clone -q --bare "$scaf" /var/lib/vps-deploy/scaffold.git

# The server repo: the example inventory, then a change to it.
mkdir -p "$repo/ansible" "$repo/secrets/host"
cp "$ROOT/ansible/inventory/inventory.example.yml" "$repo/ansible/inventory.yml"
printf 'notify_ntfy_token=ENC[x]\nlog_export_aws_access_key_id=ENC[x]\nlog_export_aws_secret_access_key=ENC[x]\nsops_mac=ENC[x]\n' > "$repo/secrets/host/vars.env.sops"
echo "# docs" > "$repo/README.md"; r1="$(commit "$repo" r1)"
echo "# docs 2" >> "$repo/README.md"; r2="$(commit "$repo" r2)"
sed -i 's/provision_data_class: personal/provision_data_class: health/' "$repo/ansible/inventory.yml"; r3="$(commit "$repo" r3)"
git clone -q --bare "$repo" /var/lib/vps-deploy/repo.git

# A release of scaffold $1 and repo commit $2.
release_for() {
  local sc="$1" rc="$2" id rel
  id="$(printf '%s %s' "$sc" "$rc" | sha1sum | cut -c1-40)"
  rel="/opt/deploy-releases/$id"
  rm -rf "$rel"; mkdir -p "$rel/scaffold"
  git -C "$repo" archive "$rc" | tar -x -C "$rel"
  git -C "$scaf" archive "$sc" | tar -x -C "$rel/scaffold"
  printf 'commit=%s\nscaffold=%s\n' "$rc" "$sc" > "$rel/.release"
  ln -sfn "$rel" /opt/deploy
}
applied() { echo "$1" > /var/lib/vps-site-applied; echo "$2" > /var/lib/vps-site-applied-repo; }
HA=/usr/local/sbin/vps-host-apply
run() { "$HA" "$@" >/dev/null 2>&1 || true; }
plays() { grep -c '^ARGS' "$PLAYLOG" 2>/dev/null || true; }
reset() { : > "$NOTES"; : > "$PLAYLOG"; rm -rf /var/lib/vps-host-apply /etc/vps/stub-fail /etc/vps/stub-break /etc/vps/stub-gated-change /etc/vps/stub-novars /etc/vps/host-auto-apply.hold; }
# grep reads the whole journal (no -q): an early exit would end journalctl with
# SIGPIPE, which pipefail reports as a failure once the journal is long.
journal_has() { journalctl -u vps-host-apply.service --no-pager -o cat | grep -- "$1" >/dev/null; }

# 1. A classified-yes change: check run, real run, records both commits. The
#    applied scaffold is in the old layout and has done N3, so N3 is not
#    asked again.
reset; release_for "$c3" "$r2"; applied "$c2" "$r1"
[[ "$($HA --status)" == *"apply the host layer itself in the test window"* ]] && ok || bad "status before an automatic apply: $($HA --status)"
[[ "$($HA --plan)" == auto ]] && ok || bad "plan before an automatic apply: $($HA --plan)"
run
[[ "$(cat /var/lib/vps-site-applied)" == "$c3" && "$(cat /var/lib/vps-site-applied-repo)" == "$r2" ]] && ok || bad "the applied commits were not recorded"
[[ "$(plays)" -eq 2 ]] && grep -q -- '--check' "$PLAYLOG" && ok || bad "expected a check run and a real run"
grep -q -- '-c local' "$PLAYLOG" && grep -q -- '-l myserver' "$PLAYLOG" && ok || bad "the play was not run locally for the inventory host"
grep -q "Host layer applied" "$NOTES" && ok || bad "no 'applied' notice"
[[ ! -e /run/vps-host-apply ]] && ok || bad "the runtime directory outlived the service"
[[ "$(/usr/local/sbin/vps-site-lock status)" == free ]] && ok || bad "the lock was not released"
journal_has s3cretvalue && bad "a secret reached the journal" || ok
journal_has 'PLAY RECAP' && ok || bad "the recap is not in the journal"
ls /var/lib/vps-host-apply/logs/*-run.log >/dev/null 2>&1 && [[ "$(stat -c %a /var/lib/vps-host-apply/logs)" == 700 ]] && ok || bad "no root-only play log"

# 1b. A server with no secret variables: the renderer writes only a comment,
#     and the play still gets a mapping (a fresh drill server, 2026-12-07).
reset; touch /etc/vps/stub-novars; release_for "$c3" "$r2"; applied "$c2" "$r1"
run
[[ "$(cat /var/lib/vps-site-applied)" == "$c3" ]] && ok || bad "a server with no secret variables did not apply: $(tail -3 "$NOTES")"
rm -f /etc/vps/stub-novars; applied "$c3" "$r2"

# 2. Nothing to do: quiet.
reset; run
[[ ! -s "$NOTES" && ! -s "$PLAYLOG" ]] && ok || bad "a current host should be quiet"
[[ "$($HA --plan)" == current ]] && ok || bad "plan on a current host: $($HA --plan)"

# 3. An Auto-apply: no note: one alert naming the action, no play, no repeat.
#    The applied scaffold is in the old layout and lacks N3.
reset; release_for "$c3" "$r2"; applied "$c1" "$r2"
run; run
grep -q "Host play needs you" "$NOTES" && grep -q "rotate the widget key" "$NOTES" && ok || bad "no 'needs you' alert naming the action"
[[ "$(grep -c 'Host play needs you' "$NOTES")" -eq 1 ]] && ok || bad "the 'needs you' alert was repeated for the same scaffold"
[[ ! -s "$PLAYLOG" ]] && ok || bad "the play ran despite a flagged entry"

# 4. A host-layer change with no new note needs a person.
reset; release_for "$c4" "$r2"; applied "$c3" "$r2"
[[ "$($HA --status)" == *"no new upgrade note"* ]] && ok || bad "a silent host change should need a person: $($HA --status)"
[[ "$($HA --plan)" == person ]] && ok || bad "plan for a silent host change: $($HA --plan)"

# 5. A listed path (SSH) needs a person whatever the notes say.
reset; release_for "$c5" "$r2"; applied "$c4" "$r2"
[[ "$($HA --status)" == *"SSH daemon settings"* ]] && ok || bad "an SSH change should need a person: $($HA --status)"
[[ "$($HA --status)" != *"rotate the widget key"* ]] && ok || bad "a note the applied scaffold has was asked again"

# 5b. A listed path whose check run shows no change on this server applies
#     unattended; one whose check run shows a change asks a person once.
reset; release_for "$cg" "$r2"; applied "$c6" "$r2"
[[ "$($HA --plan)" == auto ]] && ok || bad "plan for a gated change before its check run: $($HA --plan)"
[[ "$($HA --status)" == *"once a check run shows"* ]] && ok || bad "status for a gated change: $($HA --status)"
run
[[ "$(cat /var/lib/vps-site-applied)" == "$cg" ]] && ok || bad "a gated change that changes nothing here was not applied"
grep -q -- '--check -v' "$PLAYLOG" && ok || bad "the gate's check run was not verbose"
grep -q "Host play needs you" "$NOTES" && bad "a gated no-op asked for a person" || ok
reset; release_for "$cg" "$r2"; applied "$c6" "$r2"; touch /etc/vps/stub-gated-change
run; run
[[ "$(cat /var/lib/vps-site-applied)" == "$c6" ]] && ok || bad "a gated change that changes this server was applied"
[[ "$(grep -c '^ARGS' "$PLAYLOG")" -eq 1 ]] && ok || bad "expected one check run and no real run, got $(grep -c '^ARGS' "$PLAYLOG")"
[[ "$(grep -c 'Host play needs you' "$NOTES")" -eq 1 ]] && grep -q "deploy-user : Install the authorized keys" "$NOTES" && ok || bad "no single 'needs you' alert naming the task: $(cat "$NOTES")"
[[ "$($HA --plan)" == person ]] && ok || bad "plan after the check run asked for a person: $($HA --plan)"
run --notes-done
[[ "$(cat /var/lib/vps-site-applied)" == "$cg" ]] && ok || bad "--notes-done did not apply the gated change"
[[ ! -e /var/lib/vps-host-apply/gate-decision ]] && ok || bad "the gate's decision outlived the apply"

# 6. A changed inventory needs a person; --notes-done applies it.
reset; release_for "$c3" "$r3"; applied "$c2" "$r2"
[[ "$($HA --status)" == *"inventory or the host secrets changed"* ]] && ok || bad "an inventory change should need a person: $($HA --status)"
run --notes-done
[[ "$(cat /var/lib/vps-site-applied-repo)" == "$r3" ]] && ok || bad "--notes-done did not apply"

# 7. A hold stops even a --notes-done run.
reset; release_for "$c3" "$r2"; applied "$c2" "$r2"; touch /etc/vps/host-auto-apply.hold
[[ "$($HA --plan)" == held ]] && ok || bad "plan while held: $($HA --plan)"
run --notes-done
[[ ! -s "$PLAYLOG" ]] && ok || bad "the play ran despite the hold"

# 8. A failure: one alert with the task and message, never the secret; two
#    more nights, then quiet until --retry.
reset; release_for "$c3" "$r2"; applied "$c2" "$r2"; touch /etc/vps/stub-fail
run
grep -q "Host play failed" "$NOTES" && grep -q "demo task: token <secret> refused" "$NOTES" && ok || bad "the failure alert lacks the task and its message"
grep -q "s3cretvalue" "$NOTES" && bad "the failure alert carried the secret value" || ok
journal_has s3cretvalue && bad "a failure put a secret in the journal" || ok
run; run
# The same failure on the second and third nights: no repeat of "Host play
# failed", and one "still failing" escalation when the nightly retries run out.
[[ "$(grep -c 'Host play failed' "$NOTES")" -eq 1 ]] && ok || bad "the same failure was alerted again: $(grep -c 'Host play failed' "$NOTES")"
[[ "$(grep -c 'Host play still failing' "$NOTES")" -eq 1 ]] && ok || bad "no single escalation after three nights"
grep -q "s3cretvalue" "$NOTES" && bad "the escalation carried the secret value" || ok
: > "$PLAYLOG"; run
[[ ! -s "$PLAYLOG" ]] && ok || bad "the apply tried again within the week after three failed nights"
[[ "$($HA --status)" == *"tries again weekly"* ]] && ok || bad "status after the nightly retries: $($HA --status)"
[[ "$($HA --plan)" == failed ]] && ok || bad "plan within the week: $($HA --plan)"
# A week after the last failure it tries again by itself, and never gives up.
touch -d '8 days ago' /var/lib/vps-host-apply/last-failed
[[ "$($HA --plan)" == auto ]] && ok || bad "plan a week after the last failure: $($HA --plan)"
: > "$NOTES"; run
[[ "$(plays)" -ge 1 ]] && ok || bad "the weekly retry did not run the play"
[[ ! -s "$NOTES" ]] && ok || bad "a weekly retry that failed in the same way alerted again: $(cat "$NOTES")"
[[ "$(cut -d' ' -f2 /var/lib/vps-host-apply/last-failed)" -eq 4 ]] && ok || bad "the weekly failure was not counted"
# A new kind of failure (a different task) is alerted, even after the escalation.
touch -d '8 days ago' /var/lib/vps-host-apply/last-failed
echo "other task" > /etc/vps/stub-fail
run
grep -q "Host play failed" "$NOTES" && grep -q "other task" "$NOTES" && ok || bad "a new kind of failure was not alerted: $(cat "$NOTES")"
: > "$NOTES"; touch -d '8 days ago' /var/lib/vps-host-apply/last-failed; run
[[ ! -s "$NOTES" ]] && ok || bad "the new kind was alerted twice"
# Two different tasks in one role are two kinds: a task header is
# "role : task", so the kind must not be cut at the role.
echo "myrole : first task" > /etc/vps/stub-fail
: > "$NOTES"; touch -d '8 days ago' /var/lib/vps-host-apply/last-failed; run
grep -q "myrole : first task" "$NOTES" && ok || bad "the first task in a role was not alerted: $(cat "$NOTES")"
echo "myrole : second task" > /etc/vps/stub-fail
: > "$NOTES"; touch -d '8 days ago' /var/lib/vps-host-apply/last-failed; run
grep -q "Host play failed" "$NOTES" && grep -q "myrole : second task" "$NOTES" && ok || bad "a second failing task in the same role was not alerted: $(cat "$NOTES")"
rm -f /etc/vps/stub-fail
run --retry
[[ "$(cat /var/lib/vps-site-applied)" == "$c3" ]] && ok || bad "--retry did not apply"
[[ ! -e /var/lib/vps-host-apply/failure-classes ]] && ok || bad "a success left the failure kinds behind"

# 9. Another play holds the lock: the apply waits for the next window.
reset; release_for "$c3" "$r2"; applied "$c2" "$r2"
tok="$(/usr/local/sbin/vps-site-lock acquire --owner "a laptop play")"
run
[[ ! -s "$PLAYLOG" ]] && ok || bad "the apply did not yield to a held lock"
/usr/local/sbin/vps-site-lock release --token "${tok#acquired }" >/dev/null

# 10. Something that answered before the play and not after: an urgent alert.
reset; release_for "$c3" "$r2"; applied "$c2" "$r2"; touch /etc/vps/stub-break
(cd /tmp && exec python3 -m http.server 80 --bind 127.0.0.1 >/dev/null 2>&1) &
for _ in $(seq 1 50); do curl -s -o /dev/null http://127.0.0.1/ && break; sleep 0.1; done
run
grep -q "may have cut off access" "$NOTES" && grep -q "caddy" "$NOTES" && ok || bad "no alert when a check failed after the play"

# 11. A rollback and a checkout server need a person.
reset; release_for "$c1" "$r2"; applied "$c2" "$r2"
[[ "$($HA --status)" == *"does not descend"* ]] && ok || bad "a rollback should need a person: $($HA --status)"
rm -f /opt/deploy; mkdir -p /opt/deploy
[[ "$($HA --status)" == *"checkout"* ]] && ok || bad "a checkout server should need a person"
[[ "$($HA --plan)" == person ]] && ok || bad "plan on a checkout server: $($HA --plan)"
# 12. A hold is checked before anything that needs a person: a held checkout
#     server, and a held server whose notes ask for a person, say "held" and
#     send no "needs you" alert, night after night.
touch /etc/vps/host-auto-apply.hold
[[ "$($HA --plan)" == held ]] && ok || bad "plan on a held checkout server: $($HA --plan)"
run; run
grep -q "Host play needs you" "$NOTES" && bad "a held checkout server asked for a person" || ok
rmdir /opt/deploy
reset; release_for "$c3" "$r2"; applied "$c1" "$r2"; touch /etc/vps/host-auto-apply.hold
[[ "$($HA --plan)" == held ]] && ok || bad "plan while held with a 'no' note: $($HA --plan)"
[[ "$($HA --status)" == *"on hold"* ]] && ok || bad "status while held with a 'no' note: $($HA --status)"
run; run; run
grep -q "Host play needs you" "$NOTES" && bad "a hold did not stop the 'needs you' alert" || ok
[[ ! -s "$PLAYLOG" ]] && ok || bad "the play ran while held"
# Once the hold is lifted, the person is asked once.
rm -f /etc/vps/host-auto-apply.hold; run
[[ "$(grep -c 'Host play needs you' "$NOTES")" -eq 1 ]] && ok || bad "after the hold, the 'needs you' alert was not sent once"

# 11b. The interventions ledger: --notes-done and --retry run by a person are
#     recorded; the timer's runs are not; a hold is recorded once.
grep -q '"kind": "host-apply-notes-done"' "$LEDGER" && ok || bad "--notes-done was not recorded in the ledger"
grep -q '"kind": "host-apply-retry"' "$LEDGER" && ok || bad "--retry was not recorded in the ledger"
n="$(wc -l < "$LEDGER")"
reset; release_for "$c2" "$r2"; applied "$c1" "$r2"
systemctl start vps-host-apply.service || true
[[ "$(wc -l < "$LEDGER")" -eq "$n" ]] && ok || bad "the timer's own run was recorded as a person's"
holds="$(grep -c '"kind": "host-apply-hold"' "$LEDGER" || true)"
reset; release_for "$c2" "$r2"; applied "$c1" "$r2"; touch /etc/vps/host-auto-apply.hold
run; run; run
[[ "$(grep -c '"kind": "host-apply-hold"' "$LEDGER")" -eq $((holds + 1)) ]] && ok || bad "a hold was not recorded exactly once"
[[ "$(stat -c %a "$LEDGER")" == 640 ]] && ok || bad "the ledger is not 0640"
rm -f /etc/vps/host-auto-apply.hold

# 12-20. The host transaction, with a stand-in vps-host-txn that records its
#        calls and prints the checks from /etc/vps/stub-txn-pre and -post;
#        the judge is the real one (test_vps_host_txn.sh tests the rest).
TXNLOG=/tmp/test-host-apply-txn.log
install -d /usr/local/lib/txn-test-real
install -m 0755 "$HERE/vps-host-txn" /usr/local/lib/txn-test-real/vps-host-txn
cat > /usr/local/sbin/vps-host-txn <<'STUB'
#!/bin/bash
echo "$*" >> /tmp/test-host-apply-txn.log
full() {
  for c in sshd-config ssh-unit ssh-boot ssh-login admin-sudo pam-accept pam-refuse firewall-ssh firewall-boot no-widening origin packages txn-boot docker; do echo "PASS $c: stub"; done
  echo "SKIP external: unverified, stub"; echo "END 15"
}
case "$1" in
  begin)
    [[ -e /etc/vps/stub-txn-begin-lies ]] && exit 0
    id="20260101T000000Z-0badc0de"; mkdir -p "/var/lib/vps-host-txn/$id"
    cp "$0" "/var/lib/vps-host-txn/$id/vps-host-txn"; echo "$id" > /tmp/stub-txn-open
    cp /var/lib/vps-site-applied /tmp/stub-txn-applied
    echo "$id /var/lib/vps-host-txn/$id/vps-host-txn" ;;
  status) [[ -s /tmp/stub-txn-open ]] && echo "Transaction $(cat /tmp/stub-txn-open) is open for scaffold x" ;;
  verify)
    if [[ "${2:-}" == --preflight ]]; then f=/etc/vps/stub-txn-pre; else f=/etc/vps/stub-txn-post; fi
    if [[ -e "$f" ]]; then cat "$f"; else full; fi ;;
  judge) exec /usr/local/lib/txn-test-real/vps-host-txn "$@" ;;
  commit|hold-for-reboot) rm -f /tmp/stub-txn-open ;;
  rollback)
    rm -f /tmp/stub-txn-open
    cp /tmp/stub-txn-applied /var/lib/vps-site-applied   # the records come back, as in the real restore
    if [[ "$*" == *"widens access"* || "$*" == *"changed packages"* ]]; then
      dep="$(sed -n 's/^scaffold=//p' /opt/deploy/.release)"; mkdir -p /var/lib/vps-host-apply
      why="$*"; why="${why#*--reason }"; why="${why% --after*}"
      echo "$dep $why" > /var/lib/vps-host-apply/needs-person
    fi ;;
esac
exit 0
STUB
chmod 0755 /usr/local/sbin/vps-host-txn
echo "HOST_APPLY_TRANSACTION=true" >> /etc/vps-scaffold/host-apply.env
fullset() {
  for c in sshd-config ssh-unit ssh-boot ssh-login admin-sudo pam-accept pam-refuse firewall-ssh firewall-boot no-widening origin packages txn-boot docker; do echo "PASS $c: stub"; done
  echo "SKIP external: unverified, stub"; echo "END 15"
}
treset() {
  reset; : > "$TXNLOG"; rm -f /etc/vps/stub-txn-pre /etc/vps/stub-txn-post /etc/vps/stub-txn-begin-lies /tmp/stub-txn-open
  rm -rf /var/lib/vps-host-txn; mkdir -p /opt/deploy-releases; rm -rf /opt/deploy
  sed -i '/^HOST_APPLY_EXTERNAL_CHECK=/d' /etc/vps-scaffold/host-apply.env
}

# 12. An SSH change applies inside a transaction: begin, the copy's verify
#     and judge, commit. With no witness the notice says so, never more.
treset; release_for "$c5" "$r2"; applied "$c4" "$r2"
[[ "$($HA --plan)" == auto ]] && ok || bad "with the transaction, an SSH change should apply: $($HA --status)"
run
[[ "$(cat /var/lib/vps-site-applied)" == "$c5" ]] && ok || bad "the transaction run did not apply"
grep -q '^begin --scaffold' "$TXNLOG" && grep -q '^commit' "$TXNLOG" && ok || bad "no begin and commit: $(tr '\n' ' ' < "$TXNLOG")"
grep -q '^begin .*--strict' "$TXNLOG" && ok || bad "a change to a role that can widen access did not begin --strict"
grep -q '^rollback' "$TXNLOG" && bad "a passing transaction was rolled back" || ok
grep -q "External reachability is unverified" "$NOTES" && ok || bad "the notice does not say the witness was unverified"
grep -q "witness reached SSH" "$NOTES" && bad "the notice claims a witness reached SSH" || ok

# 13. A check that fails after the play: rollback with the failed output, and
#     no "applied" notice.
treset; release_for "$c5" "$r2"; applied "$c4" "$r2"
fullset | sed 's/^PASS ssh-login: stub/FAIL ssh-login: refused/' > /etc/vps/stub-txn-post
run
grep -q '^rollback --reason .*ssh-login.*--after' "$TXNLOG" && ok || bad "a failing check did not roll back with its output"
grep -q '^commit' "$TXNLOG" && bad "a failing transaction was committed" || ok
grep -q "Host layer applied" "$NOTES" && bad "a rolled-back apply sent the applied notice" || ok

# 14. Checks that fail before the play: no play, one alert for a person.
treset; release_for "$c5" "$r2"; applied "$c4" "$r2"
fullset | sed 's/^PASS ssh-login: stub/FAIL ssh-login: refused/' > /etc/vps/stub-txn-pre
run
[[ ! -s "$PLAYLOG" ]] && ok || bad "the play ran although the transaction could not be verified"
grep -q "Host play needs you" "$NOTES" && grep -q "ssh-login" "$NOTES" && ok || bad "no alert naming the failing preflight check"
grep -q '^begin' "$TXNLOG" && bad "a transaction was opened after a failed preflight" || ok

# 15. Empty or partial output after the play is never committed.
for kind in empty partial; do
  treset; release_for "$c5" "$r2"; applied "$c4" "$r2"
  if [[ $kind == empty ]]; then : > /etc/vps/stub-txn-post; else fullset | head -3 > /etc/vps/stub-txn-post; fi
  run
  grep -q '^commit' "$TXNLOG" && bad "$kind verify output was committed" || ok
  grep -q '^rollback' "$TXNLOG" && ok || bad "$kind verify output was not rolled back"
  grep -q "witness reached SSH" "$NOTES" && bad "$kind output produced a witness claim" || ok
done

# 16. A begin that opens nothing stops the apply before the real play.
treset; release_for "$c5" "$r2"; applied "$c4" "$r2"; touch /etc/vps/stub-txn-begin-lies
run
[[ "$(plays)" -eq 1 ]] && ok || bad "the real play ran without an open transaction ($(plays) plays)"
grep -q "Host play failed" "$NOTES" && ok || bad "no alert when begin opened nothing"

# 17. A change that widens access is rolled back and waits for a person;
#     --notes-done is the approval and begins with --allow-widening, and
#     still --strict, so a file outside the approval fails origin.
treset; release_for "$c5" "$r2"; applied "$c4" "$r2"
fullset | sed 's/^PASS no-widening: stub/FAIL no-widening: widens access, which needs a person: sudoers x/' > /etc/vps/stub-txn-post
run
grep -q '^rollback --reason the change widens access' "$TXNLOG" && ok || bad "a widening was not rolled back as one: $(grep rollback "$TXNLOG")"
[[ "$($HA --plan)" == person ]] && [[ "$($HA --status)" == *"widens access"* ]] && ok || bad "after a widening the plan is not person: $($HA --status)"
rm -f /etc/vps/stub-txn-post; : > "$TXNLOG"
run --notes-done
grep -q '^begin .*--allow-widening /var/lib/vps-host-apply/needs-person.lines' "$TXNLOG" && ok || bad "--notes-done did not approve exactly the recorded widening"
grep -q '^begin .*--strict' "$TXNLOG" && ok || bad "an approved run did not keep the origin check (--strict)"
[[ ! -e /var/lib/vps-host-apply/needs-person ]] && ok || bad "the approved widening's record was kept"

# 17b. A release whose play changes packages always ends needing a person:
#      the configuration is rolled back, the packages are left, and the plan
#      stays "person" until --notes-done.
treset; release_for "$c5" "$r2"; applied "$c4" "$r2"
fullset | sed 's/^PASS packages: stub/FAIL packages: the play changed packages, which needs a person: zstd 1.5.5 (installed) -> 1.5.6 (installed)/' > /etc/vps/stub-txn-post
run
grep -q '^rollback --reason the play changed packages, which needs a person (zstd' "$TXNLOG" && ok || bad "a package change was not rolled back as one: $(grep rollback "$TXNLOG")"
grep -q '^commit' "$TXNLOG" && bad "a package change was committed" || ok
[[ "$($HA --plan)" == person ]] && [[ "$($HA --status)" == *"changed packages"* ]] && ok || bad "after a package change the plan is not person: $($HA --status)"
[[ "$(cat /var/lib/vps-site-applied)" == "$c4" ]] && ok || bad "a package change was recorded as applied"

# 18. A firewall change needs an external witness; with one configured it
#     applies, and an unverified witness rolls it back.
treset; release_for "$c6" "$r2"; applied "$c5" "$r2"
[[ "$($HA --plan)" == person ]] && [[ "$($HA --status)" == *"external witness"* ]] && ok || bad "a firewall change without a witness: $($HA --status)"
printf '#!/bin/sh\nexit 0\n' > /usr/local/sbin/txn-test-witness; chmod 0755 /usr/local/sbin/txn-test-witness
echo "HOST_APPLY_EXTERNAL_CHECK=/usr/local/sbin/txn-test-witness" >> /etc/vps-scaffold/host-apply.env
[[ "$($HA --plan)" == auto ]] && ok || bad "a firewall change with a witness: $($HA --status)"
fullset | sed 's/^SKIP external: unverified, stub/PASS external: reached/' > /etc/vps/stub-txn-pre
run
grep -q '^begin .*--require-witness' "$TXNLOG" && ok || bad "the firewall change did not require the witness"
grep -q '^rollback' "$TXNLOG" && ok || bad "an unverified witness did not roll the firewall change back"
treset; release_for "$c6" "$r2"; applied "$c5" "$r2"
echo "HOST_APPLY_EXTERNAL_CHECK=/usr/local/sbin/txn-test-witness" >> /etc/vps-scaffold/host-apply.env
fullset | sed 's/^SKIP external: unverified, stub/PASS external: reached/' > /etc/vps/stub-txn-post
cp /etc/vps/stub-txn-post /etc/vps/stub-txn-pre
run
grep -q '^commit' "$TXNLOG" && ok || bad "a firewall change with a passing witness was not committed"
grep -q "The external witness reached SSH from outside" "$NOTES" && ok || bad "the notice does not name the passing witness"
rm -f /usr/local/sbin/txn-test-witness

rm -f /usr/local/sbin/vps-host-txn /tmp/stub-txn-open; rm -rf /usr/local/lib/txn-test-real /var/lib/vps-host-txn
treset

echo "vps-host-apply tests: $pass passed, $fail failed"
[[ $fail -eq 0 ]]
