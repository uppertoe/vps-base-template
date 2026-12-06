#!/usr/bin/env python3
"""Stand-ins for test-rotate.sh: a fake box reached over a fake ssh, a fake
sops, and argument recorders. One file, dispatched on the name it is run as
(the test links each name to it).

Every program here appends its argument list to $FAKE_LOG, which is what the
test searches for leaked values: on the box that list is what auditd records.

Laptop side:
  ssh        runs the box helper (scripts/host/rotate-box.sh) locally, with the
             box's programs below first on PATH; $FAKE_BOX/drop-after/<op>
             makes the connection drop after the operation ran, and
             $FAKE_BOX/drop-before/<op> before it.
  sops       a reversible stand-in (base64 per value) for decrypt, encrypt and
             set --value-stdin; with $REAL_SOPS it records and runs real sops.
  git        records, then runs the real git ($REAL_GIT).
Box side:
  docker, restic, systemctl (auto-deploy), vps-release, vps-notify, curl
  (ntfy's API), ntfy, psql, hostname, sha256sum, stat.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
from pathlib import Path

NAME = os.path.basename(sys.argv[0])
ARGS = sys.argv[1:]
BOX = Path(os.environ.get("FAKE_BOX", "/nonexistent"))


def log(name=NAME, args=ARGS):
    with open(os.environ["FAKE_LOG"], "a") as f:
        f.write(json.dumps([name, *args]) + "\n")


def rd(p, default=""):
    try:
        return Path(p).read_text().strip()
    except FileNotFoundError:
        return default


def wr(p, s):
    Path(p).parent.mkdir(parents=True, exist_ok=True)
    Path(p).write_text(s)


# ---------------------------------------------------------------- sops ----
def enc_dotenv(text):
    out = []
    for line in text.split("\n"):
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out.append(f"{k}=ENC[{base64.b64encode(v.encode()).decode()}]")
    return "\n".join(out + ["sops_fake=1"]) + "\n"


def dec_dotenv(text):
    out = []
    for line in text.split("\n"):
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)=ENC\[(.*)\]$", line)
        if m:
            out.append(f"{m.group(1)}={base64.b64decode(m.group(2)).decode()}")
    return "\n".join(out) + "\n"


def sops():
    log()
    if os.environ.get("REAL_SOPS"):
        os.execv(os.environ["REAL_SOPS"], ["sops", *ARGS])
    a = list(ARGS)
    files = [x for x in a if not x.startswith("-")]
    if a and a[0] == "set":
        key = json.loads(a[-1])[0]
        value = json.loads(sys.stdin.read())
        f = Path(a[-2])
        plain = dec_dotenv(f.read_text())
        lines = [l for l in plain.split("\n") if l]
        found = False
        for i, l in enumerate(lines):
            if l.split("=", 1)[0] == key:
                lines[i] = f"{key}={value}"
                found = True
        if not found:
            lines.append(f"{key}={value}")
        f.write_text(enc_dotenv("\n".join(lines)))
        return 0
    if "--decrypt" in a or "-d" in a:
        src = files[-1]
        data = sys.stdin.read() if src == "/dev/stdin" else Path(src).read_text()
        if "sops_fake=1" not in data:
            print("not a sops file", file=sys.stderr)
            return 1
        sys.stdout.write(dec_dotenv(data))
        return 0
    if "--encrypt" in a or "-e" in a:
        src = files[-1]
        data = sys.stdin.read() if src == "/dev/stdin" else Path(src).read_text()
        sys.stdout.write(enc_dotenv(data))
        return 0
    print(f"fake sops: unsupported {a}", file=sys.stderr)
    return 2


def git():
    log()
    os.execv(os.environ["REAL_GIT"], ["git", *ARGS])


# ----------------------------------------------------------------- ssh ----
def ssh():
    log()
    a = list(ARGS)
    while a and a[0].startswith("-"):
        a = a[2:] if a[0] in ("-o", "-i") else a[1:]
    target, remote = a[0], a[1:]
    assert remote[:4] == ["sudo", "-n", "bash", "/opt/deploy/scaffold/scripts/host/rotate-box.sh"], remote
    op = remote[4]
    for when in ("drop-before",):
        f = BOX / when / op
        if f.exists():
            f.unlink()
            print("Connection reset by peer", file=sys.stderr)
            return 255
    env = dict(os.environ,
               VPS_ROTATE_TEST_PATH=os.environ["FAKE_BOXBIN"],
               VPS_ROTATE_DEPLOY_DIR=str(BOX / "deploy"),
               VPS_ROTATE_RESTIC_DIR=str(BOX / "etc-restic"),
               VPS_ROTATE_STAMP_DIR=str(BOX / "stamps"))
    helper = os.path.join(os.environ["FAKE_SCAFFOLD"], "scripts/host/rotate-box.sh")
    p = subprocess.run(["bash", helper, *remote[4:]], env=env, stdin=sys.stdin,
                       capture_output=True, text=True)
    f = BOX / "drop-after" / op
    if f.exists():
        f.unlink()
        print("Connection reset by peer", file=sys.stderr)
        return 255
    sys.stdout.write(p.stdout)
    sys.stderr.write(p.stderr)
    return p.returncode


# ----------------------------------------------------------- the box ------
def containers():
    return BOX / "containers"


def deploy():
    """auto-deploy: render the tip of the origin into the containers, the
    backup settings and the release, run the hooks; or roll back."""
    git_ = os.environ["REAL_GIT"]
    origin = str(BOX / "origin.git")
    tip = subprocess.run([git_, "--git-dir", origin, "rev-parse", "main"], capture_output=True, text=True).stdout.strip()
    live = rd(BOX / "live", "none")
    if tip == live:
        wr(BOX / "deploy_result", "success")
        return
    mode = rd(BOX / "deploy_mode", "ok")
    if mode == "fail":
        wr(BOX / "deploy_result", "exit-code")
        return
    render(tip)
    if mode == "rollback":
        wr(BOX / "held", tip)
        render(live)  # the previous release, its hooks run again
        wr(BOX / "deploy_result", "exit-code")
        return
    wr(BOX / "live", tip)
    wr(BOX / "deploy_result", "success")


def render(commit):
    git_ = os.environ["REAL_GIT"]
    origin = str(BOX / "origin.git")
    names = subprocess.run([git_, "--git-dir", origin, "ls-tree", "-r", "--name-only", commit, "secrets/"],
                           capture_output=True, text=True).stdout.split()
    sops_bin = os.path.join(os.environ["FAKE_BIN"], "sops")
    for n in names:
        if not n.endswith(".env.sops"):
            continue
        blob = subprocess.run([git_, "--git-dir", origin, "show", f"{commit}:{n}"], capture_output=True, text=True).stdout
        tmp = BOX / "tmp" / "cipher.env.sops"
        wr(tmp, blob)
        plain = subprocess.run([sops_bin, "--decrypt", "--input-type", "dotenv", "--output-type", "dotenv", str(tmp)],
                               capture_output=True, text=True, check=True).stdout
        tmp.unlink()
        m = re.match(r"^secrets/apps/([^/]+)/\.env\.sops$", n)
        if n == "secrets/.env.sops":
            wr(containers() / "caddy" / "env", plain)
            wr(BOX / "deploy" / ".env", plain)
        elif m:
            wr(containers() / m.group(1) / "env", plain)
            wr(BOX / "deploy" / "apps" / m.group(1) / ".env", plain)
        elif n.startswith("secrets/backup/services/"):
            dst = BOX / "etc-restic" / "services" / (Path(n).name[: -len(".sops")])
            if rd(dst) != plain.strip():
                wr(dst, plain)
                # Truncated to whole seconds, as the helper compares them.
                t = int(rd(BOX / "clock", "1000")) + 1000
                wr(BOX / "clock", str(t))
                os.utime(dst, (t, t))
    if (BOX / "pg-hook").exists():
        env = dict(os.environ, PATH=os.environ["FAKE_BOXBIN"] + ":" + os.environ["PATH"], COMPOSE_PROJECT_NAME="deploy")
        p = subprocess.run(["bash", os.path.join(os.environ["FAKE_SCAFFOLD"], "docker/pg-password-sync.sh"),
                            "planka-db", "planka", "planka"], env=env, capture_output=True, text=True, cwd=BOX / "deploy")
        with open(BOX / "hook.log", "a") as f:
            f.write(p.stdout + p.stderr)
        if p.returncode != 0:
            raise SystemExit(f"hook failed: {p.stderr}")


def systemctl():
    log()
    if ARGS[:2] == ["show", "-p"]:
        prop = ARGS[2]
        print(rd(BOX / ("deploy_state" if prop == "ActiveState" else "deploy_result"),
                 "inactive" if prop == "ActiveState" else "success"))
        return 0
    if ARGS[:3] == ["start", "--no-block", "auto-deploy.service"]:
        deploy()
        return 0
    return 1


def vps_release():
    log()
    print(rd(BOX / ("live" if ARGS[0] == "current" else "held"), "none" if ARGS[0] == "current" else ""))
    return 0


def vps_notify():
    log()
    with open(BOX / "notify.log", "a") as f:
        f.write(json.dumps(ARGS) + "\n")
    return 0


def docker():
    log()
    a = list(ARGS)
    if a[0] == "ps":
        svc = [x.rsplit("=", 1)[1] for x in a if x.startswith("label=com.docker.compose.service=")][0]
        if (containers() / svc).is_dir():
            print(svc)
        return 0
    if a[0] == "inspect":
        sys.stdout.write(rd(containers() / a[-1] / "env") + "\n")
        return 0
    if a[0] == "exec":
        a = a[1:]
        while a[0].startswith("-"):
            a = a[1:]
        ctr, cmd = a[0], a[1:]
        env = dict(os.environ, CONTAINER=ctr, PATH=os.environ["FAKE_BOXBIN"] + ":" + os.environ["PATH"])
        return subprocess.run(cmd, env=env, stdin=sys.stdin).returncode
    if a[:2] == ["compose", "config"]:
        # The database service's POSTGRES_PASSWORD, interpolated from Planka's
        # rendered settings, as compose would.
        env = dict(l.split("=", 1) for l in rd(BOX / "deploy" / "apps" / "planka" / ".env").split("\n") if "=" in l)
        print(json.dumps({"services": {"planka-db": {"environment": {"POSTGRES_PASSWORD": env.get("PLANKA_DB_PASSWORD")}}}}))
        return 0
    return 1


def restic():
    log()
    a = list(ARGS)
    pwfile = newfile = None
    rest = []
    while a:
        x = a.pop(0)
        if x == "--password-file":
            pwfile = a.pop(0)
        elif x == "--new-password-file":
            newfile = a.pop(0)
        elif x in ("--host", "--user"):
            a.pop(0)
        elif x == "--no-cache":
            pass
        else:
            rest.append(x)
    repo = BOX / "restic-repos" / re.sub(r"[^A-Za-z0-9]", "_", os.environ["RESTIC_REPOSITORY"]) / "keys"
    h = lambda s: hashlib.sha256(s.encode()).hexdigest()
    pw = Path(pwfile).read_text()
    keys = {p.name: p.read_text().strip() for p in repo.iterdir()}
    current = [k for k, v in keys.items() if v == h(pw)]
    if not current:
        print("Fatal: wrong password or no key found", file=sys.stderr)
        return 1
    if rest[:2] == ["key", "list"]:
        print(json.dumps([{"current": k == current[0], "id": k} for k in sorted(keys)]))
        return 0
    if rest[:2] == ["key", "add"]:
        kid = secrets.token_hex(4)
        (repo / kid).write_text(h(Path(newfile).read_text()))
        return 0
    if rest[:2] == ["key", "remove"]:
        if rest[2] == current[0]:
            print("refusing to remove the current key", file=sys.stderr)
            return 1
        (repo / rest[2]).unlink()
        return 0
    return 2


def curl():
    log()
    cfg = sys.stdin.read()
    url = ARGS[-1]
    users = BOX / "ntfy" / "users"
    tokens = BOX / "ntfy" / "tokens"
    who = None
    m = re.search(r'user = "([^:]+):(.*)"', cfg)
    if m and rd(users / m.group(1)) == m.group(2):
        who = m.group(1)
    m = re.search(r'Authorization: Bearer (tk_\w+)', cfg)
    tok = m.group(1) if m else None
    if tok and (tokens / tok).exists():
        who = rd(tokens / tok)
    if who is None:
        return 22
    if "DELETE" in ARGS and url.endswith("/v1/account/token"):
        (tokens / tok).unlink()
        return 0
    print(json.dumps({"username": who}))
    return 0


def ntfy():
    log()
    a = list(ARGS)
    if a[:2] == ["user", "change-pass"]:
        wr(BOX / "ntfy" / "users" / a[2], os.environ["NTFY_PASSWORD"])
        return 0
    if a[:2] == ["token", "add"]:
        user = a[-1]
        tok = "tk_" + "".join(secrets.choice("abcdefghijklmnopqrstuvwxyz0123456789") for _ in range(29))
        wr(BOX / "ntfy" / "tokens" / tok, user)
        print(f"token {tok} created for user {user}, never expires")
        return 0
    return 1


def scram_ok(verifier, pw):
    m = re.fullmatch(r"SCRAM-SHA-256\$(\d+):([^$]+)\$([^:]+):(.+)", verifier)
    it, salt, stored = int(m.group(1)), base64.b64decode(m.group(2)), base64.b64decode(m.group(3))
    salted = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, it)
    ck = hmac.new(salted, b"Client Key", "sha256").digest()
    return hashlib.sha256(ck).digest() == stored


def psql():
    log()
    cred = rd(BOX / "pg" / "credential")
    if "-h" in ARGS:
        pw = os.environ.get("PGPASSWORD", "")
        ok = (cred == f"plain:{pw}") if cred.startswith("plain:") else scram_ok(cred, pw)
        if ok:
            print("1")
            return 0
        print('psql: error: FATAL:  password authentication failed for user "planka"', file=sys.stderr)
        return 2
    sql = sys.stdin.read()
    m = re.search(r"ALTER ROLE \"planka\" PASSWORD '(SCRAM-SHA-256[^']+)'", sql)
    if not m:
        return 3
    wr(BOX / "pg" / "credential", m.group(1))
    return 0


def hostname():
    print("172.20.0.5" if ARGS[:1] == ["-i"] else "fakebox")
    return 0


def sha256sum():
    print(hashlib.sha256(sys.stdin.buffer.read()).hexdigest() + "  -")
    return 0


def stat():
    print(int(os.stat(ARGS[-1]).st_mtime))
    return 0


TABLE = {"sops": sops, "git": git, "ssh": ssh, "systemctl": systemctl, "vps-release": vps_release,
         "vps-notify": vps_notify, "docker": docker, "restic": restic, "curl": curl, "ntfy": ntfy,
         "psql": psql, "hostname": hostname, "sha256sum": sha256sum, "stat": stat}

if __name__ == "__main__":
    if NAME == "fake.py" and ARGS[:1] == ["deploy"]:
        deploy()
        sys.exit(0)
    sys.exit(TABLE[NAME]() or 0)
