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

A stat, find or slurp runs in --check, but it sees the host before the play's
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


def find_traps(root):
    tasks = load_tasks(root)
    skipped = {}
    for path, task, cm, _ in tasks:
        if module_of(task) in SKIPPED_IN_CHECK and "register" in task and cm is not False:
            skipped[task["register"]] = (path, task.get("name", "?"))
    traps = find_unit_traps(root, tasks)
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
    print("check-dry-run-traps: no check reads a result that --check skips, and no unit is enabled unguarded")
    return 0


if __name__ == "__main__":
    sys.exit(main())
