#!/usr/bin/env python3
"""Flag dry-run traps: checks that a site play's --check run cannot pass.

vps-host-apply runs site-quick.yml with --check before every real run, and a
failed dry run stops the apply. In --check, Ansible skips command, shell,
script, raw and expect tasks unless they carry check_mode: false, and a
skipped task registers rc 0 with an empty stdout. An assert or fail that reads
such a result then tests nothing real: it fails on output that never came (the
2026-12-07 web-flow key check on one production server), or passes on it.

This check fails when an assert, a fail, or another task's failed_when reads a
variable registered by one of those tasks without check_mode: false, unless
the consuming task (or a block around it) names ansible_check_mode, in its
when or its message, to say what a dry run does there. The fix for a
read-only probe is check_mode: false; for a task that changes the host (and
the read-back of what it changed), guard the check with not ansible_check_mode.

The scope is what the site plays run: every role, ansible/tasks/ and the
site-*.yml playbooks. The audit and image-verify playbooks are never run with
--check.

A second trap is a systemd task that enables or starts a unit the same role
installs with copy or template. In --check the copy writes nothing, so on the
first run after a role gains a unit the unit does not exist, and the systemd
module fails with "Could not find the requested service" before the real run
can install it (2026-12-08, monitor-collector on a new server). The task needs
a guard that names ansible_check_mode; the scaffold's own is a failed_when
that forgives that one message in a dry run, so a unit already installed still
reports drift. A task that only disables or stops a unit is not linted.

A third trap is a task that needs a directory, a file or an account that an
earlier task of the same role creates. --check creates nothing, so on the
first run after a role gains one the later task fails: get_url and unarchive
need their destination directory ("Destination ... does not exist"), a
lineinfile without create, a file task that only sets a mode or owner, and a
slurp need the file, a command or shell with chdir needs the directory (it is
checked even in a dry run), and a file task needs the owner it names
(2026-12-08, the age download on one production server). The consumer needs a
guard that names ansible_check_mode: a when such as
"not (ansible_check_mode and made is changed)" over the task that creates the
path, registered, so a path that already exists is still checked and reported.
copy, template, blockinfile and lineinfile with create, and file with
state: directory, link or touch, write into a missing directory in --check
without failing and are not linted.

A stat or find runs in --check, but it sees the host before the play's
writes; that case is not linted here.

Run: python3 scripts/check-dry-run-traps.py [ROOT]
"""

import glob
import os
import re
import sys

import yaml

SKIPPED_IN_CHECK = {"command", "shell", "script", "raw", "expect"}
CHECKS = {"assert", "fail"}


class Loader(yaml.SafeLoader):
    pass


Loader.add_multi_constructor("!", lambda loader, suffix, node: None)


def module_of(task):
    for key in task:
        base = key.rsplit(".", 1)[-1]
        if key.startswith(("ansible.builtin.", "ansible.legacy.")) or "." not in key:
            if base in SKIPPED_IN_CHECK | CHECKS:
                return base
    return None


def walk(tasks, path, check_mode, context, out):
    """Yield (path, task, effective check_mode, the block context's text)."""
    for task in tasks or []:
        if not isinstance(task, dict):
            continue
        cm = task.get("check_mode", check_mode)
        ctx = context + [yaml.safe_dump(task.get("when", ""))]
        if "block" in task:
            for key in ("block", "rescue", "always"):
                walk(task.get(key), path, cm, ctx, out)
            continue
        out.append((path, task, cm, ctx))


def task_files(root):
    files = sorted(
        glob.glob(os.path.join(root, "ansible/roles/*/tasks/*.yml"))
        + glob.glob(os.path.join(root, "ansible/roles/*/handlers/*.yml"))
        + glob.glob(os.path.join(root, "ansible/tasks/*.yml"))
        + glob.glob(os.path.join(root, "ansible/site-*.yml"))
    )
    return files


def load_tasks(root):
    out = []
    for path in task_files(root):
        with open(path, encoding="utf-8") as fh:
            data = yaml.load(fh, Loader=Loader)
        if not isinstance(data, list):
            continue
        if data and isinstance(data[0], dict) and "hosts" in data[0]:
            for play in data:
                for key in ("pre_tasks", "tasks", "post_tasks", "handlers"):
                    walk(play.get(key), path, None, [], out)
        else:
            walk(data, path, None, [], out)
    return out


UNIT = re.compile(r"[\w@.-]+\.(?:service|timer|path|socket)(?![\w.-])")


def role_of(path):
    m = re.search(r"ansible/roles/([^/]+)/", path)
    return m.group(1) if m else None


def installed_units(tasks):
    """Units each role writes with copy or template, from dest, src and loop."""
    units = {}
    for path, task, _, _ in tasks:
        role = role_of(path)
        if role is None or not any(k.rsplit(".", 1)[-1] in ("copy", "template") for k in task):
            continue
        text = yaml.safe_dump({k: v for k, v in task.items() if k == "loop"})
        for body in task.values():
            if isinstance(body, dict):
                text += yaml.safe_dump({k: v for k, v in body.items() if k in ("dest", "src")})
        units.setdefault(role, set()).update(UNIT.findall(text))
    return units


