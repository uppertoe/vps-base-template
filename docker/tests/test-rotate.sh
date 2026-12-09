#!/usr/bin/env bash
# Tests for credential rotation (scripts/server/rotate.py, scripts/host/rotate-box.sh,
# docker/pg-password-sync.sh; docs/credential-rotation.md), against a fake box reached over a fake ssh.
#
#   bash docker/tests/test-rotate.sh                 fake sops
#   ROTATE_TEST_REAL_SOPS=1 bash docker/tests/test-rotate.sh   real sops and age
#
# The box is a directory: the origin it deploys from, the live commit, each
# container's environment, the restic repositories' keys, ntfy's users and
# tokens and the database's stored verifier. Its programs (docker, restic,
# systemctl, curl, ntfy, psql ...) are the stand-ins in rotate-fakes/fake.py,
# and the box helper and the Postgres hook under test are the real scripts.
# Every program, laptop or box, records its argument list; the last scenario
# searches those lists, the command's output and the alerts for every value
# that was ever generated or replaced.
#
# Scenarios: each method end to end; a run interrupted at each stage (the
# push, a dropped connection after a change on the box, the commit, the
# deploy) and finished by running again; a deploy that is rolled back, and
# the rotation abandoned afterwards; the never-zero-credentials rule checked
# after every run; and no value in any argument list or log.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCAFFOLD="$(cd "$HERE/../.." && pwd)"
FAKE="$HERE/rotate-fakes/fake.py"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
pass=0
ok() { pass=$((pass + 1)); echo "ok: $*"; }
fail() { echo "FAIL: $*" >&2; exit 1; }

LOG="$T/argv.log"; export FAKE_LOG="$LOG"; : >"$LOG"
REAL_GIT="$(command -v git)"
export REAL_GIT
BIN="$T/bin" BOXBIN="$T/boxbin"
mkdir -p "$BIN" "$BOXBIN"
for n in ssh sops git; do ln -s "$FAKE" "$BIN/$n"; done
for n in docker restic systemctl vps-release vps-notify curl ntfy psql hostname sha256sum stat; do ln -s "$FAKE" "$BOXBIN/$n"; done
chmod +x "$FAKE"
if [[ "${ROTATE_TEST_REAL_SOPS:-0}" == 1 ]]; then
  REAL_SOPS="$(command -v sops)" || fail "ROTATE_TEST_REAL_SOPS=1 needs sops"
  command -v age-keygen >/dev/null || fail "ROTATE_TEST_REAL_SOPS=1 needs age-keygen"
  export REAL_SOPS
  age-keygen -o "$T/age.key" 2>/dev/null
  export SOPS_AGE_KEY_FILE="$T/age.key"
  RECIPIENT="$(grep -o 'age1[0-9a-z]*' "$T/age.key" | head -n1)"
  echo "(real sops: $("$REAL_SOPS" --version 2>/dev/null | head -n1))"
else
  RECIPIENT="age1fakefakefakefakefakefakefakefakefakefakefakefakefakefakefake"
fi
export PATH="$BIN:$PATH" FAKE_BIN="$BIN" FAKE_BOXBIN="$BOXBIN" FAKE_SCAFFOLD="$SCAFFOLD"
export ROTATE_POLL_SECONDS=0 ROTATE_DEPLOY_TIMEOUT=30 ROTATE_TODAY=2026-12-07
export GIT_CONFIG_GLOBAL="$T/gitconfig" GIT_CONFIG_NOSYSTEM=1
git config --global init.defaultBranch main
git config --global user.name tester; git config --global user.email t@example.org
ssh-keygen -q -t ed25519 -N '' -f "$T/signing" -C signer
git config --global gpg.format ssh
git config --global user.signingkey "$T/signing.pub"

