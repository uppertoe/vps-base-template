#!/usr/bin/env bash
# Offline checks for the sign-in gateway's restore guard, run by CI's lint
# job and by hand:
#
#   bash docker/tests/test-restore-guard.sh
#
# 1. The guard volume's shape. A service that sets RESTORE_GUARD_DIR in its
#    environment must mount a named volume, declared in the file and named
#    *_guard, at exactly that directory, writable, in a read-only container,
#    and the variable must not also be set from secrets/apps/<app>/.env.sops.
#    docker/check-restore-guard.py refuses every other shape (exit 1), and
#    render-caddy-routes.sh refuses the same shapes without writing a file.
#    The template's shape, a second gateway's shape and a service without
#    the variable pass.
#
# 2. The guard contract, dormant until apps/auth/auth.caddy begins with
#    "# guard-contract: N". With the marker, every gateway's app-roles.tsv
#    carries "@contract<TAB>N"; without it the rendered files are those the
#    committed renderer writes; a malformed marker is refused.
#    scripts/server/check-guard-contract.sh says it is dormant without the
#    marker (and runs no docker), and with it runs the gateway image's
#    -check-guards and fails when that fails.
#
# 3. The laptop orchestrator (scripts/server/restore.sh) takes
#    --gateway-ledger FILE or --no-gateway-ledger, and its dry run says at
#    stage 9 what it would do with the gateway ledger.
#
# No network, no docker (a stub stands in for check-guard-contract.sh), no
# server. Needs python3 with PyYAML, git and ssh-keygen.
# ok and bad always succeed, so 'test && ok || bad' cannot run both.
# shellcheck disable=SC2015
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
checker="$here/docker/check-restore-guard.py"
renderer="$here/docker/render-caddy-routes.sh"
contract_check="$here/scripts/server/check-guard-contract.sh"

failures=0
ok() { echo "ok: $1"; }
bad() { echo "FAIL: $1"; failures=$((failures + 1)); }

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

IMAGE='ghcr.io/uppertoe/vps-scaffold-auth:v9.9.9@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef'

# =============================================================================
# Fixture: a server root with apps/auth in the template's shape.
# =============================================================================
root="$work/srv"

auth_caddy_body() {
  cat <<'EOF'
# scaffold-lint: public -- the sign-in pages
auth.example.org {
	reverse_proxy auth:8080 {
		header_up X-Forwarded-Proto https
	}
}

(auth_gate_role) {
	reverse_proxy {vars.scaffold_gateway} {
		method GET
		rewrite /verify
		header_up X-Auth-App "{args[0]}"
		header_up X-Auth-Role "{args[1]}"
	}
}
EOF
}

# The template's compose for a gateway. Arguments: <service> <data volume>
# <guard volume>.
gateway_compose() {
  cat <<EOF
services:
  $1:
    image: $IMAGE
    user: "65532:65532"
    read_only: true
    cap_drop: [ALL]
    security_opt: [no-new-privileges:true]
    environment:
      - RESTORE_GUARD_DIR=/guard
    volumes:
      - $2:/data
      - $3:/guard

volumes:
  $2:
  $3:
EOF
}

fresh_root() {
  rm -rf "$root"
  mkdir -p "$root/apps/auth" "$root/apps/notes"
  printf 'include:\n  - apps/auth/docker-compose.yml\n  - apps/notes/docker-compose.yml\n' > "$root/docker-compose.yml"
  gateway_compose auth auth_data auth_guard > "$root/apps/auth/docker-compose.yml"
  auth_caddy_body > "$root/apps/auth/auth.caddy"
  # An ordinary app with a bind mount and no guard variable: never refused.
  cat > "$root/apps/notes/docker-compose.yml" <<'EOF'
services:
  notes:
    image: example/notes@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef
    environment:
      - NOTES_DIR=/guard
    volumes:
      - ./notes-data:/guard
      - /srv/notes:/data:ro
EOF
  cat > "$root/apps/notes/notes.caddy" <<'EOF'
# scaffold-lint: public -- a test fixture
notes.example.org {
	reverse_proxy notes:8080 {
		import strip_public
	}
}
EOF
}

