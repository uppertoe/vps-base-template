#!/usr/bin/env python3
"""rotate.py -- rotate a server's machine-made credentials (docs/credential-rotation.md).

Run through the server repo's shim, on the laptop that holds the owner's age
key and the commit-signing key:

    bash scripts/rotate.sh                  resume any rotation left part-way,
                                            then rotate everything due
    bash scripts/rotate.sh <name>...        rotate these now
    bash scripts/rotate.sh --due            rotate everything due (no resume)
    bash scripts/rotate.sh --suspect <name> rotate now, marked as a suspected
                                            exposure
    bash scripts/rotate.sh --all            rotate every automatic credential
    bash scripts/rotate.sh --list           show the catalogue and what is due
    bash scripts/rotate.sh --abandon <name> give up a rotation whose deploy was
                                            rolled back, once main holds the old
                                            value again

The catalogue is rotation.yaml at the root of the server repo. For each
credential the command generates the new value, brings it into effect beside
the old one where the method allows, writes it into every SOPS file that
carries it, makes one signed commit, pushes it with [skip ci], starts the
deploy on the box, verifies, retires the old value, records the date and
reports by ntfy. Each step is decided by what can be observed (the SOPS files,
git, the box), so a run that stops part-way is finished by running the command
again. The new and old values are kept meanwhile in an encrypted file under
.git/rotation-pending/, never in plaintext.

No value is printed, written to disk in plaintext or placed in an argument
list: values reach sops, ssh and the box on stdin.

    rotate.py --due-report <catalogue>      the box's monthly reminder: print
                                            the names that are due, nothing else
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    sys.exit("rotate: PyYAML is not installed (pip install pyyaml)")

HELPER = "/opt/deploy/scaffold/scripts/host/rotate-box.sh"
METHODS = ("shared-secret", "restic-password", "ntfy-password", "ntfy-token", "postgres-password")
CLASSES = ("A", "B", "C")
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
SVC_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]*$")
KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
PG_NAME_RE = re.compile(r"^[a-z_][a-z0-9_]*$")
# The settings files rotation may write. The site play's host variables need
# a site play to take effect, and the recovery set is never rendered, so
# neither is rotated by this command.
VALUE_FILE_RE = re.compile(
    r"^secrets/(\.env\.sops|apps/[a-z0-9][a-z0-9-]*/\.env\.sops|"
    r"backup/services/[a-z0-9][a-z0-9_.-]*\.env\.sops|backup/config\.env\.sops)$")
OURS_RE = re.compile(r"^(Rotate|Record rotation of) [a-z0-9-]+")
QUIET_STATES = ("inactive", "failed", "unknown", "")
DEPLOY_TIMEOUT = int(os.environ.get("ROTATE_DEPLOY_TIMEOUT", "1800"))
POLL = float(os.environ.get("ROTATE_POLL_SECONDS", "10"))


class Stop(Exception):
    """A deliberate stop: the message says what is and is not in effect."""


def say(msg: str) -> None:
    print(f"rotate: {msg}", flush=True)


def today() -> dt.date:
    fixed = os.environ.get("ROTATE_TODAY")
    return dt.date.fromisoformat(fixed) if fixed else dt.date.today()


# --------------------------------------------------------------------------
# The catalogue
# --------------------------------------------------------------------------

def cadence_days(cadence: str) -> int | None:
    if cadence == "quarterly":
        return 91
    if cadence == "suspicion":
        return None
    m = re.fullmatch(r"(\d{1,4})d", cadence)
    if m and int(m.group(1)) > 0:
        return int(m.group(1))
    raise ValueError(f"cadence '{cadence}' is not quarterly, suspicion or <days>d")


class Entry:
    def __init__(self, raw: dict, index: int):
        where = f"rotation.yaml entry {index + 1}"
        if not isinstance(raw, dict):
            raise ValueError(f"{where} is not a mapping")
        known = {"name", "class", "method", "cadence", "last_rotated", "values", "verify",
                 "params", "automatic", "note"}
        extra = set(raw) - known
        if extra:
            raise ValueError(f"{where} has unknown fields: {', '.join(sorted(extra))}")
        self.name = str(raw.get("name", ""))
        if not NAME_RE.match(self.name):
            raise ValueError(f"{where}: name '{self.name}' must be lower case, digits and hyphens")
        where = f"rotation.yaml '{self.name}'"
        self.klass = str(raw.get("class", ""))
        if self.klass not in CLASSES:
            raise ValueError(f"{where}: class must be one of {', '.join(CLASSES)}")
        self.method = str(raw.get("method", ""))
        self.automatic = raw.get("automatic", True)
        if not isinstance(self.automatic, bool):
            raise ValueError(f"{where}: automatic must be true or false")
        self.cadence = str(raw.get("cadence", ""))
        try:
            self.period = cadence_days(self.cadence)
        except ValueError as e:
            raise ValueError(f"{where}: {e}") from None
        if "last_rotated" not in raw:
            raise ValueError(f"{where}: last_rotated is required (a date, or never)")
        lr = raw["last_rotated"]
        if lr in (None, "never"):
            self.last = None
        elif isinstance(lr, dt.date):
            self.last = lr
        else:
            try:
                self.last = dt.date.fromisoformat(str(lr))
            except ValueError:
                raise ValueError(f"{where}: last_rotated '{lr}' is not a date (YYYY-MM-DD) or never") from None
        self.params = raw.get("params") or {}
        if not isinstance(self.params, dict):
            raise ValueError(f"{where}: params must be a mapping")
        self.values: list[tuple[str, str]] = []
        for v in raw.get("values") or []:
            parts = str(v).split()
            if len(parts) != 2 or not VALUE_FILE_RE.match(parts[0]) or not KEY_RE.match(parts[1]):
                raise ValueError(f"{where}: value '{v}' must be '<settings file> <KEY>', and the file one "
                                 "of secrets/.env.sops, secrets/apps/<app>/.env.sops, "
                                 "secrets/backup/services/<service>.env.sops or secrets/backup/config.env.sops")
            self.values.append((parts[0], parts[1]))
        self.verify: list[tuple[str, ...]] = []
        for v in raw.get("verify") or []:
            parts = tuple(str(v).split())
            if len(parts) == 3 and parts[0] == "container" and SVC_RE.match(parts[1]) and KEY_RE.match(parts[2]):
                self.verify.append(parts)
            else:
                raise ValueError(f"{where}: verify '{v}' must be 'container <service> <KEY>'")
        if not self.automatic or self.klass != "A":
            return  # listed for the record and the reminder; never rotated here
        if self.method not in METHODS:
            raise ValueError(f"{where}: method must be one of {', '.join(METHODS)}")
        if not self.values:
            raise ValueError(f"{where}: values lists no settings file")
        self._check_method(where)

    def p(self, key: str, default=None):
        v = self.params.get(key, default)
        return default if v is None else v

    def _check_method(self, where: str) -> None:
        m = self.method
        if m == "shared-secret":
            n = self.p("bytes", 32)
            if not isinstance(n, int) or not 16 <= n <= 64:
                raise ValueError(f"{where}: params.bytes must be a whole number from 16 to 64")
            if not self.verify:
                raise ValueError(f"{where}: a shared-secret needs at least one 'container <service> <KEY>' "
                                 "check, which is what proves the new value reached the app")
        elif m == "restic-password":
            svc = self.p("service")
            if not isinstance(svc, str) or not SVC_RE.match(svc):
                raise ValueError(f"{where}: params.service must name the backup service")
            want = (f"secrets/backup/services/{svc}.env.sops", "RESTIC_PASSWORD")
            if self.values != [want]:
                raise ValueError(f"{where}: a restic password lives in one place: values must be ['{want[0]} {want[1]}']")
            if not isinstance(self.p("retire_after_backup", True), bool):
                raise ValueError(f"{where}: params.retire_after_backup must be true or false")
        elif m in ("ntfy-password", "ntfy-token"):
            for k, default in (("service", "ntfy"), ("user", None)):
                v = self.p(k, default)
                if not isinstance(v, str) or not SVC_RE.match(v):
                    raise ValueError(f"{where}: params.{k} must name the ntfy {'service' if k == 'service' else 'user'}")
            if m == "ntfy-token" and not self.verify:
                raise ValueError(f"{where}: an ntfy token needs a 'container <service> <KEY>' check for the app that uses it")
        elif m == "postgres-password":
            if not isinstance(self.p("service"), str) or not SVC_RE.match(self.p("service")):
                raise ValueError(f"{where}: params.service must name the database service")
            for k in ("role", "database"):
                if not isinstance(self.p(k), str) or not PG_NAME_RE.match(self.p(k)):
                    raise ValueError(f"{where}: params.{k} must be a plain Postgres name")
            if not isinstance(self.p("app"), str) or not NAME_RE.match(self.p("app")):
                raise ValueError(f"{where}: params.app must name the app whose deploy.sh runs pg-password-sync.sh")

    def rotatable(self) -> bool:
        return self.automatic and self.klass == "A"

    def due(self, on: dt.date) -> bool:
        if not self.rotatable() or self.period is None:
            return False
        return self.last is None or (on - self.last).days >= self.period


def load_catalogue(path: Path) -> list[Entry]:
    if not path.is_file():
        raise ValueError(f"{path} not found (docs/credential-rotation.md describes the catalogue)")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict) or set(data) - {"credentials"}:
        raise ValueError("rotation.yaml must be a mapping with one key, credentials")
    entries = [Entry(raw, i) for i, raw in enumerate(data.get("credentials") or [])]
    names = [e.name for e in entries]
    dup = sorted({n for n in names if names.count(n) > 1})
    if dup:
        raise ValueError(f"rotation.yaml names {', '.join(dup)} more than once")
    seen: dict[tuple[str, str], str] = {}
    for e in entries:
        for loc in e.values:
            if loc in seen:
                raise ValueError(f"rotation.yaml: {loc[0]} {loc[1]} belongs to both {seen[loc]} and {e.name}")
            seen[loc] = e.name
    return entries


def record_in_catalogue(path: Path, name: str, on: dt.date) -> None:
    """Set last_rotated for one entry, keeping the file's comments and layout."""
    lines = path.read_text(encoding="utf-8").split("\n")
    start = None
    for i, line in enumerate(lines):
        if re.match(rf"^\s*-\s+name:\s*['\"]?{re.escape(name)}['\"]?\s*(#.*)?$", line):
            start = i
            break
    if start is None:
        raise Stop(f"could not find the entry {name} in rotation.yaml to record the date")
    item_indent = len(lines[start]) - len(lines[start].lstrip())
    done = False
    for j in range(start + 1, len(lines)):
        stripped = lines[j].lstrip()
        indent = len(lines[j]) - len(stripped)
        if stripped and not stripped.startswith("#") and indent <= item_indent:
            break
        m = re.match(r"^(\s*)last_rotated:\s*[^#]*?(\s*#.*)?$", lines[j])
        if m:
            lines[j] = f"{m.group(1)}last_rotated: {on.isoformat()}{m.group(2) or ''}"
            done = True
            break
    if not done:
        raise Stop(f"the entry {name} in rotation.yaml has no last_rotated line to update")
    path.write_text("\n".join(lines), encoding="utf-8")
    check = {e.name: e for e in load_catalogue(path)}
    if check[name].last != on:
        raise Stop(f"recording the date for {name} in rotation.yaml did not take")