# encrypt FILE: plaintext dotenv on stdin to a settings file, in either mode.
encrypt() {
  local f="$1"; mkdir -p "$(dirname "$REPO/$f")"
  (cd "$REPO" && sops --encrypt --input-type dotenv --output-type dotenv --filename-override "$f" /dev/stdin) >"$REPO/$f"
}
# value FILE KEY [REV]: one decrypted value, from the work tree or a commit.
value() {
  local src
  if [[ -n "${3:-}" ]]; then
    src="$T/show.env.sops"; git -C "$REPO" show "$3:$1" >"$src"
  else
    src="$REPO/$1"
  fi
  sops --decrypt --input-type dotenv --output-type dotenv "$src" | sed -n "s/^$2=//p"
}
h() { printf '%s' "$1" | python3 -c 'import hashlib,sys; print(hashlib.sha256(sys.stdin.buffer.read()).hexdigest())'; }
rotate() { : >"$T/out"; SERVER_ROOT="$REPO" python3 -I "$SCAFFOLD/scripts/server/rotate.py" "$@" >"$T/out" 2>&1; }
rotate_ok() { rotate "$@" || fail "rotate $* failed: $(cat "$T/out")"; }
rotate_stops() { if rotate "$@"; then fail "rotate $* should have stopped: $(cat "$T/out")"; fi; }
deploy_box() { python3 "$FAKE" deploy; }
SEEN="$T/seen-values"; : >"$SEEN"
remember() { printf '%s\n' "$@" >>"$SEEN"; }

# --------------------------------------------------------------------------
# The server repo, its origin and the box.
# --------------------------------------------------------------------------
REPO="$T/repo" B="$T/box"
export FAKE_BOX="$B"
mkdir -p "$B" "$B/release" "$B/stamps" "$B/ntfy/users" "$B/ntfy/tokens" "$B/pg"
ln -s "$SCAFFOLD" "$B/release/scaffold"
ln -s "$B/release" "$B/deploy"
echo 1000 >"$B/clock"
git init -q --bare "$B/origin.git"
git init -q "$REPO"
git -C "$REPO" config commit.gpgsign true
mkdir -p "$REPO/ansible" "$REPO/apps/planka"
cat >"$REPO/.sops.yaml" <<EOF
creation_rules:
  - path_regex: ^secrets/.*\.sops$
    age: $RECIPIENT
EOF
cat >"$REPO/ansible/inventory.yml" <<'EOF'
all:
  children:
    servers:
      hosts:
        testbox:
          ansible_host: 192.0.2.10
          ansible_user: deploy
          deploy_release_tree: true
EOF
printf '#!/usr/bin/env bash\nset -euo pipefail\n' >"$REPO/apps/planka/deploy.sh"
cat >"$REPO/rotation.yaml" <<'EOF'
# Test catalogue.
credentials:
  - name: proxy-secret
    class: A
    method: shared-secret
    cadence: quarterly
    last_rotated: never   # never rotated yet
    values:
      - secrets/.env.sops PROXY_SECRET
      - secrets/apps/web/.env.sops PROXY_SECRET
    verify:
      - container caddy PROXY_SECRET
      - container web PROXY_SECRET
  - name: restic-files
    class: A
    method: restic-password
    cadence: suspicion
    last_rotated: never
    params: {service: env-files}
    values:
      - secrets/backup/services/env-files.env.sops RESTIC_PASSWORD
  - name: ntfy-deploy-password
    class: A
    method: ntfy-password
    cadence: quarterly
    last_rotated: 2026-11-01
    params: {user: deploy-trigger}
    values:
      - secrets/apps/ntfy/.env.sops NTFY_DEPLOY_PASSWORD
  - name: web-ntfy-token
    class: A
    method: ntfy-token
    cadence: 90d
    last_rotated: 2026-11-01
    params: {user: web}
    values:
      - secrets/apps/web/.env.sops NTFY_TOKEN
    verify:
      - container web NTFY_TOKEN
  - name: planka-db
    class: A
    method: postgres-password
    cadence: suspicion
    last_rotated: never
    params: {app: planka, service: planka-db, role: planka, database: planka}
    values:
      - secrets/apps/planka/.env.sops PLANKA_DB_PASSWORD
      - secrets/backup/services/planka.env.sops DB_PASSWORD
  - name: council-key
    class: A
    method: shared-secret
    cadence: quarterly
    last_rotated: never
    automatic: false
    note: Irreversible in effect; never rotated automatically.
    values:
      - secrets/apps/web/.env.sops DATA_KEY