add_second_gateway() {  # add_second_gateway [compose on stdin replaces the template's]
  mkdir -p "$root/apps/auth-markbot"
  printf '  - apps/auth-markbot/docker-compose.yml\n' >> "$root/docker-compose.yml"
  gateway_compose auth-markbot auth_markbot_data auth_markbot_guard > "$root/apps/auth-markbot/docker-compose.yml"
  cat > "$root/apps/auth-markbot/auth-markbot.caddy" <<'EOF'
# scaffold-gateway-domains: mark-bot.org
# scaffold-lint: public -- the sign-in pages for mark-bot.org
auth.mark-bot.org {
	reverse_proxy auth-markbot:8080 {
		header_up X-Forwarded-Proto https
	}
}
EOF
}

# set_auth_compose: replace apps/auth/docker-compose.yml with stdin.
set_auth_compose() { cat > "$root/apps/auth/docker-compose.yml"; }

# expect_guard <pass|refuse> <name>: run the checker and the renderer on
# $root and report one line.
expect_guard() {
  local want="$1" name="$2" crc=0 rrc=0 cout out_dir="$work/out" written why=""
  cout="$(python3 "$checker" "$root" 2>&1)" || crc=$?
  rm -rf "$out_dir"
  bash "$renderer" "$root" "$out_dir" > "$work/render.log" 2>&1 || rrc=$?
  written="$( (find "$out_dir" -type f 2>/dev/null || true) | wc -l | tr -d ' ')"
  if [[ "$want" == pass ]]; then
    [[ $crc -eq 0 ]] || why+=" checker exit $crc: $cout;"
    [[ $rrc -eq 0 ]] || why+=" renderer exit $rrc: $(tail -n3 "$work/render.log");"
  else
    [[ $crc -eq 1 ]] || why+=" checker exit $crc (want 1): $cout;"
    [[ $crc -ne 1 || -n "$cout" ]] || why+=" checker refused without a message;"
    [[ $rrc -ne 0 ]] || why+=" renderer exit 0;"
    [[ $rrc -eq 0 || "$written" -eq 0 ]] || why+=" renderer refused but wrote $written file(s);"
  fi
  [[ -z "$why" ]] && ok "$name" || bad "$name:$why"
}

# =============================================================================
# 1. The guard volume's shape
# =============================================================================

fresh_root
expect_guard pass "the template's guard shape passes"

fresh_root; add_second_gateway
expect_guard pass "a second gateway with auth_markbot_guard passes"

fresh_root
set_auth_compose <<EOF
services:
  auth:
    image: $IMAGE
    read_only: true
    environment:
      RESTORE_GUARD_DIR: /guard
    volumes:
      - type: volume
        source: auth_data
        target: /data
      - type: volume
        source: auth_guard
        target: /guard
volumes:
  auth_data:
  auth_guard:
EOF
expect_guard pass "a long-syntax guard mount with a map environment passes"

fresh_root
set_auth_compose <<EOF
services:
  auth:
    image: $IMAGE
    read_only: true
    environment:
      - "RESTORE_GUARD_DIR=/guard"
    volumes:
      - "auth_data:/data"
      - "auth_guard:/guard:rw"
volumes:
  auth_data:
  auth_guard:
EOF
expect_guard pass "quoted entries and an explicit :rw suffix pass"

fresh_root
set_auth_compose <<EOF
services:
  auth:
    image: $IMAGE
    read_only: true
    environment:
      - RESTORE_GUARD_DIR=/state/guard
    volumes:
      - auth_data:/data
      - auth_guard:/state/guard
volumes:
  auth_data:
  auth_guard:
EOF
expect_guard pass "the guard may live at any directory the variable names"

fresh_root
set_auth_compose <<EOF
services:
  auth:
    image: $IMAGE
    read_only: true
    environment:
      - RESTORE_GUARD_DIR=/guard
    volumes:
      - auth_data:/data