# --------------------------------------------------------------------------
# Local commands: git and sops. Values only ever travel on stdin.
# --------------------------------------------------------------------------

def run(cmd: list[str], *, stdin: str | None = None, check: bool = True, quiet_err: bool = False,
        cwd: Path | None = None) -> subprocess.CompletedProcess:
    p = subprocess.run(cmd, input=stdin, text=True, capture_output=True, cwd=cwd)
    if check and p.returncode != 0:
        err = "" if quiet_err else (p.stderr.strip().splitlines() or [""])[-1]
        raise Stop(f"{cmd[0]} {cmd[1] if len(cmd) > 1 else ''} failed ({p.returncode}){': ' + err if err else ''}")
    return p


class Repo:
    def __init__(self, root: Path):
        self.root = root
        gitdir = run(["git", "-C", str(root), "rev-parse", "--absolute-git-dir"]).stdout.strip()
        self.pending_dir = Path(gitdir) / "rotation-pending"

    def git(self, *args: str, check: bool = True, stdin: str | None = None) -> str:
        return run(["git", "-C", str(self.root), *args], check=check, stdin=stdin).stdout.strip()

    # -- sops --------------------------------------------------------------
    def read(self, file: str) -> dict[str, str]:
        """Decrypt one dotenv settings file into memory."""
        p = run(["sops", "--decrypt", "--input-type", "dotenv", "--output-type", "dotenv", file],
                check=False, cwd=self.root)
        if p.returncode != 0:
            # sops quotes the offending line of a malformed file: never shown.
            raise Stop(f"could not decrypt {file} with your key; nothing changed")
        out: dict[str, str] = {}
        for line in p.stdout.split("\n"):
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k] = v
        return out

    def write(self, file: str, key: str, value: str) -> None:
        """sops set, the value on stdin (JSON-encoded, as --value-stdin reads it)."""
        p = run(["sops", "set", "--idempotent", "--value-stdin", "--input-type", "dotenv",
                 "--output-type", "dotenv", file, f'["{key}"]'],
                stdin=json.dumps(value), check=False, cwd=self.root)
        if p.returncode != 0:
            raise Stop(f"sops could not write {key} into {file}; that file is unchanged")

    # -- the pending store --------------------------------------------------
    def pending_path(self, name: str) -> Path:
        return self.pending_dir / f"{name}.env.sops"

    def load_pending(self, name: str) -> dict[str, str] | None:
        path = self.pending_path(name)
        if not path.exists():
            return None
        p = run(["sops", "--decrypt", "--input-type", "dotenv", "--output-type", "dotenv", str(path)],
                check=False, cwd=self.root)
        if p.returncode != 0:
            raise Stop(f"could not decrypt the rotation in progress for {name} ({path}); nothing changed")
        out = dict(line.split("=", 1) for line in p.stdout.split("\n") if "=" in line and not line.startswith("#"))
        if not out.get("NEW"):
            raise Stop(f"the rotation in progress for {name} ({path}) holds no new value")
        return out

    def save_pending(self, name: str, values: dict[str, str]) -> None:
        """Encrypted to the recipients .sops.yaml gives secrets/recovery.sops
        (the owner and recovery keys), never written in plaintext."""
        self.pending_dir.mkdir(mode=0o700, exist_ok=True)
        body = "".join(f"{k}={v}\n" for k, v in values.items())
        p = run(["sops", "--encrypt", "--input-type", "dotenv", "--output-type", "dotenv",
                 "--filename-override", "secrets/recovery.sops", "/dev/stdin"],
                stdin=body, check=False, cwd=self.root)
        if p.returncode != 0 or not p.stdout:
            raise Stop(f"could not encrypt the new value for {name}; nothing changed")
        tmp = self.pending_path(name).with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(p.stdout)
        os.replace(tmp, self.pending_path(name))

    def drop_pending(self, name: str) -> None:
        self.pending_path(name).unlink(missing_ok=True)

    def pending_names(self) -> list[str]:
        if not self.pending_dir.is_dir():
            return []
        return sorted(p.name[: -len(".env.sops")] for p in self.pending_dir.glob("*.env.sops"))

    # -- git ---------------------------------------------------------------
    def dirty(self) -> list[str]:
        out = self.git("status", "--porcelain", "--untracked-files=no")
        return [line[3:] for line in out.split("\n") if line.strip()]

    def head(self) -> str:
        return self.git("rev-parse", "HEAD")

    def is_ancestor(self, a: str, b: str) -> bool:
        return run(["git", "-C", str(self.root), "merge-base", "--is-ancestor", a, b], check=False).returncode == 0

    def known(self, commit: str) -> bool:
        return run(["git", "-C", str(self.root), "cat-file", "-e", f"{commit}^{{commit}}"], check=False).returncode == 0

    def commit(self, files: list[str], message: str) -> bool:
        """One signed commit of these files, when they differ from HEAD."""
        if run(["git", "-C", str(self.root), "diff", "--quiet", "HEAD", "--", *files], check=False).returncode == 0:
            return False
        self.git("add", "--", *files)
        p = run(["git", "-C", str(self.root), "commit", "-S", "-q", "-m", message, "--", *files], check=False)
        if p.returncode != 0:
            raise Stop("git could not make the signed commit (is commit signing set up on this laptop?)")
        return True

    def subjects(self, rev_range: str) -> list[str]:
        out = self.git("log", "--format=%s", rev_range)
        return [s for s in out.split("\n") if s]

    def push(self) -> None:
        self.git("fetch", "-q", "origin", "main")
        if self.is_ancestor("HEAD", "origin/main"):
            return
        if not self.is_ancestor("origin/main", "HEAD"):
            raise Stop("main on GitHub has moved on since this run started; run `git pull --rebase` "
                       "(the rotation commits are re-signed), then run the command again")
        p = run(["git", "-C", str(self.root), "push", "-q", "origin", "HEAD:main"], check=False)
        if p.returncode != 0:
            raise Stop("git push to main failed; the commit is made here and the next run pushes it")