EOF
P0=proxy-old-0123456789abcdef R0=restic-old-0123456789abcdef N0=ntfy-old-0123456789abcdef
D0=db-old-0123456789abcdef K0=council-0123456789abcdef
T0="tk_$(printf 'a%.0s' $(seq 29))"
remember "$P0" "$R0" "$N0" "$D0" "$K0" "$T0"
printf 'DOMAIN=example.org\nPROXY_SECRET=%s\n' "$P0" | encrypt secrets/.env.sops
printf 'PROXY_SECRET=%s\nNTFY_TOKEN=%s\nDATA_KEY=%s\n' "$P0" "$T0" "$K0" | encrypt secrets/apps/web/.env.sops
printf 'NTFY_DEPLOY_PASSWORD=%s\nNTFY_DEPLOY_TOPIC=deploys\n' "$N0" | encrypt secrets/apps/ntfy/.env.sops
printf 'SECRET_KEY=x\nPLANKA_DB_PASSWORD=%s\n' "$D0" | encrypt secrets/apps/planka/.env.sops
printf 'SERVICE_NAME=planka\nRESTIC_REPOSITORY=s3:planka\nRESTIC_PASSWORD=p\nDB_PASSWORD=%s\n' "$D0" | encrypt secrets/backup/services/planka.env.sops
printf 'SERVICE_NAME=env-files\nRESTIC_REPOSITORY=s3:env-files\nRESTIC_PASSWORD=%s\n' "$R0" | encrypt secrets/backup/services/env-files.env.sops
git -C "$REPO" add -A && git -C "$REPO" commit -q -m "initial"
git -C "$REPO" remote add origin "$B/origin.git" && git -C "$REPO" push -q origin main 2>/dev/null
git -C "$REPO" branch -q --set-upstream-to=origin/main main

# The box as it stands before any rotation.
repo_dir="$B/restic-repos/s3_env_files/keys"; mkdir -p "$repo_dir"
h "$R0" >"$repo_dir/k0000001"
printf '%s' "$N0" >"$B/ntfy/users/deploy-trigger"
printf 'web' >"$B/ntfy/tokens/$T0"
printf 'plain:%s' "$D0" >"$B/pg/credential"
mkdir -p "$B/containers/planka-db" "$B/containers/ntfy"
deploy_box
[[ "$(cat "$B/live")" == "$(git -C "$REPO" rev-parse HEAD)" ]] || fail "the fake box did not deploy the initial commit"
initial="$(git -C "$REPO" rev-parse HEAD)"