volumes:
  auth_data:
EOF
expect_guard refuse "the guard variable without a volume mount is refused"

fresh_root
set_auth_compose <<EOF
services:
  auth:
    image: $IMAGE
    read_only: true
    environment:
      RESTORE_GUARD_DIR: "/guard"
    volumes:
      - auth_data:/data
volumes:
  auth_data:
EOF
expect_guard refuse "the guard variable in map form without a mount is refused"

fresh_root
set_auth_compose <<EOF
services:
  auth:
    image: $IMAGE
    read_only: true
    environment:
      - RESTORE_GUARD_DIR=/state
    volumes:
      - auth_data:/data
      - auth_guard:/guard
volumes:
  auth_data:
  auth_guard:
EOF
expect_guard refuse "a guard volume mounted elsewhere than the variable's directory is refused"

fresh_root
set_auth_compose <<EOF
services:
  auth:
    image: $IMAGE
    read_only: true
    environment:
      - RESTORE_GUARD_DIR=/guard
    volumes:
      - auth_data:/data
      - auth_guard:/guard/sub
volumes:
  auth_data:
  auth_guard:
EOF
expect_guard refuse "a guard volume mounted below the directory is refused"

# The literal sources are the point: compose sees them unexpanded.
# shellcheck disable=SC2088,SC2016
for src in ./guard /srv/guard '~/guard' '${GUARD_DIR}' '$GUARD_DIR'; do
  fresh_root
  set_auth_compose <<EOF
services:
  auth:
    image: $IMAGE
    read_only: true
    environment:
      - RESTORE_GUARD_DIR=/guard
    volumes:
      - auth_data:/data
      - $src:/guard
volumes:
  auth_data:
EOF
  expect_guard refuse "a bind mount ($src) at the guard directory is refused"
done

fresh_root
set_auth_compose <<EOF
services:
  auth:
    image: $IMAGE
    read_only: true
    environment:
      - RESTORE_GUARD_DIR=/guard
    volumes:
      - auth_data:/data
      - type: bind
        source: ./guard
        target: /guard
volumes:
  auth_data:
EOF
expect_guard refuse "a long-syntax bind at the guard directory is refused"

fresh_root
set_auth_compose <<EOF
services:
  auth:
    image: $IMAGE
    read_only: true
    environment:
      - RESTORE_GUARD_DIR=/guard
    volumes:
      - auth_data:/data
      - /guard
volumes:
  auth_data:
EOF
expect_guard refuse "an anonymous volume at the guard directory is refused"

fresh_root
set_auth_compose <<EOF
services:
  auth:
    image: $IMAGE
    read_only: true
    environment:
      - RESTORE_GUARD_DIR=/guard
    tmpfs:
      - /guard
    volumes:
      - auth_data:/data
volumes:
  auth_data:
EOF
expect_guard refuse "a tmpfs at the guard directory is refused"

fresh_root
set_auth_compose <<EOF
services:
  auth:
    image: $IMAGE
    read_only: true
    environment:
      - RESTORE_GUARD_DIR=/guard
    tmpfs:
      - /tmp
      - /guard:size=1m,mode=0700
    volumes:
      - auth_data:/data
      - auth_guard:/guard
volumes:
  auth_data:
  auth_guard:
EOF
expect_guard refuse "a tmpfs with options over the guard volume is refused"

fresh_root
set_auth_compose <<EOF
services:
  auth:
    image: $IMAGE
    read_only: true
    environment:
      - RESTORE_GUARD_DIR=/guard
    volumes:
      - auth_data:/data
      - type: tmpfs
        target: /guard
volumes:
  auth_data:
EOF
expect_guard refuse "a long-syntax tmpfs at the guard directory is refused"

fresh_root
set_auth_compose <<EOF
services:
  auth:
    image: $IMAGE
    read_only: true
    environment:
      - RESTORE_GUARD_DIR=/guard
    volumes:
      - auth_data:/data
      - auth_guard:/guard:ro