# --------------------------------------------------------------------------
# The box, over SSH, as the inventory's own connection.
# --------------------------------------------------------------------------

class Box:
    READ_ONLY = {"status", "container-digest", "restic-digest", "restic-try", "restic-backed-up",
                 "ntfy-check", "pg-check"}

    def __init__(self, root: Path, override: str | None):
        inv_path = root / "ansible" / "inventory.yml"
        if not inv_path.is_file():
            raise Stop("no ansible/inventory.yml in this repo (docs/05 \"Where the inventory lives\")")
        inv = yaml.safe_load(inv_path.read_text(encoding="utf-8")) or {}
        hosts = (((inv.get("all") or {}).get("children") or {}).get("servers") or {}).get("hosts") or {}
        if len(hosts) != 1:
            raise Stop("ansible/inventory.yml must name exactly one host under all.children.servers.hosts")
        self.name, hv = next(iter(hosts.items()))
        hv = hv or {}
        if not hv.get("deploy_release_tree"):
            raise Stop(f"{self.name} does not deploy from the release tree; rotation needs it for the "
                       "automatic rollback and the live-commit check (docs/15)")
        self.restricted = bool(hv.get("deploy_restricted_mode"))
        if override:
            self.ssh = ["ssh", *self.OPTS, override]
            self.via = override
        else:
            user, host = hv.get("ansible_user"), hv.get("ansible_host")
            if not user or not host:
                raise Stop("the inventory sets no ansible_user and ansible_host to connect with")
            if self.restricted and user != "admin":
                raise Stop("this server is in restricted mode, so rotation connects as admin; the inventory's "
                           f"ansible_user is {user}. Pass --ssh <admin alias>.")
            key = hv.get("ansible_ssh_private_key_file")
            self.ssh = ["ssh", *self.OPTS]
            if key:
                self.ssh += ["-i", os.path.expanduser(str(key)), "-o", "IdentitiesOnly=yes"]
            self.ssh.append(f"{user}@{host}")
            self.via = f"{user}@{host}"

    OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=20", "-o", "ServerAliveInterval=15",
            "-o", "ServerAliveCountMax=4"]

    def call(self, op: str, *args: str, secrets_in: list[str] | None = None) -> str:
        stdin = "".join(f"{s}\n" for s in secrets_in) if secrets_in else ""
        attempts = 3 if op in self.READ_ONLY else 1
        for n in range(attempts):
            p = subprocess.run([*self.ssh, "sudo", "-n", "bash", HELPER, op, *args],
                               input=stdin, text=True, capture_output=True)
            if p.returncode == 255 and n + 1 < attempts:
                time.sleep(5)
                continue
            if p.returncode != 0:
                # The helper's messages never carry a value.
                err = (p.stderr.strip().splitlines() or ["no message"])[-1]
                raise Stop(f"on {self.name}, {op} failed: {err}")
            return p.stdout.strip()
        raise AssertionError("unreachable")

    def status(self) -> dict[str, str]:
        out = self.call("status")
        return dict(line.split("=", 1) for line in out.split("\n") if "=" in line)

    def digest(self, op: str, *args: str) -> tuple[str, str]:
        salt = secrets.token_hex(16)
        return salt, self.call(op, *args, salt)


