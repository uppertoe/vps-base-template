#!/usr/bin/env bash
# live-state.sh: check what is in force on a server, not just its files.
#
# Runs as root on the server. The post-provision smoke test and `make cis-scan`
# pipe it in; it changes nothing unless --pam-probe is given.
#
#   live-state.sh [--pam-probe]
#
#   audit     the loaded audit rules match the rules on disk, and the set is
#             locked (enabled 2)
#   sysctl    every setting in /etc/sysctl.d and /etc/sysctl.conf is what the
#             running kernel holds
#   sshd      `sshd -T` shows the scaffold's SSH policy in force
#   pam       the auth stack has pam_faillock around pam_unix and a correct
#             password reaches pam_permit; cron ran a job in the last two
#             hours and logged no credential failure in the last day
#   apparmor  AppArmor is on and every loaded profile is in enforce mode
#   motd      /etc/motd is static and names no OS, and no PAM service or
#             update-motd script shows the dynamic, OS-naming motd
#   firewall  UFW is active with deny in, out and routed, and the loaded rules
#             accept no mDNS or UPnP multicast and none of the ICMPv6 types
#             the firewall role removes
#
# --pam-probe also signs in as a throwaway user (created and removed here,
# with pamtester installed if missing): a correct password succeeds, enough
# wrong ones lock the account, and the correct one is then refused. It is for
# a test VM; it changes /etc/passwd, which AIDE on a server would report.
#
# Each check prints "PASS name: detail" or "FAIL name: detail". The exit
# status is 1 when any check fails.
set -uo pipefail
export LC_ALL=C
PROBE=0
[[ ${1:-} == --pam-probe ]] && PROBE=1
failed=0
pass() { printf 'PASS %s: %s\n' "$1" "$2"; }
fail() { printf 'FAIL %s: %s\n' "$1" "$2"; failed=1; }

# --- audit ---------------------------------------------------------------------
if command -v auditctl >/dev/null; then
  enabled=$(auditctl -s 2>/dev/null | awk '$1 == "enabled" {print $2}')
  loaded=$(auditctl -l 2>/dev/null | grep -c -v '^No rules')
  ondisk=$(grep -cE '^-(a|w) ' /etc/audit/audit.rules 2>/dev/null)
  if [[ $enabled == 2 && $loaded -gt 0 && $loaded == "$ondisk" ]]; then
    pass audit "$loaded rules loaded of $ondisk in /etc/audit/audit.rules, locked (enabled 2)"
  else
    fail audit "enabled=${enabled:-?}, $loaded rules loaded of ${ondisk:-?} in /etc/audit/audit.rules"
  fi
  if augenrules --check 2>&1 | grep -q 'No change'; then
    pass audit-merge "/etc/audit/audit.rules matches rules.d"
  else
    fail audit-merge "/etc/audit/audit.rules differs from rules.d (augenrules --check)"
  fi
else
  pass audit "auditd is not installed on this host (os_auditd_enabled: false)"
fi

# --- sysctl --------------------------------------------------------------------
# systemd-sysctl's order: files by name across the directories, the first
# directory winning a name clash; within that order, the last setting wins.
sysctl_out=$(python3 -I - <<'PY'
import glob, os, re
dirs = ["/etc/sysctl.d", "/run/sysctl.d", "/usr/local/lib/sysctl.d", "/usr/lib/sysctl.d", "/lib/sysctl.d"]
files = {}
for d in dirs:
    for f in glob.glob(d + "/*.conf"):
        files.setdefault(os.path.basename(f), f)
want = {}
for name in sorted(files):
    for line in open(files[name], errors="replace"):
        line = line.strip()
        if not line or line[0] in "#;" or "=" not in line:
            continue
        k, v = (x.strip() for x in line.split("=", 1))
        k = k.lstrip("-").replace("/", ".")
        if "*" in k or "?" in k:
            continue
        want[k] = " ".join(v.split())
bad, n = [], 0
for k, v in sorted(want.items()):
    path = "/proc/sys/" + k.replace(".", "/")
    if not os.path.exists(path):
        continue  # an interface or module that is not present now
    try:
        got = " ".join(open(path).read().split())
    except OSError:
        continue
    n += 1
    if got != v:
        bad.append(f"{k}={got} (want {v})")
print(n)
for b in bad:
    print(b)
PY
)
n=$(head -1 <<<"$sysctl_out"); bad=$(tail -n +2 <<<"$sysctl_out")
if [[ -z $bad ]]; then pass sysctl "$n settings match the running kernel"
else fail sysctl "$(paste -sd';' <<<"$bad")"; fi