volumes:
  auth_data:
  auth_guard:
EOF
expect_guard refuse "a read-only guard mount is refused"

fresh_root
set_auth_compose <<EOF
services:
  auth:
    image: $IMAGE
    read_only: true
    environment:
      - RESTORE_GUARD_DIR=/guard
    volumes:
      - auth_data:/data
      - type: volume
        source: auth_guard
        target: /guard
        read_only: true
volumes:
  auth_data:
  auth_guard:
EOF
expect_guard refuse "a long-syntax read-only guard mount is refused"

fresh_root
set_auth_compose <<EOF
services:
  auth:
    image: $IMAGE
    read_only: true
    environment:
      - RESTORE_GUARD_DIR=/guard
    volumes:
      - auth_data:/data
      - auth_guard:/guard
volumes:
  auth_data:
EOF
expect_guard refuse "a guard volume not declared at the top level is refused"

for vol in auth_data2 auth_guardian guard authguard; do
  fresh_root
  set_auth_compose <<EOF
services:
  auth:
    image: $IMAGE
    read_only: true
    environment:
      - RESTORE_GUARD_DIR=/guard
    volumes:
      - auth_data:/data
      - $vol:/guard
volumes:
  auth_data:
  $vol:
EOF
  expect_guard refuse "a guard volume named $vol (not *_guard) is refused"
done

fresh_root
set_auth_compose <<EOF
services:
  auth:
    image: $IMAGE
    environment:
      - RESTORE_GUARD_DIR=/guard
    volumes:
      - auth_data:/data
      - auth_guard:/guard
volumes:
  auth_data:
  auth_guard:
EOF
expect_guard refuse "a guarded service without read_only: true is refused"

fresh_root
sed -i.bak 's/read_only: true/read_only: false/' "$root/apps/auth/docker-compose.yml" && rm -f "$root/apps/auth/docker-compose.yml.bak"
expect_guard refuse "a guarded service with read_only: false is refused"

fresh_root
mkdir -p "$root/secrets/apps/auth"
printf 'AUTH_SECRET=ENC[AES256_GCM,data:abc,type:str]\nRESTORE_GUARD_DIR=ENC[AES256_GCM,data:xyz,type:str]\nsops_version=3.9.0\n' > "$root/secrets/apps/auth/.env.sops"
expect_guard refuse "the guard variable named in the app's .env.sops is refused"

fresh_root
mkdir -p "$root/secrets/apps/auth"
printf 'AUTH_SECRET=ENC[AES256_GCM,data:abc,type:str]\nsops_version=3.9.0\n' > "$root/secrets/apps/auth/.env.sops"
expect_guard pass "an .env.sops without the guard variable passes"

# Every service in the file is in scope, not only the one named after the app.
fresh_root
set_auth_compose <<EOF
services:
  auth:
    image: $IMAGE
    read_only: true
    environment:
      - RESTORE_GUARD_DIR=/guard
    volumes:
      - auth_data:/data
      - auth_guard:/guard
  auth-worker:
    image: $IMAGE
    read_only: true
    environment:
      RESTORE_GUARD_DIR: /guard
    volumes:
      - ./worker-guard:/guard
volumes:
  auth_data:
  auth_guard:
EOF
expect_guard refuse "a second service in the gateway's file with a bind at the guard is refused"

fresh_root
cat > "$root/apps/notes/docker-compose.yml" <<'EOF'
services:
  notes:
    image: example/notes@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef
    environment:
      - RESTORE_GUARD_DIR=/guard
    volumes:
      - ./notes-guard:/guard
EOF
expect_guard refuse "an ordinary app that sets the guard variable is held to the same shape"

# Scope: an app that is not enabled is not checked.
fresh_root
sed -i.bak '/apps\/notes/d' "$root/docker-compose.yml" && rm -f "$root/docker-compose.yml.bak"
cat > "$root/apps/notes/docker-compose.yml" <<'EOF'
services:
  notes:
    image: example/notes@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef
    environment:
      - RESTORE_GUARD_DIR=/guard
    volumes:
      - ./notes-guard:/guard
