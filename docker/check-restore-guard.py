#!/usr/bin/env python3
"""check-restore-guard.py -- refuse a gateway whose restore guard has no volume.

The sign-in gateway detects a restore of its database by comparing a
generation kept in the database with one kept in RESTORE_GUARD_DIR, a second
volume that the backups leave out (scaffold docs/09, "The gateway after a
restore"). The guard only works on a volume of its own that outlives the
container:

  - without a mount there, the gateway falls back to -after-restore alone;
  - on an anonymous volume or a tmpfs, every recreate empties the guard, so
    every deploy would look like a rebuild and sign everyone out;
  - on a bind mount, the backups and the log export cannot tell the guard
    apart from other files;
  - a guard volume whose name does not end in _guard would be backed up,
    because the backup role leaves out /var/lib/docker/volumes/*_guard.

So every service that sets RESTORE_GUARD_DIR must mount, at exactly that
directory, a named volume declared in the same file whose name ends in
_guard, writable, and must run with read_only: true, so that nothing else in
the container's own layer can stand in for it. The variable belongs in the
compose file, where this check can see it, and never in the app's secrets.

    python3 scaffold/docker/check-restore-guard.py [SERVER_ROOT]

render-caddy-routes.sh runs it before it writes anything, so the renderer,
the drift check in CI and check-server-files.sh all refuse such a server.
Exit status: 0 when every guard is sound, 1 when one is not.

The parser reads the compose subset the server repos use (block style; list
or map environment; short or long volume syntax). It needs no PyYAML.
"""
import re
import sys
from pathlib import Path

GUARD_VAR = "RESTORE_GUARD_DIR"


def strip_comment(line):
    quote = None
    for i, ch in enumerate(line):
        if quote:
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[:i]
    return line


def unquote(value):
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    return value


def parse(text):
    """Return (top-level volume names, {service: facts})."""
    lines = []
    for raw in text.splitlines():
        line = strip_comment(raw).rstrip()
        if line.strip():
            lines.append((len(line) - len(line.lstrip(" ")), line.strip()))

    volumes, services = set(), {}
    i = 0
    while i < len(lines):
        indent, body = lines[i]
        if indent != 0:
            i += 1
            continue
        key = body.split(":", 1)[0].strip()
        j = i + 1
        block = []
        while j < len(lines) and lines[j][0] > 0:
            block.append(lines[j])
            j += 1
        if key == "volumes" and block:
            first = block[0][0]
            for ind, b in block:
                m = re.fullmatch(r"([A-Za-z0-9_.-]+|\"[^\"]+\"|'[^']+')\s*:.*", b)
                if ind == first and m:
                    volumes.add(unquote(m.group(1)))
        elif key == "services" and block:
            parse_services(block, services)
        i = j
    return volumes, services


def parse_services(block, services):
    first = block[0][0]
    k = 0
    while k < len(block):
        ind, b = block[k]
        if ind != first:
            k += 1
            continue
        name = unquote(b.split(":", 1)[0])
        k += 1
        body = []
        while k < len(block) and block[k][0] > first:
            body.append(block[k])
            k += 1
        services[name] = service_facts(body)


def service_facts(body):
    facts = {"env": {}, "mounts": [], "tmpfs": [], "read_only": None}
    if not body:
        return facts
    key_indent = body[0][0]
    k = 0
    while k < len(body):
        ind, b = body[k]
        if ind != key_indent:
            k += 1
            continue
        key, _, rest = b.partition(":")
        key, rest = key.strip(), rest.strip()
        k += 1
        sub = []
        while k < len(body) and body[k][0] > key_indent:
            sub.append(body[k])
            k += 1
        if key == "environment":
            read_environment(sub, facts["env"])
        elif key == "volumes":
            facts["mounts"] = read_mounts(sub)
        elif key == "tmpfs":
            if rest:
                facts["tmpfs"] = [unquote(x) for x in rest.strip("[]").split(",") if x.strip()]
            else:
                facts["tmpfs"] = [unquote(s[2:]) for _i, s in sub if s.startswith("- ")]
        elif key == "read_only":
            facts["read_only"] = unquote(rest).lower()
    return facts


def read_environment(sub, env):
    for _ind, b in sub:
        if b.startswith("- "):
            item = unquote(b[2:])
            name, eq, value = item.partition("=")
            env[name.strip()] = value if eq else None
        else:
            name, colon, value = b.partition(":")
            if colon:
                env[unquote(name)] = unquote(value)