def salted(salt: str, value: str) -> str:
    return hashlib.sha256((salt + value).encode()).hexdigest()


# --------------------------------------------------------------------------
# One rotation
# --------------------------------------------------------------------------

class Rotation:
    def __init__(self, entry: Entry, repo: Repo, box: Box, catalogue: Path, suspect: bool):
        self.e, self.repo, self.box, self.catalogue, self.suspect = entry, repo, box, catalogue, suspect
        self.stage = "start"

    def note(self, msg: str) -> None:
        say(f"{self.e.name}: {msg}")

    # The values the SOPS files hold now, one per place.
    def current(self) -> dict[tuple[str, str], str]:
        out = {}
        by_file: dict[str, dict[str, str]] = {}
        for file, key in self.e.values:
            if file not in by_file:
                if not (self.repo.root / file).is_file():
                    raise Stop(f"{file} does not exist; the catalogue entry {self.e.name} names it")
                by_file[file] = self.repo.read(file)
            if key not in by_file[file]:
                raise Stop(f"{file} has no {key}; rotation replaces a value, it never adds one")
            out[(file, key)] = by_file[file][key]
        return out

    def run(self) -> str:
        e = self.e
        if e.method == "postgres-password":
            hook = self.repo.root / "apps" / e.p("app") / "deploy.sh"
            if not hook.is_file() or "pg-password-sync.sh" not in hook.read_text(encoding="utf-8"):
                raise Stop(f"apps/{e.p('app')}/deploy.sh does not run scaffold/docker/pg-password-sync.sh, so "
                           "nothing would give the database the new password; add the hook first (docs/credential-rotation.md)")
        cur = self.current()
        pend = self.repo.load_pending(e.name)
        if pend:
            new, old = pend["NEW"], pend.get("OLD", "")
            stray = {v for v in cur.values() if v not in (new, old)}
            if stray:
                raise Stop(f"a value of {e.name} was changed outside this rotation since it began; "
                           f"check the SOPS files, then run --abandon {e.name} if the change was deliberate")
            self.note("resuming the rotation in progress")
        else:
            olds = set(cur.values())
            if len(olds) != 1:
                raise Stop(f"the places listed for {e.name} hold different values today; "
                           "make them agree before rotating")
            old = olds.pop()
            if e.method == "ntfy-token":
                # ntfy mints its own tokens; the new one is saved at once.
                self.stage = "prepare"
                new = self.box.call("ntfy-token-add", e.p("service", "ntfy"), e.p("user"),
                                    f"rotated-{today():%Y%m%d}")
                if not re.fullmatch(r"tk_[A-Za-z0-9]{29}", new):
                    raise Stop("ntfy returned something that is not a token; nothing changed")
            else:
                new = secrets.token_hex(e.p("bytes", 32))
            self.repo.save_pending(e.name, {"NEW": new, "OLD": old, "STARTED": today().isoformat()})
            self.note("new value generated and kept encrypted in .git/rotation-pending/")

        # 1. Bring the new value into effect beside the old one.
        self.stage = "prepare"
        if e.method == "restic-password":
            svc = e.p("service")
            if self.box.call("restic-try", svc, secrets_in=[new]).startswith("opens"):
                self.note("the repository already accepts the new password")
            else:
                opener = old if self.box.call("restic-try", svc, secrets_in=[old]).startswith("opens") else None
                if opener is None:
                    raise Stop(f"neither the old nor the new password opens the {svc} repository; nothing changed")
                self.box.call("restic-add", svc, secrets_in=[opener, new])
                self.note("the repository now accepts both passwords")

        # 2. Write it into every settings file that carries it.
        self.stage = "write"
        files = sorted({f for f, _ in e.values})
        for (file, key), value in self.current().items():
            if value != new:
                self.repo.write(file, key, new)
        if any(v != new for v in self.current().values()):
            raise Stop("the settings files do not all hold the new value after writing")

        # 3. One signed commit per credential.
        self.stage = "commit"
        reason = " (suspected exposure)" if self.suspect else ""
        if self.repo.commit(files, f"Rotate {e.name}{reason} [skip ci]\n\n"
                                   f"Method {e.method}, by scaffold/scripts/server/rotate.py (docs/credential-rotation.md)."):
            self.note("committed")
        target = self.repo.git("log", "-1", "--format=%H", "--", *files)

        # 4. Push, with [skip ci] in the message.
        self.stage = "push"
        self.repo.push()

        # 5. Deploy, started by hand on the box.
        self.stage = "deploy"
        self.deploy(target)

        # 6. Apply what only takes effect after the deploy, then verify.
        self.stage = "apply"
        if e.method == "ntfy-password":
            svc, user = e.p("service", "ntfy"), e.p("user")
            if self.box.call("ntfy-check", svc, user, "password", secrets_in=[new]) != "accepted":
                self.box.call("ntfy-password", svc, user, secrets_in=[new])
                self.note(f"ntfy now accepts the new password for {user}")
        self.stage = "verify"
        self.verify(new)
        self.note("verified on the box")

        # 7. Retire the old value.
        self.stage = "retire"
        deferred = self.retire(new, old)
        if deferred:
            return deferred

        # 8. Record the date.
        self.stage = "record"
        record_in_catalogue(self.catalogue, e.name, today())
        self.repo.commit(["rotation.yaml"], f"Record rotation of {e.name} [skip ci]")
        self.repo.push()
        self.repo.drop_pending(e.name)
        return "rotated"

    def deploy(self, target: str) -> None:
        deadline = time.monotonic() + DEPLOY_TIMEOUT
        for _ in range(3):
            st = self.box.status()
            if self.deployed(st, target):
                self.note(f"{target[:7]} is live on {self.box.name}")
                return
            if st.get("held") == target:
                self.rolled_back(target)
            if st.get("deploy_state", "") in QUIET_STATES:
                self.box.call("deploy-start")
                self.note(f"deploy started on {self.box.name}")
            while time.monotonic() < deadline:
                time.sleep(POLL)
                st = self.box.status()
                if st.get("deploy_state", "") in QUIET_STATES:
                    break
            else:
                raise Stop(f"the deploy on {self.box.name} did not finish within {DEPLOY_TIMEOUT // 60} minutes")
            if self.deployed(st, target):
                self.note(f"{target[:7]} is live on {self.box.name}")
                return
            if st.get("held") == target:
                self.rolled_back(target)
        raise Stop(f"{self.box.name} has not deployed {target[:7]} (its last deploy result: "
                   f"{self.box.status().get('deploy_result', 'unknown')}); sudo journalctl -u auto-deploy.service says why")

    def deployed(self, st: dict[str, str], target: str) -> bool:
        live = st.get("live", "none")
        if live == target:
            return True
        if re.fullmatch(r"[0-9a-f]{40}", live):
            self.repo.git("fetch", "-q", "origin", "main")
            return self.repo.known(live) and self.repo.is_ancestor(target, live)
        return False

    def rolled_back(self, target: str) -> None:
        e = self.e
        if e.method == "postgres-password":
            # The rollback ran the hooks, which put the old password back; this
            # makes sure of it before stopping.
            self.box.call("pg-sync", e.p("service"), e.p("role"), e.p("database"))
        self.stage = "rolled back"
        raise Stop(f"the deploy of {target[:7]} failed its probes and the box rolled back to the previous "
                   f"release, which uses the old value. To give up this rotation, run `git revert {target[:7]}` "
                   f"signed, push, then `bash scripts/rotate.sh --abandon {e.name}`")

    def verify(self, new: str) -> None:
        e = self.e
        for _, svc, key in e.verify:
            salt, got = self.box.digest("container-digest", svc, key)
            if got != salted(salt, new):
                raise Stop(f"the running {svc} container does not hold the new {key}")
        if e.method == "restic-password":
            svc = e.p("service")
            salt, got = self.box.digest("restic-digest", svc)
            if got != salted(salt, new):
                raise Stop(f"/etc/restic/services/{svc}.env does not hold the new password")
            if not self.box.call("restic-try", svc, secrets_in=[new]).startswith("opens"):
                raise Stop(f"the new password does not open the {svc} repository")
        elif e.method in ("ntfy-password", "ntfy-token"):
            mode = "password" if e.method == "ntfy-password" else "token"
            if self.box.call("ntfy-check", e.p("service", "ntfy"), e.p("user"), mode, secrets_in=[new]) != "accepted":
                raise Stop(f"ntfy does not accept the new {mode} for {e.p('user')}")
        elif e.method == "postgres-password":
            got = self.box.call("pg-check", e.p("service"), e.p("role"), e.p("database"), secrets_in=[new])
            if got == "refused":
                raise Stop(f"{e.p('service')} refuses the new password for {e.p('role')}")
            if got != "accepted":
                self.note("the database could not be asked over the network; the deploy's health checks passed")

    def retire(self, new: str, old: str) -> str | None:
        e = self.e
        if e.method == "restic-password":
            svc = e.p("service")
            if e.p("retire_after_backup", True) and self.box.call("restic-backed-up", svc) != "yes":
                self.note("the old key stays until a backup has succeeded with the new password; "
                          "run the command again after the next hourly backup")
                return "waiting for a backup"
            if old and old != new:
                self.box.call("restic-remove", svc, secrets_in=[new, old])
                self.note("the old restic key is removed")
        elif e.method == "ntfy-token":
            if old and old != new and re.fullmatch(r"tk_[A-Za-z0-9]{29}", old):
                self.box.call("ntfy-token-revoke", e.p("service", "ntfy"), e.p("user"), secrets_in=[old])
                self.note("the old ntfy token is revoked")
        return None

    def state_sentence(self) -> str:
        """What is and is not in effect, for the failure report."""
        s = self.stage
        if s in ("start", "prepare", "write", "commit", "push"):
            extra = " The repository also accepts the new password." if (
                self.e.method == "restic-password" and s in ("write", "commit", "push")) else ""
            return f"The old value is still the one in use on {self.box.name}.{extra}"
        if s == "deploy":
            return f"The new value is in main; {self.box.name} has not finished deploying it."
        if s == "rolled back":
            return f"The old value is in use again on {self.box.name}."
        if s in ("apply", "verify"):
            return f"The new value is deployed on {self.box.name} but not yet confirmed in use; the old value has not been retired."
        if s == "retire":
            return "The new value is in use; the old value may still be valid."
        return "The new value is in use and the old one is retired; only the date is unrecorded."