EOF
rcc=0; python3 "$checker" "$root" >/dev/null 2>&1 || rcc=$?
[[ $rcc -eq 0 ]] && ok "an app left out of the include list is not checked" || bad "an app left out of the include list is not checked (checker exit $rcc)"

fresh_root; add_second_gateway
cat > "$root/apps/auth-markbot/docker-compose.yml" <<EOF
services:
  auth-markbot:
    image: $IMAGE
    read_only: true
    environment:
      - RESTORE_GUARD_DIR=/guard
    volumes:
      - auth_markbot_data:/data
      - auth_markbot_data:/guard
volumes:
  auth_markbot_data:
EOF
expect_guard refuse "a second gateway whose guard is its data volume is refused"

# =============================================================================
# 2. The guard contract (dormant until the marker)
# =============================================================================

contract_line_count() {  # contract_line_count <file>: lines starting @contract
  if [[ -f "$1" ]]; then grep -c '^@contract' "$1" || true; else echo 0; fi
}

# Today's output: the committed renderer on the same fixture.
head_tree="$work/head"
mkdir -p "$head_tree"
if git -C "$here" archive HEAD docker 2>/dev/null | tar -x -C "$head_tree" 2>/dev/null && [[ -f "$head_tree/docker/render-caddy-routes.sh" ]]; then
  fresh_root; add_second_gateway
  rm -rf "$work/now" "$work/then"
  rc_now=0; bash "$renderer" "$root" "$work/now" >/dev/null 2>&1 || rc_now=$?
  rc_then=0; bash "$head_tree/docker/render-caddy-routes.sh" "$root" "$work/then" >/dev/null 2>&1 || rc_then=$?
  if [[ $rc_now -eq 0 && $rc_then -eq 0 ]] && diff -r "$work/now" "$work/then" >/dev/null; then
    ok "without the marker the rendered files are those the committed renderer writes"
  else
    bad "without the marker the rendered files match the committed renderer (rc now $rc_now, then $rc_then): $(diff -r "$work/now" "$work/then" 2>&1 | head -n5)"
  fi
  [[ "$(contract_line_count "$work/now/app-roles.tsv")" == 0 && "$(contract_line_count "$work/now/auth-markbot/app-roles.tsv")" == 0 ]] \
    && ok "without the marker no gateway's app-roles.tsv has an @contract line" || bad "without the marker no @contract line"
else
  echo "skip: could not extract the committed renderer from git HEAD"
fi

for n in 1 12; do
  fresh_root; add_second_gateway
  { printf '# guard-contract: %s\n' "$n"; auth_caddy_body; } > "$root/apps/auth/auth.caddy"
  rm -rf "$work/c-out"
  rc=0; bash "$renderer" "$root" "$work/c-out" > "$work/c.log" 2>&1 || rc=$?
  want="$(printf '@contract\t%s' "$n")"
  main_lines="$(grep '^@contract' "$work/c-out/app-roles.tsv" 2>/dev/null || true)"
  mb_lines="$(grep '^@contract' "$work/c-out/auth-markbot/app-roles.tsv" 2>/dev/null || true)"
  [[ $rc -eq 0 && "$main_lines" == "$want" ]] \
    && ok "with guard-contract: $n, app-roles.tsv carries @contract<TAB>$n once" || bad "with guard-contract: $n, app-roles.tsv carries @contract<TAB>$n once (rc $rc, got '$main_lines'): $(tail -n3 "$work/c.log")"
  [[ $rc -eq 0 && "$mb_lines" == "$want" ]] \
    && ok "with guard-contract: $n, the second gateway's app-roles.tsv carries it too" || bad "with guard-contract: $n, the second gateway's app-roles.tsv carries it (got '$mb_lines')"
done