def read_mounts(sub):
    """Each mount as {"type", "source", "target", "read_only"}."""
    mounts, current = [], None
    item_indent = None
    for ind, b in sub:
        if b.startswith("- "):
            if item_indent is None:
                item_indent = ind
            if ind != item_indent:
                continue
            item = unquote(b[2:])
            m = re.fullmatch(r"(type|source|target|read_only)\s*:\s*(.*)", item)
            if m:
                current = {"long": True, m.group(1): unquote(m.group(2))}
                mounts.append(current)
            else:
                current = None
                mounts.append(short_mount(item))
        elif current is not None:
            m = re.fullmatch(r"(type|source|target|read_only)\s*:\s*(.*)", b)
            if m:
                current[m.group(1)] = unquote(m.group(2))
    out = []
    for mt in mounts:
        if mt.get("long"):
            src = mt.get("source", "")
            kind = mt.get("type", "volume")
            out.append({"type": kind, "source": src, "target": mt.get("target", ""),
                        "read_only": str(mt.get("read_only", "false")).lower() == "true"})
        else:
            out.append(mt)
    return out


def short_mount(item):
    parts = item.split(":")
    if len(parts) == 1:
        return {"type": "anonymous", "source": "", "target": parts[0], "read_only": False}
    source, target = parts[0], parts[1]
    mode = parts[2] if len(parts) > 2 else ""
    kind = "bind" if source.startswith((".", "/", "~", "$")) else "volume"
    return {"type": kind, "source": source, "target": target,
            "read_only": "ro" in mode.split(",")}


def enabled_compose_files(root):
    top = root / "docker-compose.yml"
    files = []
    if top.is_file():
        for raw in top.read_text().splitlines():
            m = re.match(r"\s*-\s*(?:path:\s*)?['\"]?(apps/[^/'\"\s]+/docker-compose\.ya?ml)", strip_comment(raw))
            if m and (root / m.group(1)).is_file():
                files.append(m.group(1))
    return files


def norm(path):
    return path.rstrip("/") or "/"


def check_file(root, rel, problems):
    app = rel.split("/")[1]
    declared, services = parse((root / rel).read_text())
    secret = root / "secrets" / "apps" / app / ".env.sops"
    if secret.is_file() and re.search(rf"^\s*(export\s+)?{GUARD_VAR}\s*[=:]", secret.read_text(errors="replace"), re.M):
        problems.append(f"secrets/apps/{app}/.env.sops sets {GUARD_VAR}, where no check can see the volume it needs. Set it in {rel} only, beside the volume it names, and remove it from the secrets.")
    for svc, f in sorted(services.items()):
        if GUARD_VAR not in f["env"]:
            continue
        where = f"{rel}: service {svc}"
        guard = unquote(f["env"][GUARD_VAR] or "")
        if not guard.startswith("/"):
            problems.append(f"{where} sets {GUARD_VAR} to '{guard}', which is not an absolute path in the container. Set {GUARD_VAR}=/guard and mount the guard volume there.")
            continue
        guard = norm(guard)
        if f["read_only"] != "true":
            problems.append(f"{where} sets {GUARD_VAR} but does not run with read_only: true. Add read_only: true, so that only the guard volume can hold the guard.")
        if any(norm(unquote(t.split(":")[0])) == guard for t in f["tmpfs"]):
            problems.append(f"{where} lists {guard} under tmpfs, which every recreate empties, so every deploy would sign everyone out. Mount a named volume there instead.")
        at = [m for m in f["mounts"] if norm(m["target"]) == guard]
        if not at:
            problems.append(f"{where} sets {GUARD_VAR}={guard} but mounts no volume there, so the gateway can detect a restore only by -after-restore. Mount the guard volume: '- {svc.replace('-', '_')}_guard:{guard}' under the service's volumes, and declare it under the file's top-level volumes.")
            continue
        for m in at:
            if m["type"] == "anonymous":
                problems.append(f"{where} mounts an anonymous volume at {guard}, which every recreate replaces, so every deploy would sign everyone out. Mount a named volume ending in _guard.")
            elif m["type"] != "volume":
                problems.append(f"{where} mounts a {m['type']} at {guard}. The guard must be a named volume ending in _guard, which the backups leave out and the log export can find.")
            else:
                if m["source"] not in declared:
                    problems.append(f"{where} mounts the volume {m['source']} at {guard}, which the file does not declare under its top-level volumes.")
                if not m["source"].endswith("_guard"):
                    problems.append(f"{where} mounts the volume {m['source']} at {guard}. A guard volume's name must end in _guard, because the backups leave out only volumes named so.")
                if m["read_only"]:
                    problems.append(f"{where} mounts {guard} read-only. The gateway writes its guard there.")


def main(argv):
    root = Path(argv[0] if argv else ".").resolve()
    problems = []
    for rel in enabled_compose_files(root):
        check_file(root, rel, problems)
    for p in problems:
        print(f"check-restore-guard: {p}", file=sys.stderr)
    if problems:
        print(f"check-restore-guard: {len(problems)} problem(s). See scaffold/docs/07-auth.md, \"The restore guard\".", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