def find_unit_traps(root, tasks):
    units = installed_units(tasks)
    traps = []
    for path, task, _, ctx in tasks:
        mod = next((k for k in task if k.rsplit(".", 1)[-1] in ("systemd", "systemd_service")), None)
        role = role_of(path)
        if mod is None or role is None or not isinstance(task[mod], dict):
            continue
        args = task[mod]
        if args.get("enabled") in (False, "false", "no") and args.get("state") in (None, "stopped"):
            continue
        if args.get("enabled") is None and args.get("state") not in ("started", "restarted", "reloaded"):
            continue
        named = set(UNIT.findall(yaml.safe_dump({k: v for k, v in task.items() if k in (mod, "loop")})))
        mine = sorted(named & units.get(role, set()))
        text = yaml.safe_dump({k: v for k, v in task.items() if k != "name"})
        if mine and "ansible_check_mode" not in text and not any("ansible_check_mode" in c for c in ctx):
            traps.append(
                f"{os.path.relpath(path, root)}: '{task.get('name', '?')}' enables or starts {', '.join(mine)}, "
                "which this role installs, with no guard for --check. In a dry run the copy writes nothing, so "
                "systemd cannot find the unit the first time. Register the result and add a failed_when that "
                "names ansible_check_mode."
            )
    return traps


def _args(task, names):
    """The argument dict of the task's module, when it is one of names."""
    for key, body in task.items():
        if key.rsplit(".", 1)[-1] in names and isinstance(body, dict):
            return key.rsplit(".", 1)[-1], body
        if key.rsplit(".", 1)[-1] in names and isinstance(body, str):
            return key.rsplit(".", 1)[-1], {"_raw": body}
    return None, {}


def _text(value):
    return value if isinstance(value, str) else ""


def _truthy(value):
    return str(value).lower() in ("true", "yes", "1")


def _within(path, made):
    """True when path is made, or lies inside a made directory (or extends a made path's name)."""
    path = path.strip()
    if re.fullmatch(r"\{\{[^}]*\}\}", path.strip()):
        return False  # a bare loop variable names nothing to compare
    return bool(path) and any(path == m or path.startswith(m.rstrip("/") + "/") or path.startswith(m + ".") for m in made)


def made_by(task):
    """(directories, files, users) the task creates when it really runs."""
    mod, a = _args(task, {"file", "copy", "template", "get_url", "unarchive", "lineinfile", "blockinfile",
                          "command", "shell", "user"})
    dirs, files, users = set(), set(), set()
    if mod == "file":
        state = a.get("state")
        if state == "directory":
            dirs.add(_text(a.get("path") or a.get("dest")))
        elif state == "touch":
            files.add(_text(a.get("path") or a.get("dest")))
    elif mod in ("copy", "template", "get_url"):
        files.add(_text(a.get("dest")))
    elif mod == "unarchive":
        dirs.add(_text(a.get("dest")))
    elif mod in ("lineinfile", "blockinfile") and _truthy(a.get("create")):
        files.add(_text(a.get("path") or a.get("dest")))
    elif mod in ("command", "shell"):
        creates = a.get("creates") if isinstance(a.get("creates"), str) else None
        if creates is None and isinstance(task.get("args"), dict):
            creates = task["args"].get("creates")
        if isinstance(creates, str):
            files.add(creates)
    elif mod == "user" and a.get("state", "present") == "present":
        users.add(_text(a.get("name")))
    dirs.discard("")
    files.discard("")
    users.discard("")
    return dirs, files, users


def needs(task):
    """(what, path or user) pairs the task needs to exist already."""
    out = []
    mod, a = _args(task, {"copy", "get_url", "unarchive", "lineinfile", "blockinfile", "file", "slurp", "command", "shell"})
    if mod == "copy" and _truthy(a.get("remote_src")):
        out.append(("source of copy (remote_src)", _text(a.get("src")), "file"))
    elif mod == "get_url":
        out.append(("destination of get_url", _text(a.get("dest")), "dir"))
    elif mod == "unarchive":
        out.append(("destination of unarchive", _text(a.get("dest")), "dir"))
        if _truthy(a.get("remote_src")):
            out.append(("source of unarchive", _text(a.get("src")), "file"))
    elif mod in ("lineinfile", "blockinfile") and not _truthy(a.get("create")):
        out.append((f"{mod} file (no create: true)", _text(a.get("path") or a.get("dest")), "file"))
    elif mod == "file":
        if a.get("state") in (None, "file") and (a.get("mode") or a.get("owner") or a.get("group")):
            out.append(("path whose mode or owner file sets", _text(a.get("path") or a.get("dest")), "file"))
    elif mod == "slurp":
        out.append(("source of slurp", _text(a.get("src")), "file"))
    elif mod in ("command", "shell"):
        chdir = a.get("chdir") or (task.get("args") or {}).get("chdir")
        if isinstance(chdir, str):
            out.append((f"{mod} chdir", chdir, "dir"))
    return [o for o in out if o[1]]