# Never zero valid credentials: the restic password in the live release and
# the one in main both open the repository.
restic_opens() {
  local pw="$1" k
  for k in "$repo_dir"/*; do [[ "$(cat "$k")" == "$(h "$pw")" ]] && return 0; done
  return 1
}
invariant() {
  local live main_pw
  live="$(sed -n 's/^RESTIC_PASSWORD=//p' "$B/etc-restic/services/env-files.env")"
  main_pw="$(value secrets/backup/services/env-files.env.sops RESTIC_PASSWORD origin/main)"
  restic_opens "$live" || fail "no-zero rule: the live restic password does not open the repository ($1)"
  restic_opens "$main_pw" || fail "no-zero rule: the restic password in main does not open the repository ($1)"
  local n; n="$(find "$repo_dir" -type f | wc -l | tr -d ' ')"
  (( n >= 1 )) || fail "no-zero rule: the repository has no key ($1)"
}
invariant "before any run"
pending() { find "$REPO/.git/rotation-pending" -name '*.env.sops' 2>/dev/null | grep -c . || true; }
commits_since() { git -C "$REPO" log --format=%s "$1..origin/main"; }

# --------------------------------------------------------------------------
# 1. The catalogue: --list, due, refusals.
# --------------------------------------------------------------------------
rotate_ok --list
grep -q '^proxy-secret .* never .*due' "$T/out" || fail "--list does not show proxy-secret as due: $(cat "$T/out")"
grep -q '^council-key .*not automatic' "$T/out" || fail "--list does not mark council-key: $(cat "$T/out")"
python3 -I "$SCAFFOLD/scripts/server/rotate.py" --due-report "$REPO/rotation.yaml" >"$T/due"
[[ "$(tr '\n' ' ' <"$T/due")" == "proxy-secret " ]] \
  || fail "--due-report listed: $(cat "$T/due")"
ok "the catalogue lists what is due: never rotated on a quarterly cadence; not the recent ones, the suspicion-only ones or the excluded key"
rotate_stops council-key
grep -q 'council-key is not rotated by this command' "$T/out" || fail "council-key was not refused: $(cat "$T/out")"
cp "$REPO/rotation.yaml" "$T/cat.bak"
sed -i.x 's#secrets/apps/ntfy/.env.sops NTFY_DEPLOY_PASSWORD#secrets/host/vars.env.sops notify_ntfy_token#' "$REPO/rotation.yaml"
rotate_stops --list
grep -q 'must be .<settings file> <KEY>' "$T/out" || fail "a host variable was accepted: $(cat "$T/out")"
cp "$T/cat.bak" "$REPO/rotation.yaml"; rm -f "$REPO/rotation.yaml.x"
ok "an entry marked automatic: false and a site-play variable are refused"

# --------------------------------------------------------------------------
# 2. A shared secret in two files, end to end.
# --------------------------------------------------------------------------
rotate_ok proxy-secret
P1="$(value secrets/.env.sops PROXY_SECRET)"; remember "$P1"
[[ "$P1" =~ ^[0-9a-f]{64}$ ]] || fail "the new proxy secret is not 64 hex characters"
[[ "$(value secrets/apps/web/.env.sops PROXY_SECRET)" == "$P1" ]] || fail "the two files disagree"
[[ "$(value secrets/apps/web/.env.sops NTFY_TOKEN)" == "$T0" ]] || fail "another value in the same file changed"
[[ "$(commits_since "$initial" | tr '\n' '|')" == "Record rotation of proxy-secret [skip ci]|Rotate proxy-secret [skip ci]|" ]] \
  || fail "unexpected commits: $(commits_since "$initial")"
for c in origin/main origin/main~1; do git -C "$REPO" cat-file commit "$c" | grep -q '^gpgsig' || fail "$c is not signed"; done
[[ "$(git -C "$REPO" log -1 --format=%H -- secrets)" == "$(git -C "$REPO" log -1 --format=%H "origin/main~1")" ]] || fail "the rotate commit is not the one before the record"
grep -q "PROXY_SECRET=$P1" "$B/containers/caddy/env" "$B/containers/web/env" || fail "the box did not deploy the new value"
grep -q 'last_rotated: 2026-12-07   # never rotated yet' "$REPO/rotation.yaml" || fail "the date (and its comment) was not recorded: $(grep -A3 proxy-secret "$REPO/rotation.yaml")"
grep -q '"systemctl", "start", "--no-block", "auto-deploy.service"' "$LOG" || fail "the deploy was not started on the box"
tail -n1 "$B/notify.log" | grep -q 'Credentials rotated' || fail "no ntfy report: $(cat "$B/notify.log")"
[[ "$(pending)" == 0 ]] || fail "the pending file was left behind"
ok "shared secret: generated, written to both files, one signed [skip ci] commit, deployed, verified in both containers, recorded and reported"

rotate_ok proxy-secret
P2="$(value secrets/.env.sops PROXY_SECRET)"; remember "$P2"
[[ "$P2" != "$P1" ]] || fail "a second rotation kept the value"
ok "a second rotation of the same credential makes a new value"

# --------------------------------------------------------------------------
# 3. restic: add, deploy, wait for a backup, remove the old key.
# --------------------------------------------------------------------------
before="$(git -C "$REPO" rev-parse origin/main)"
rotate_ok restic-files
R1="$(value secrets/backup/services/env-files.env.sops RESTIC_PASSWORD)"; remember "$R1"
grep -q 'waiting for a backup' "$T/out" || fail "the old key was not held for a backup: $(cat "$T/out")"
[[ "$(find "$repo_dir" -type f | wc -l | tr -d ' ')" == 2 ]] || fail "both keys should be valid until a backup has run"
{ restic_opens "$R0" && restic_opens "$R1"; } || fail "old and new should both open the repository"
[[ "$(pending)" == 1 ]] || fail "the pending rotation was not kept"
invariant "restic waiting for a backup"
rotate_ok restic-files
grep -q 'waiting for a backup' "$T/out" || fail "a re-run without a backup removed the key"
echo $(( $(cat "$B/clock") + 60 )) >"$B/stamps/env-files"
rotate_ok
grep -q 'resuming' "$T/out" || fail "the bare command did not resume the pending rotation: $(cat "$T/out")"
{ [[ "$(find "$repo_dir" -type f | wc -l | tr -d ' ')" == 1 ]] && restic_opens "$R1" && ! restic_opens "$R0"; } \
  || fail "the old key was not removed, or the new one was"
[[ "$(commits_since "$before" | grep -c '^Rotate restic-files')" == 1 ]] || fail "more than one rotate commit for restic"
[[ "$(pending)" == 0 ]] || fail "the pending file was left behind"
invariant "restic rotated"
ok "restic: the new key is added before the commit, both open until a backup succeeds, then the old key is removed"

# --------------------------------------------------------------------------
# 4. Interrupted runs finish when run again.
# --------------------------------------------------------------------------
# a. The connection drops right after restic key add ran on the box.
mkdir -p "$B/drop-after" "$B/drop-before"
touch "$B/drop-after/restic-add"
rotate_stops restic-files
grep -q 'The old value is still the one in use' "$T/out" || fail "the stop does not say what is in use: $(cat "$T/out")"
invariant "connection dropped after key add"
rotate_ok restic-files
grep -q 'already accepts the new password' "$T/out" || fail "the re-run added the key again: $(cat "$T/out")"
[[ "$(find "$repo_dir" -type f | wc -l | tr -d ' ')" == 2 ]] || fail "expected exactly two keys after the resumed add"
R2="$(value secrets/backup/services/env-files.env.sops RESTIC_PASSWORD)"; remember "$R2"
echo $(( $(cat "$B/clock") + 120 )) >"$B/stamps/env-files"
rotate_ok restic-files
invariant "resumed after a dropped key add"
ok "interrupted after restic key add: the re-run sees the key and does not add it twice"

# b. The push fails, then the next run pushes the commit it already made.
before="$(git -C "$REPO" rev-parse origin/main)"
git -C "$REPO" remote set-url --push origin "$T/nowhere.git"
rotate_stops ntfy-deploy-password
grep -q 'git push to main failed' "$T/out" || fail "unexpected stop: $(cat "$T/out")"
git -C "$REPO" remote set-url --push origin "$B/origin.git"
N1="$(value secrets/apps/ntfy/.env.sops NTFY_DEPLOY_PASSWORD)"; remember "$N1"
[[ "$(cat "$B/ntfy/users/deploy-trigger")" == "$N0" ]] || fail "ntfy changed before the deploy"
rotate_ok
[[ "$(cat "$B/ntfy/users/deploy-trigger")" == "$N1" ]] || fail "ntfy does not hold the new password"
[[ "$(commits_since "$before" | grep -c '^Rotate ntfy-deploy-password')" == 1 ]] || fail "the resumed run made a second commit"
ok "interrupted at the push: the re-run pushes the same commit, deploys, then changes the ntfy password"

# c. The connection drops after the deploy started; the deploy finishes on
#    the box and the re-run carries on from there.
touch "$B/drop-after/deploy-start"
rotate_stops ntfy-deploy-password
N2="$(value secrets/apps/ntfy/.env.sops NTFY_DEPLOY_PASSWORD)"; remember "$N2"
[[ "$(cat "$B/live")" == "$(git -C "$REPO" log -1 --format=%H -- secrets)" ]] || fail "the deploy did not finish on the box"
rotate_ok
[[ "$(cat "$B/ntfy/users/deploy-trigger")" == "$N2" ]] || fail "ntfy does not hold the new password after the resumed run"
ok "interrupted during the deploy: the re-run finds it live and does not deploy again"

# d. The commit fails (signing refused), with the files already written.
git -C "$REPO" config user.signingkey "$T/missing.pub"
rotate_stops proxy-secret
git -C "$REPO" config --unset user.signingkey
P3="$(value secrets/.env.sops PROXY_SECRET)"; remember "$P3"
[[ "$(git -C "$REPO" status --porcelain --untracked-files=no | wc -l | tr -d ' ')" == 2 ]] || fail "the written files are not left for the next run"
rotate_ok
[[ "$(value secrets/.env.sops PROXY_SECRET)" == "$P3" ]] || fail "the re-run generated another value instead of finishing"
grep -q "PROXY_SECRET=$P3" "$B/containers/web/env" || fail "the resumed value was not deployed"
ok "interrupted before the commit: the re-run commits the value already written"

# e. A drop after a change on the box that is not repeated: the ntfy password.
touch "$B/drop-after/ntfy-password"
rotate_stops ntfy-deploy-password
N3="$(value secrets/apps/ntfy/.env.sops NTFY_DEPLOY_PASSWORD)"; remember "$N3"
rotate_ok
[[ "$(cat "$B/ntfy/users/deploy-trigger")" == "$N3" ]] || fail "ntfy password not in place after resume"
ok "interrupted after the ntfy password change: the re-run checks, finds it done and finishes"

# --------------------------------------------------------------------------
# 5. ntfy token: mint, deploy, verify in the app, revoke the old one.
# --------------------------------------------------------------------------
rotate_ok web-ntfy-token
T1="$(value secrets/apps/web/.env.sops NTFY_TOKEN)"; remember "$T1"
[[ "$T1" =~ ^tk_[a-z0-9]{29}$ && "$T1" != "$T0" ]] || fail "no new token"
[[ -e "$B/ntfy/tokens/$T1" && ! -e "$B/ntfy/tokens/$T0" ]] || fail "the old token was not revoked, or the new one is missing"
ok "ntfy token: minted on the box, deployed, checked in the app's container, old token revoked"

# --------------------------------------------------------------------------
# 6. Postgres: refused without the hook; with it, the deploy sets the role's
#    password and a rollback puts the old one back.
# --------------------------------------------------------------------------
rotate_stops planka-db
grep -q 'does not run scaffold/docker/pg-password-sync.sh' "$T/out" || fail "the missing hook was not refused: $(cat "$T/out")"
printf 'bash scaffold/docker/pg-password-sync.sh planka-db planka planka\n' >>"$REPO/apps/planka/deploy.sh"
git -C "$REPO" commit -qam "planka: sync the database password at deploy" && git -C "$REPO" push -q origin main 2>/dev/null
touch "$B/pg-hook"; deploy_box
grep -q 'already accepts' "$B/hook.log" || fail "the hook changed a password that already matched: $(cat "$B/hook.log")"
rotate_ok planka-db
D1="$(value secrets/apps/planka/.env.sops PLANKA_DB_PASSWORD)"; remember "$D1"
[[ "$(value secrets/backup/services/planka.env.sops DB_PASSWORD)" == "$D1" ]] || fail "the backup's DB_PASSWORD was not changed with it"
grep -q "^SCRAM-SHA-256\\\$4096:" "$B/pg/credential" || fail "the database was not given a SCRAM verifier"
if grep -q "$D1" "$B/pg/credential"; then fail "the database statement carried the password itself"; fi
ok "postgres: refused until the app's hook runs the sync; then both files change together and the role takes a SCRAM verifier"

echo rollback >"$B/deploy_mode"
rotate_stops planka-db
grep -q 'rolled back to the previous release' "$T/out" || fail "the rollback was not reported: $(cat "$T/out")"
grep -q 'Credential rotation stopped: planka-db' "$B/notify.log" || fail "no ntfy alert for the stop"
D2="$(value secrets/apps/planka/.env.sops PLANKA_DB_PASSWORD)"; remember "$D2"
live_pw="$(sed -n 's/^PLANKA_DB_PASSWORD=//p' "$B/deploy/apps/planka/.env")"
[[ "$live_pw" == "$D1" ]] || fail "the rolled-back release does not hold the previous password"
printf '%s\n' "$D1" | VPS_ROTATE_TEST_PATH="$BOXBIN" VPS_ROTATE_DEPLOY_DIR="$B/deploy" bash "$SCAFFOLD/scripts/host/rotate-box.sh" pg-check planka-db planka planka | grep -qx accepted \
  || fail "after the rollback the database does not accept the live release's password"
rotate_stops planka-db
grep -q 'rolled back' "$T/out" || fail "a re-run tried to deploy the held commit: $(cat "$T/out")"
ok "postgres rollback: the hooks run again with the old release, the database takes the old password back, and the run stops and alerts"

# Give up the rotation: revert in main, let the box deploy it, abandon.
echo ok >"$B/deploy_mode"
bad="$(git -C "$REPO" log -1 --format=%H -- secrets)"
git -C "$REPO" revert --no-edit "$bad" >/dev/null && git -C "$REPO" push -q origin main 2>/dev/null
deploy_box
rotate_ok --abandon planka-db
[[ "$(pending)" == 0 ]] || fail "--abandon left the pending file"
ok "--abandon clears a rotation once main holds the old value again"

# restic rollback: the new key is added, the deploy rolls back, and the old
# password (live) and the new one (in main, held) both still open.
echo rollback >"$B/deploy_mode"
rotate_stops restic-files
R3="$(value secrets/backup/services/env-files.env.sops RESTIC_PASSWORD)"; remember "$R3"
{ restic_opens "$R2" && restic_opens "$R3"; } || fail "a rolled-back restic rotation left a password that does not open"
echo ok >"$B/deploy_mode"
bad="$(git -C "$REPO" log -1 --format=%H -- secrets)"
git -C "$REPO" revert --no-edit "$bad" >/dev/null && git -C "$REPO" push -q origin main 2>/dev/null
deploy_box
invariant "restic rolled back and reverted"
rotate_ok --abandon restic-files
{ restic_opens "$R2" && ! restic_opens "$R3"; } || fail "--abandon did not remove the unused new restic key"
invariant "restic abandoned"
ok "restic rollback: both passwords open while the commit is held; --abandon removes the unused new key"

# --------------------------------------------------------------------------
# 7. The box must have deployed main before a rotation starts.
# --------------------------------------------------------------------------
echo fail >"$B/deploy_mode"
git -C "$REPO" commit -q --allow-empty -m "an ordinary change" && git -C "$REPO" push -q origin main 2>/dev/null
deploy_box
rotate_stops proxy-secret
grep -q 'has not deployed main yet' "$T/out" || fail "a box behind main was not refused: $(cat "$T/out")"
echo ok >"$B/deploy_mode"; deploy_box
ok "a box that has not deployed main is refused before anything changes"

# --------------------------------------------------------------------------
# 8. No value in any argument list, output, alert or commit message.
# --------------------------------------------------------------------------
cat "$B/hook.log" >>"$T/all-output" 2>/dev/null || true
outputs=("$LOG" "$B/notify.log" "$T/out" "$B/hook.log")
git -C "$REPO" log --format='%B' >"$T/messages"; outputs+=("$T/messages")
leaks=0
while IFS= read -r v; do
  [[ -n "$v" ]] || continue
  for f in "${outputs[@]}"; do
    if grep -qF -- "$v" "$f"; then echo "LEAK: a value appears in $(basename "$f")" >&2; leaks=1; fi
  done
done <"$SEEN"
(( leaks == 0 )) || fail "values leaked into argument lists or logs"
[[ "$(wc -l <"$SEEN" | tr -d ' ')" -ge 15 ]] || fail "the leak check saw too few values to mean anything"
{ grep -q '"restic"' "$LOG" && grep -q '"ssh"' "$LOG" && grep -q '"sops", "set"' "$LOG"; } \
  || fail "the argument log is missing the programs it should have recorded"
ok "no value appears in any recorded argument list (laptop or box), in the output, the alerts or the commit messages ($(wc -l <"$SEEN" | tr -d ' ') values checked)"

echo "all $pass rotation checks passed"