def abandon(entry: Entry, repo: Repo, box: Box) -> None:
    pend = repo.load_pending(entry.name)
    if not pend:
        raise Stop(f"there is no rotation in progress for {entry.name}")
    rot = Rotation(entry, repo, box, Path(), False)
    vals = set(rot.current().values())
    if vals != {pend.get("OLD")}:
        raise Stop(f"main does not hold the old value of {entry.name} everywhere yet; revert the rotation "
                   "commit (signed), push, and let the box deploy it first")
    if entry.method == "restic-password" and box.call("restic-try", entry.p("service"), secrets_in=[pend["NEW"]]).startswith("opens"):
        box.call("restic-remove", entry.p("service"), secrets_in=[pend["OLD"], pend["NEW"]])
        say(f"{entry.name}: the unused new restic key is removed")
    if entry.method == "ntfy-token":
        box.call("ntfy-token-revoke", entry.p("service", "ntfy"), entry.p("user"), secrets_in=[pend["NEW"]])
        say(f"{entry.name}: the unused new ntfy token is revoked")
    repo.drop_pending(entry.name)
    say(f"{entry.name}: the rotation is abandoned; the old value stays in use")


# --------------------------------------------------------------------------
# Before anything: a clean, current repo and a box that has deployed main.
# --------------------------------------------------------------------------