fresh_root
{ auth_caddy_body | head -n1; printf '# guard-contract: 1\n'; auth_caddy_body | tail -n +2; } > "$root/apps/auth/auth.caddy"
rm -rf "$work/c-out"
bash "$renderer" "$root" "$work/c-out" >/dev/null 2>&1 || true
[[ "$(contract_line_count "$work/c-out/app-roles.tsv")" == 0 ]] \
  && ok "a guard-contract marker below the first line writes no @contract line" || bad "a marker below the first line writes no @contract line"

for v in x 0 1.5 -1 '' '1 2'; do
  fresh_root
  { printf '# guard-contract: %s\n' "$v"; auth_caddy_body; } > "$root/apps/auth/auth.caddy"
  rm -rf "$work/c-out"
  rc=0; bash "$renderer" "$root" "$work/c-out" >/dev/null 2>&1 || rc=$?
  [[ $rc -ne 0 && "$(contract_line_count "$work/c-out/app-roles.tsv")" == 0 ]] \
    && ok "a malformed marker 'guard-contract: $v' is refused" || bad "a malformed marker 'guard-contract: $v' is refused (rc $rc)"
done

# --- check-guard-contract.sh with a stub docker --------------------------------
stub_bin="$work/stub-bin"
mkdir -p "$stub_bin"
cat > "$stub_bin/docker" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$@" > "${STUB_DOCKER_ARGV:?}"
exit "${STUB_DOCKER_RC:-0}"
EOF
chmod +x "$stub_bin/docker"
argv_file="$work/docker.argv"

run_contract() {  # run_contract <docker exit>: sets crc and cout
  rm -f "$argv_file"
  crc=0
  cout="$(cd "$root" && PATH="$stub_bin:$PATH" SERVER_ROOT="$root" STUB_DOCKER_ARGV="$argv_file" STUB_DOCKER_RC="$1" \
    bash "$contract_check" 2>&1)" || crc=$?
}

fresh_root
bash "$renderer" "$root" "$root/.generated/caddy" >/dev/null 2>&1 || true
run_contract 0
[[ $crc -eq 0 ]] && grep -qi dormant <<<"$cout" \
  && ok "check-guard-contract.sh says the contract is dormant without the marker" || bad "check-guard-contract.sh is dormant without the marker (rc $crc): $cout"
[[ ! -e "$argv_file" ]] && ok "a dormant contract check runs no docker" || bad "a dormant contract check runs no docker: $(tr '\n' ' ' < "$argv_file")"

fresh_root
{ printf '# guard-contract: 1\n'; auth_caddy_body; } > "$root/apps/auth/auth.caddy"
bash "$renderer" "$root" "$root/.generated/caddy" >/dev/null 2>&1 || true
run_contract 0
argv="$(tr '\n' ' ' < "$argv_file" 2>/dev/null || true)"
after_flag="$(awk 'f { print; exit } $0 == "-check-guards" { f = 1 }' "$argv_file" 2>/dev/null || true)"
[[ $crc -eq 0 && "$argv" == "run "* && "$argv" == *" $IMAGE "* && -n "$after_flag" ]] \
  && ok "with the marker, check-guard-contract.sh runs the gateway image's -check-guards <path>" || bad "with the marker, the check runs docker run <image> -check-guards <path> (rc $crc, argv: $argv): $cout"
run_contract 1
[[ $crc -ne 0 ]] && ok "check-guard-contract.sh fails when -check-guards fails" || bad "check-guard-contract.sh fails when -check-guards fails (rc $crc)"

# =============================================================================
# 3. The laptop orchestrator: --gateway-ledger / --no-gateway-ledger
# =============================================================================
# The harness of docker/tests/test-restore-modes.sh: a throwaway server repo
# with a bare origin, stub ssh and ansible, real git signing.
if ! command -v ssh-keygen >/dev/null 2>&1; then
  echo "skip: ssh-keygen is missing, so the orchestrator checks cannot run"
else
  stubs="$work/bin"
  mkdir -p "$stubs"
  cat > "$stubs/ssh" <<'EOF'