# --- sshd ----------------------------------------------------------------------
if T=$(sshd -T 2>/dev/null); then
  get() { awk -v k="$1" '$1 == k { $1 = ""; sub(/^ /, ""); print; exit }' <<<"$T"; }
  probs=()
  for kv in permitrootlogin=no passwordauthentication=no permitemptypasswords=no \
            hostbasedauthentication=no ignorerhosts=yes x11forwarding=no disableforwarding=yes \
            gssapiauthentication=no kerberosauthentication=no usepam=yes; do
    [[ $(get "${kv%%=*}") == "${kv#*=}" ]] || probs+=("${kv%%=*}=$(get "${kv%%=*}")")
  done
  (( $(get maxauthtries) <= 4 )) || probs+=("maxauthtries=$(get maxauthtries)")
  (( $(get maxsessions) <= 10 )) || probs+=("maxsessions=$(get maxsessions)")
  (( $(get logingracetime) <= 60 )) || probs+=("logingracetime=$(get logingracetime)")
  (( $(get clientaliveinterval) > 0 && $(get clientalivecountmax) > 0 )) || probs+=("clientalive=$(get clientaliveinterval)/$(get clientalivecountmax)")
  [[ $(get loglevel) =~ ^(INFO|VERBOSE)$ ]] || probs+=("loglevel=$(get loglevel)")
  [[ -n $(get allowusers) || -n $(get allowgroups) ]] || probs+=("no allowusers or allowgroups")
  [[ $(get banner) != none ]] || probs+=("banner=none")
  get ciphers | grep -qE 'cbc|3des|arcfour|rc4' && probs+=("ciphers include a weak one: $(get ciphers)")
  get macs | grep -qE 'md5|(^|,)hmac-sha1|umac-64[^-]|-96' && probs+=("macs include a weak one: $(get macs)")
  get kexalgorithms | grep -qE 'group1-|group14-sha1|group-exchange-sha1' && probs+=("kex includes a weak one")
  if (( ${#probs[@]} == 0 )); then pass sshd "the running configuration has the scaffold's policy"
  else fail sshd "$(IFS=';'; echo "${probs[*]}")"; fi
else
  fail sshd "sshd -T failed"
fi

# --- pam -----------------------------------------------------------------------
shape=$(awk '
  $1 == "auth" { n++; if ($0 ~ /pam_unix\.so/) { u++; unix = n }
                 if (NF == 4 && $2 == "requisite" && $3 == "pam_faillock.so" && $4 == "preauth") pre = n
                 if (NF == 4 && $2 == "[default=die]" && $3 == "pam_faillock.so" && $4 == "authfail") fail = n
                 line[n] = $0 }
  END { jump = 0; if (match(line[unix], /success=[0-9]+/)) jump = substr(line[unix], RSTART + 8, RLENGTH - 8) + 0
        ok = u == 1 && pre && fail && pre < unix && unix < fail && line[unix + jump + 1] ~ /pam_permit\.so/
        print ok ? "ok" : "bad" }' /etc/pam.d/common-auth)
if [[ $shape == ok ]]; then pass pam-stack "pam_faillock sits around pam_unix and a correct password reaches pam_permit"
else fail pam-stack "common-auth: $(grep -E '^auth' /etc/pam.d/common-auth | awk '{print $2, $3, $4}' | paste -sd'|')"; fi
setcred=$(journalctl --since -24h -q --no-pager -g 'Failure setting user credentials' 2>/dev/null | wc -l)
ran=$(journalctl --since -2h -q --no-pager -u cron -g ' CMD ' 2>/dev/null | wc -l)
if [[ $setcred == 0 && $ran -gt 0 ]]; then pass pam-cron "cron started $ran job(s) in the last two hours, with no credential failure in a day"
else fail pam-cron "cron started $ran job(s) in the last two hours, with $setcred credential failure(s) in a day"; fi

if [[ $PROBE == 1 ]]; then
  command -v pamtester >/dev/null || DEBIAN_FRONTEND=noninteractive apt-get install -y -qq pamtester >/dev/null 2>&1
  u=cisprobe pw='Probe-horse-9-staple'
  deny=$(awk -F' *= *' '$1 == "deny" {print $2}' /etc/security/faillock.conf)
  userdel -r "$u" >/dev/null 2>&1
  useradd -m -s /usr/sbin/nologin "$u" && usermod -p "$(openssl passwd -6 "$pw")" "$u"
  try() { echo "$1" | pamtester login "$u" authenticate >/dev/null 2>&1; }
  r1=no r2=no r3=no
  try "$pw" && r1=yes
  for _ in $(seq 1 "${deny:-4}"); do try wrong-password; done
  try "$pw" || r2=yes
  faillock --user "$u" --reset; try "$pw" && r3=yes
  # A console login session opens and closes (pam_motd and the rest of the
  # session stack), and su asks for and accepts the user's password.
  r4=no r5=no
  echo "$pw" | pamtester login "$u" authenticate open_session close_session >/dev/null 2>&1 && r4=yes
  echo "$pw" | pamtester su "$u" authenticate acct_mgmt >/dev/null 2>&1 && r5=yes
  userdel -r "$u" >/dev/null 2>&1
  if [[ $r1/$r2/$r3 == yes/yes/yes ]]; then pass pam-probe "a correct password succeeds, $deny wrong ones lock the account, a reset unlocks it"
  else fail pam-probe "correct=$r1 locked-after-$deny=$r2 after-reset=$r3"; fi
  if [[ $r4/$r5 == yes/yes ]]; then pass pam-session "a console login session opens and closes, and su accepts the password"
  else fail pam-session "login-session=$r4 su=$r5"; fi
fi

# --- motd ----------------------------------------------------------------------
# CIS v2.0.0 1.6.1, 1.6.4, 1.6.9: the motd names no OS, pam_motd shows only a
# static file, and no update-motd script names the OS.
# shellcheck disable=SC1091  # the host's own file
os_id=$(. /etc/os-release && printf '%s' "$ID")
probs=()
[[ $(stat -c '%U:%G %a' /etc/motd 2>/dev/null) == "root:root 644" ]] || probs+=("/etc/motd is missing or not root 0644")
grep -qiP "(\\\\v|\\\\r|\\\\m|\\\\s|\\b${os_id}\\b)" /etc/motd 2>/dev/null && probs+=("/etc/motd names the OS")
grep -lsP '^\s*session\s+\S+\s+pam_motd\.so\b.*(motd=/run/motd\.dynamic|pam_motd\.so\s+noupdate)' \
  /etc/pam.d/sshd /etc/pam.d/login /etc/pam.d/su >/dev/null && probs+=("a PAM service still shows the dynamic motd")
grep -lsiP "(\\\\v|\\\\r|\\\\m|\\\\s|\\b${os_id}\\b)" /etc/update-motd.d/* >/dev/null && probs+=("an update-motd script names the OS")
if (( ${#probs[@]} == 0 )); then pass motd "a static /etc/motd that names no OS, and pam_motd shows only that"
else fail motd "$(IFS=';'; echo "${probs[*]}")"; fi

# --- firewall ------------------------------------------------------------------
if command -v ufw >/dev/null; then
  st=$(ufw status verbose 2>/dev/null)
  rules=$( { iptables -S 2>/dev/null; ip6tables -S 2>/dev/null; } | grep -E '^-A ufw6?-before-(input|output) ')
  probs=()
  grep -q '^Status: active' <<<"$st" || probs+=("ufw is not active")
  grep -q '^Default: deny (incoming), deny (outgoing), deny (routed)' <<<"$st" \
    || probs+=("defaults: $(grep '^Default:' <<<"$st")")
  grep -qE -- '--dport (5353|1900) ' <<<"$rules" && probs+=("mDNS or UPnP multicast is accepted")
  grep -qE -- '-A ufw6-before-input .*--icmpv6-type (133|router-solicitation|131|132|141|142|143|144|145|146|147|148|149|151|152|153) ' \
    <<<"$rules" && probs+=("an ICMPv6 type the firewall role removes is accepted inbound")
  if (( ${#probs[@]} == 0 )); then pass firewall "ufw active, deny in/out/routed, no multicast discovery or surplus ICMPv6 accepted"
  else fail firewall "$(IFS=';'; echo "${probs[*]}")"; fi
fi

# --- apparmor ------------------------------------------------------------------
if aa=$(aa-status --json 2>/dev/null); then
  counts=$(python3 -I -c 'import json,sys
p=json.load(sys.stdin).get("profiles",{})
m={}
for v in p.values(): m[v]=m.get(v,0)+1
print(" ".join(f"{k}={v}" for k,v in sorted(m.items())))' <<<"$aa")
  if [[ $counts =~ ^enforce=[0-9]+$ ]]; then pass apparmor "every loaded profile is in enforce mode ($counts)"
  else fail apparmor "profile modes: ${counts:-none loaded}"; fi
else
  fail apparmor "aa-status failed (AppArmor off?)"
fi

exit "$failed"