def find_creation_traps(root, tasks):
    """A task that needs what an earlier task of the same role makes, with no guard for --check."""
    traps = []
    made = {}
    for path, task, _, ctx in tasks:
        role = role_of(path)
        if role is None:
            continue
        seen = made.setdefault(role, ([], [], []))
        dirs, files, users = made_by(task)
        guarded = "ansible_check_mode" in yaml.safe_dump({k: v for k, v in task.items() if k != "name"}) or any(
            "ansible_check_mode" in c for c in ctx
        )
        forgiven = task.get("failed_when") is False or str(task.get("failed_when")).lower() == "false" or _truthy(
            task.get("ignore_errors")
        )
        if not guarded and not forgiven:
            hits = []
            for what, p, kind in needs(task):
                if kind == "dir" and _within(p, set(seen[0]) | set(seen[1])):
                    hits.append(f"the {what} {p}")
                elif kind == "file" and p.strip() in set(seen[1]):
                    hits.append(f"the {what} {p}")
            mod, a = _args(task, {"file"})
            if mod == "file" and a.get("state") in (None, "file"):
                for key in ("owner", "group"):
                    if isinstance(a.get(key), str) and a[key] in seen[2]:
                        hits.append(f"the {key} {a[key]}")
            if hits:
                traps.append(
                    f"{os.path.relpath(path, root)}: '{task.get('name', '?')}' needs {'; '.join(hits)}, which an "
                    "earlier task of this role creates and --check does not. Register the creating task and add "
                    "when: not (ansible_check_mode and <registered> is changed), or a failed_when that names "
                    "ansible_check_mode."
                )
        seen[0].extend(dirs)
        seen[1].extend(files)
        seen[2].extend(users)
    return traps


def find_stat_traps(root, tasks):
    """An assert or fail that reads a stat of a file an earlier task of the role writes.

    stat runs in --check, but it sees the host before the play's writes, so on
    a first dry run the file is not there and the check reads nothing.
    """
    traps = []
    made = {}
    stats = {}
    for path, task, _, ctx in tasks:
        role = role_of(path)
        if role is None:
            continue
        _, files, _ = made_by(task)
        made.setdefault(role, set()).update(files)
        mod, a = _args(task, {"stat"})
        if mod == "stat" and isinstance(task.get("register"), str) and _text(a.get("path")).strip() in made[role]:
            stats[(role, task["register"])] = _text(a.get("path")).strip()
        if module_of(task) not in CHECKS:
            continue
        text = yaml.safe_dump({k: v for k, v in task.items() if k != "name"})
        if "ansible_check_mode" in text or any("ansible_check_mode" in c for c in ctx):
            continue
        for (r, var), target in sorted(stats.items()):
            if r == role and re.search(r"\b%s\b" % re.escape(var), text):
                traps.append(
                    f"{os.path.relpath(path, root)}: {module_of(task)} in '{task.get('name', '?')}' reads {var}, a "
                    f"stat of {target}, which an earlier task of this role writes and --check does not. On a "
                    "first dry run the file is not there. Guard the check with "
                    f"when: not ansible_check_mode or {var}.stat.exists."
                )
    return traps


def find_traps(root):
    tasks = load_tasks(root)
    skipped = {}
    for path, task, cm, _ in tasks:
        if module_of(task) in SKIPPED_IN_CHECK and "register" in task and cm is not False:
            skipped[task["register"]] = (path, task.get("name", "?"))
    traps = find_unit_traps(root, tasks) + find_creation_traps(root, tasks) + find_stat_traps(root, tasks)
    for path, task, _, ctx in tasks:
        mod = module_of(task)
        if mod in CHECKS:
            text = yaml.safe_dump({k: v for k, v in task.items() if k != "name"})
            what = mod
        elif "failed_when" in task:
            text = yaml.safe_dump(task["failed_when"])
            what = "failed_when"
        else:
            continue
        guarded = "ansible_check_mode" in text or any("ansible_check_mode" in c for c in ctx)
        if guarded:
            continue
        for var, (src_path, src_name) in sorted(skipped.items()):
            if var == task.get("register"):
                continue  # a task's own failed_when is not evaluated when it is skipped
            if re.search(r"\b%s\b" % re.escape(var), text):
                traps.append(
                    f"{os.path.relpath(path, root)}: {what} in '{task.get('name', '?')}' reads {var}, "
                    f"which '{src_name}' ({os.path.relpath(src_path, root)}) registers but --check skips. "
                    "Give that task check_mode: false if it only reads, or guard this check with "
                    "not ansible_check_mode."
                )
    return traps


def main():
    root = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), ".."))
    traps = find_traps(root)
    for t in traps:
        print(f"check-dry-run-traps: {t}")
    if traps:
        return 1
    print("check-dry-run-traps: no check reads a result that --check skips, and nothing needs what an earlier task creates unguarded")
    return 0


if __name__ == "__main__":
    sys.exit(main())
