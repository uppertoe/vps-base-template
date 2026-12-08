#!/bin/bash
# Test of the stack gate's privilege check (vps-deploy-stack-gate, docs/08).
# Run as root in a throwaway Ubuntu container, with the repository mounted:
#   docker run --rm -v "$PWD":/r:ro ubuntu:24.04 bash /r/ansible/roles/deploy-user/files/test_vps_deploy_stack_gate.sh
# docker is a stub that prints the stack under test as `docker compose config`
# would, so each case is one compose service. A service that asks for root on
# the host (privileged mode, a capability outside the allow-list, a device,
# the root user, an unconfined profile, no cap_drop ALL) must be refused, and
# one that does not must pass; an exception holds only when it comes from the
# root-owned file, and never from the release itself.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
command -v python3 >/dev/null || { apt-get update -qq >/dev/null && apt-get install -y -qq python3 >/dev/null; }
fail() { echo "FAIL: $*"; exit 1; }
ok() { echo "ok: $*"; }
R="${R:-/r}"
GATE="$R/ansible/roles/deploy-user/files/vps-deploy-stack-gate"
CHECK="$R/ansible/files/compose-audit/check-compose-hardening.py"

mkdir -p /usr/local/sbin /usr/local/bin /usr/local/lib/vps-scaffold/bin /etc/vps-scaffold
install -m 0755 "$R/ansible/roles/deploy-user/files/python3-nobytecode" /usr/local/lib/vps-scaffold/bin/python3
install -m 0755 "$GATE" /usr/local/sbin/vps-deploy-stack-gate
install -m 0644 "$CHECK" /usr/local/lib/vps-scaffold/check-compose-hardening.py
cat >/usr/local/bin/docker <<'EOF'
#!/bin/sh
if [ "$1 $2" = "compose config" ]; then cat /tmp/stack.json; exit 0; fi
if [ "$1" = "version" ]; then echo 29.0.0; exit 0; fi
exit 1   # image inspect: no image is present, so only a user: in the file counts
EOF
chmod 0755 /usr/local/bin/docker

rel="$(mktemp -d)"   # a release with no scaffold: only the privilege check runs

# stack JSON: a hardened service, then the changes under test.
hardened='{"image":"app@sha256:aa","user":"10001:10001","cap_drop":["ALL"],"security_opt":["no-new-privileges:true"],"read_only":true}'
stack() {  # stack 'extra JSON members' (merged over the hardened service)
  python3 - "$hardened" "${1:-"{}"}" >/tmp/stack.json <<'PY'
import json, sys
svc = json.loads(sys.argv[1]); svc.update(json.loads(sys.argv[2]))
print(json.dumps({"services": {"web": svc}}))
PY
}
gate() { rc=0; out="$(/usr/local/sbin/vps-deploy-stack-gate "$rel" 2>&1)" || rc=$?; }
refused() {  # refused NAME 'extra JSON'
  stack "$2"; gate
  [[ $rc -eq 1 ]] || fail "$1 was not refused (exit $rc): $out"
  [[ "${out%%$'\n'*}" == "container privileges"$'\t'* ]] || fail "$1: the refusal's first line is not TITLE<TAB>WHY: $out"
  grep -q 'deploy-web-1' <<<"$out" || fail "$1: the refusal does not name the service: $out"
  ok "$1 is refused"
}
passes() {
  stack "$2"; gate
  [[ $rc -eq 0 ]] || fail "$1 was refused (exit $rc): $out"
  ok "$1 passes"
}

rm -f /etc/vps-scaffold/stack-exceptions.json
passes "a hardened service" '{}'
passes "NET_BIND_SERVICE, which is on the allow-list" '{"cap_add":["NET_BIND_SERVICE"]}'
refused "privileged: true" '{"privileged":true}'
refused "cap_add SYS_ADMIN" '{"cap_add":["SYS_ADMIN"]}'
refused "cap_add NET_ADMIN" '{"cap_add":["NET_ADMIN"]}'
refused "cap_add ALL" '{"cap_add":["ALL"]}'
refused "a device" '{"devices":["/dev/sda:/dev/xvda"]}'
refused "a device cgroup rule" '{"device_cgroup_rules":["c 1:3 mr"]}'
refused "user 0:0" '{"user":"0:0"}'
refused "user 0" '{"user":"0"}'
refused "user root" '{"user":"root"}'
refused "no user, and no image to say otherwise" '{"user":""}'
refused "seccomp unconfined" '{"security_opt":["no-new-privileges:true","seccomp=unconfined"]}'
refused "apparmor unconfined" '{"security_opt":["no-new-privileges:true","apparmor=unconfined"]}'
refused "no cap_drop" '{"cap_drop":[]}'
refused "cap_drop that is not ALL" '{"cap_drop":["NET_RAW"]}'