#!/usr/bin/env bash
if [[ "$1" == -G ]]; then echo "hostname $2"; exit 0; fi
exit 255
EOF
  for c in ansible-playbook ansible-galaxy scp sops; do printf '#!/usr/bin/env bash\nexit 0\n' > "$stubs/$c"; done
  chmod +x "$stubs"/*
  orig_path="$PATH"
  export PATH="$stubs:$PATH"
  orig_home="$HOME"
  export HOME="$work/home"
  mkdir -p "$HOME"
  : > "$work/age-key.txt"
  export SOPS_AGE_KEY_FILE="$work/age-key.txt"
  ssh-keygen -q -t ed25519 -N "" -C test -f "$work/signing" >/dev/null

  new_repo() {
    local repo="$1" scaffold="$2"
    git init -q --bare "$repo.origin.git"
    mkdir -p "$repo/scripts" "$repo/ansible"
    ln -s "$scaffold" "$repo/scaffold"
    : > "$repo/docker-compose.yml"
    : > "$repo/id_admin"
    sed "s|example-org/myserver|test-org/clinic|; s|ansible_ssh_private_key_file: .*|ansible_ssh_private_key_file: $repo/id_admin|; s|\"you@example.org ssh-ed25519 AAAA...\"|\"test@example.org $(cut -d' ' -f1,2 "$work/signing.pub")\"|" \
      "$here/ansible/inventory/inventory.example.yml" > "$repo/ansible/inventory.yml"
    git -C "$repo" init -q -b main
    git -C "$repo" config user.email test@example.org
    git -C "$repo" config user.name test
    git -C "$repo" config gpg.format ssh
    git -C "$repo" config user.signingkey "$work/signing.pub"
    git -C "$repo" config commit.gpgsign true
    printf 'id_admin\n.restore-decrypted\nansible/hosts\n' > "$repo/.gitignore"
    git -C "$repo" add .gitignore docker-compose.yml ansible/inventory.yml
    git -C "$repo" commit -q -m init
    git -C "$repo" remote add origin "$repo.origin.git"
    git -C "$repo" push -q origin main
  }
  orchestrate() {  # orchestrate <repo> <args...>
    local repo="$1"; shift
    (cd "$repo" && SERVER_ROOT="$repo" bash "$here/scripts/server/restore.sh" "$@" 2>&1)
  }
  stage9() { awk '/9\/11/ { f = 1 } /10\/11/ { f = 0 } f'; }

  ledger="$work/ledger/deploy_auth_guard/revocations.jsonl"
  mkdir -p "$(dirname "$ledger")"
  printf '{"removed":"someone@example.org"}\n' > "$ledger"

  repo="$work/real-ledger"; new_repo "$repo" "$here"
  rc=0; out="$(orchestrate "$repo" --real --dry-run --gateway-ledger "$ledger" 192.0.2.20)" || rc=$?
  [[ $rc -eq 0 && "$out" != *"unknown option"* && "$out" == *"11/11 Verify"* ]] \
    && ok "the orchestrator accepts --gateway-ledger FILE on a real dry run" || bad "the orchestrator accepts --gateway-ledger FILE (rc $rc): $(tail -n5 <<<"$out")"
  stage9 <<<"$out" | grep -qi 'ledger' \
    && ok "the dry run's stage 9 mentions the gateway ledger" || bad "the dry run's stage 9 mentions the gateway ledger: $(stage9 <<<"$out")"

  repo="$work/real-noledger"; new_repo "$repo" "$here"
  rc=0; out="$(orchestrate "$repo" --real --dry-run --no-gateway-ledger 192.0.2.20)" || rc=$?
  [[ $rc -eq 0 && "$out" != *"unknown option"* && "$out" == *"11/11 Verify"* ]] \
    && ok "the orchestrator accepts --no-gateway-ledger on a real dry run" || bad "the orchestrator accepts --no-gateway-ledger (rc $rc): $(tail -n5 <<<"$out")"

  export PATH="$orig_path" HOME="$orig_home"
fi

if ((failures)); then echo "$failures check(s) failed"; exit 1; fi
echo "all restore guard checks passed"