def preflight(repo: Repo, box: Box, entries: dict[str, Entry]) -> None:
    for tool in ("git", "sops", "ssh"):
        if run(["sh", "-c", f"command -v {tool}"], check=False).returncode != 0:
            raise Stop(f"{tool} is not installed")
    if repo.git("rev-parse", "--abbrev-ref", "HEAD") != "main":
        raise Stop("check out main first; rotation commits go to main")
    pending = set(repo.pending_names())
    allowed = {f for n in pending if n in entries for f, _ in entries[n].values}
    if pending:
        allowed.add("rotation.yaml")  # a date recorded but not yet committed
    stray = [f for f in repo.dirty() if f not in allowed]
    if stray:
        raise Stop(f"the working tree has changes ({', '.join(stray[:5])}); commit or stash them first")
    repo.git("fetch", "-q", "origin", "main")
    if repo.is_ancestor("HEAD", "origin/main"):
        if repo.head() != repo.git("rev-parse", "origin/main"):
            repo.git("merge", "-q", "--ff-only", "origin/main")
    elif not repo.is_ancestor("origin/main", "HEAD"):
        raise Stop("main here and main on GitHub have diverged; reconcile them first")
    else:
        ahead = repo.subjects("origin/main..HEAD")
        if any(not OURS_RE.match(s) for s in ahead):
            raise Stop("main here has commits that are not on GitHub and are not rotation commits; push them first")
    st = box.status()
    if st.get("release_tree") != "yes":
        raise Stop(f"{box.name} has no release link at /opt/deploy; rotation needs the release tree (docs/15)")
    if st.get("deploy_state", "") not in QUIET_STATES:
        say(f"a deploy is running on {box.name}; waiting for it")
        deadline = time.monotonic() + DEPLOY_TIMEOUT
        while st.get("deploy_state", "") not in QUIET_STATES and time.monotonic() < deadline:
            time.sleep(POLL)
            st = box.status()
    live = st.get("live", "none")
    if not re.fullmatch(r"[0-9a-f]{40}", live) or not repo.known(live):
        raise Stop(f"{box.name} reports no live commit this repo knows ({live[:12]})")
    behind = repo.subjects(f"{live}..origin/main")
    if any(not OURS_RE.match(s) for s in behind):
        raise Stop(f"{box.name} has not deployed main yet; let it deploy (or find out why it has not) before rotating")
    if st.get("deploy_result") not in ("success", "") and not behind:
        raise Stop(f"the last deploy on {box.name} ended with '{st.get('deploy_result')}'; "
                   "find out why (sudo journalctl -u auto-deploy.service) before rotating")