# The same refusal for a release whose scaffold predates the stack gate, and
# for one whose scaffold would pass whatever it is given.
stack '{"privileged":true}'
mkdir -p "$rel/scaffold/docker"
printf 'import sys\nsys.exit(0)\n' >"$rel/scaffold/docker/render-egress.py"
gate; [[ $rc -eq 1 ]] || fail "a release's own passing checkers excused a privileged service (exit $rc)"
rm -rf "$rel/scaffold"
ok "a release's scaffold cannot excuse a privileged service"

# Exceptions: the root-owned file, for the named container and control only.
cat >/etc/vps-scaffold/stack-exceptions.json <<'EOF'
{"deploy-web-1": ["privileged"]}
EOF
passes "a privileged service the inventory excepts" '{"privileged":true}'
refused "the same service with another privilege as well" '{"privileged":true,"cap_add":["SYS_ADMIN"]}'
cat >/etc/vps-scaffold/stack-exceptions.json <<'EOF'
{"deploy-other-1": ["privileged"]}
EOF
refused "an exception for another container" '{"privileged":true}'
rm -f /etc/vps-scaffold/stack-exceptions.json
# An exceptions file in the release is the release's own say, and is not read.
mkdir -p "$rel/ansible"
printf '{"deploy-web-1": ["privileged"]}\n' >"$rel/ansible/stack-exceptions.json"
printf 'audit_compose_exceptions:\n  deploy-web-1: [privileged, non_root, cap_add_minimal]\n' >"$rel/ansible/audit-exceptions.yml"
refused "privileged, with an exception written into the release" '{"privileged":true}'

# A volume-owner init container is root, with no network and two capabilities;
# the label that marks it must not buy a root container a network.
init='{"labels":{"vps-scaffold.audit":"init-volume-owner"},"user":"0:0","network_mode":"none","cap_add":["CHOWN","DAC_OVERRIDE"]}'
passes "a volume-owner init container" "$init"
refused "a root container that only claims to be a volume-owner init" '{"labels":{"vps-scaffold.audit":"init-volume-owner"},"user":"0:0","network_mode":"bridge"}'

# A gate that cannot find its checker refuses to run, rather than passing.
mv /usr/local/lib/vps-scaffold/check-compose-hardening.py /tmp/check.hold
stack '{}'; gate
[[ $rc -eq 2 ]] || fail "a missing checker did not stop the gate (exit $rc): $out"
mv /tmp/check.hold /usr/local/lib/vps-scaffold/check-compose-hardening.py
ok "a missing checker stops the gate"

# The gate writes no bytecode into the release it judges, even when a script
# of the release's own scaffold runs python3 -I, which ignores the variable.
mkdir -p "$rel/scaffold/docker" "$rel/scaffold/scripts/server"
# shellcheck disable=SC2016  # $SERVER_ROOT is for the script written here
printf '#!/bin/bash\npython3 -I "$SERVER_ROOT/scaffold/docker/render-egress.py"\nexit 0\n' >"$rel/scaffold/scripts/server/check-generated-sync.sh"
cat >"$rel/scaffold/docker/helper.py" <<'EOF'
x = 1
EOF
# Imports its neighbour by path, as render-egress.py imports stacklib.py: the
# import is what writes a __pycache__ unless the gate forbids it.
cat >"$rel/scaffold/docker/render-egress.py" <<'EOF'
import importlib.util, os
p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "helper.py")
spec = importlib.util.spec_from_file_location("helper", p)
spec.loader.exec_module(importlib.util.module_from_spec(spec))
EOF
printf 'import sys\nsys.exit(0)\n' >"$rel/scaffold/docker/render-app-uids.py"
stack '{}'; gate
[[ -z "$(find "$rel" -name '__pycache__' -o -name '*.pyc' | head -1)" ]] || fail "the gate left bytecode in the release: $(find "$rel" -name '*.pyc')"
ok "the gate writes no bytecode into the release"

echo "all stack gate tests passed"