def main(argv: list[str]) -> int:
    args = list(argv)
    if args[:1] == ["--due-report"]:
        if len(args) != 2:
            print("usage: rotate.py --due-report <catalogue>", file=sys.stderr)
            return 2
        try:
            entries = load_catalogue(Path(args[1]))
        except (ValueError, yaml.YAMLError) as ex:
            print(f"rotate: {ex}", file=sys.stderr)
            return 1
        for e in entries:
            if e.due(today()):
                print(e.name)
        return 0

    mode, names, suspect, override = "default", [], False, os.environ.get("ROTATE_SSH_TARGET") or None
    while args:
        a = args.pop(0)
        if a in ("-h", "--help"):
            print(__doc__.split("\n\n    rotate.py --due-report")[0])
            return 0
        if a in ("--due", "--all", "--list"):
            mode = a[2:]
        elif a in ("--suspect", "--abandon"):
            if not args:
                print(f"rotate: {a} needs a credential name", file=sys.stderr)
                return 2
            mode = a[2:]
            suspect = a == "--suspect"
            names.append(args.pop(0))
        elif a == "--ssh":
            if not args:
                print("rotate: --ssh needs an SSH alias", file=sys.stderr)
                return 2
            override = args.pop(0)
        elif a.startswith("-"):
            print(f"rotate: unknown option {a} (see --help)", file=sys.stderr)
            return 2
        else:
            mode = "named" if mode in ("default", "named") else mode
            names.append(a)

    root = Path(os.environ.get("SERVER_ROOT") or Path(__file__).resolve().parents[3])
    catalogue = root / "rotation.yaml"
    try:
        entries = {e.name: e for e in load_catalogue(catalogue)}
    except (ValueError, yaml.YAMLError) as ex:
        print(f"rotate: {ex}", file=sys.stderr)
        return 1
    for n in names:
        if n not in entries:
            print(f"rotate: {n} is not in rotation.yaml", file=sys.stderr)
            return 2

    if mode == "list":
        on = today()
        for e in entries.values():
            state = "due" if e.due(on) else ("not automatic" if not e.rotatable() else "")
            print(f"{e.name:32} {e.klass} {e.method or '-':18} {e.cadence:10} "
                  f"{e.last.isoformat() if e.last else 'never':10} {state}")
        return 0

    repo = Repo(root)
    try:
        box = Box(root, override)
        if mode == "abandon":
            abandon(entries[names[0]], repo, box)
            return 0
        pending = [n for n in repo.pending_names() if n in entries]
        if mode == "default":
            todo = pending + [n for n, e in entries.items() if e.due(today()) and n not in pending]
        elif mode == "due":
            todo = [n for n, e in entries.items() if e.due(today())]
        elif mode == "all":
            todo = pending + [n for n, e in entries.items() if e.rotatable() and n not in pending]
        else:
            todo = names
        for n in todo:
            if not entries[n].rotatable():
                raise Stop(f"{n} is not rotated by this command (class {entries[n].klass}"
                           f"{', automatic: false' if not entries[n].automatic else ''}); docs/credential-rotation.md says how it is rotated")
        if not todo:
            say("nothing is due and nothing is in progress")
            return 0
        preflight(repo, box, entries)
    except Stop as ex:
        say(str(ex))
        return 1

    done: list[str] = []
    for n in todo:
        rot = Rotation(entries[n], repo, box, catalogue, suspect)
        try:
            outcome = rot.run()
        except Stop as ex:
            msg = f"{n}: {ex} {rot.state_sentence()}"
            say(msg)
            report(box, "Credential rotation stopped: " + n, "\n".join(
                [msg] + ([f"Finished before it: {', '.join(done)}."] if done else [])), "high")
            return 1
        done.append(f"{n} ({outcome})")
        say(f"{n}: {outcome}")
        entries = {e.name: e for e in load_catalogue(catalogue)}
    report(box, "Credentials rotated" if all(d.endswith("(rotated)") for d in done) else "Credential rotation: in progress",
           "\n".join(f"• {d}" for d in done) + "\n\nRun by bash scripts/rotate.sh from the server repo.", "default")
    return 0


def report(box: Box, title: str, body: str, priority: str) -> None:
    try:
        box.call("notify", priority, title, secrets_in=[body])
    except Stop as ex:
        say(f"the ntfy report could not be sent ({ex})")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
