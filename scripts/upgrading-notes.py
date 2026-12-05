#!/usr/bin/env python3
"""upgrading-notes: read the classification lines in UPGRADING.md.

Every dated entry ("## YYYY-MM-DD ...") carries exactly one line of the form

    Auto-apply: yes
    Auto-apply: no — <the operator action>

"yes" means a server may apply the host layer for this entry by itself, with
no person acting first. "no" means a person must act before (or instead of)
the unattended site play, and the text after the dash names the action.

    upgrading-notes.py check FILE
        Fail when an entry lacks the line, carries it twice, or carries a
        value other than the two forms above.

    upgrading-notes.py new OLD_FILE NEW_FILE
        Print, as JSON, the entries in NEW_FILE whose heading is not in
        OLD_FILE: [{"heading": ..., "auto_apply": true|false, "action": ...}].
        Fails (exit 1) if NEW_FILE does not pass "check".

    upgrading-notes.py pr-check BASE [HEAD]
        For a pull request: run "check" on UPGRADING.md at HEAD and, when the
        diff against the merge base of BASE and HEAD touches the host layer
        (ansible/ apart from the audit plays, their files, the example
        inventory, the expectations table and role test files), require
        UPGRADING.md at HEAD to carry at least one entry that the merge base
        does not. A branch whose name, given in HEAD_REF, starts with
        "renovate/" is exempt from that requirement: Renovate changes only
        digest and version pins there.

Only the standard library is used, and nothing in an entry is ever evaluated
or passed to a shell; vps-host-apply runs "new" as root on the release it is
about to apply.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys

ENTRY = re.compile(r"^## (\d{4}-\d{2}-\d{2})\b.*$")
LINE = re.compile(r"^Auto-apply:\s*(.*?)\s*$")
NO = re.compile(r"^no\s+—\s+(\S.*)$")

# Paths whose change reaches a server only through a site play.
HOST_LAYER = re.compile(r"^ansible/")
NOT_HOST_LAYER = [
    re.compile(r"^ansible/audit-[^/]+\.yml$"),
    re.compile(r"^ansible/files/"),
    re.compile(r"^ansible/inventory/"),
    re.compile(r"^ansible/host-expectations\.tsv$"),
    re.compile(r"^ansible/roles/[^/]+/files/test_[^/]+$"),
]


def parse(text: str) -> tuple[list[dict], list[str]]:
    """The entries in order, and the problems found."""
    entries: list[dict] = []
    errors: list[str] = []
    current = None
    in_fence = False
    for n, line in enumerate(text.splitlines(), 1):
        if line.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if line.startswith("## "):
            current = None
            if ENTRY.match(line):
                current = {"heading": line[3:].strip(), "line": n, "values": []}
                entries.append(current)
            continue
        m = LINE.match(line)
        if m:
            if current is None:
                errors.append(f"line {n}: an Auto-apply line outside a dated entry")
            else:
                current["values"].append((n, m.group(1)))
    seen = set()
    out = []
    for e in entries:
        if e["heading"] in seen:
            errors.append(f"line {e['line']}: the heading '{e['heading']}' appears twice; headings identify entries")
        seen.add(e["heading"])
        if not e["values"]:
            errors.append(f"line {e['line']}: '{e['heading']}' has no 'Auto-apply:' line")
            continue
        if len(e["values"]) > 1:
            errors.append(f"line {e['line']}: '{e['heading']}' has more than one 'Auto-apply:' line")
            continue
        n, value = e["values"][0]
        if value == "yes":
            out.append({"heading": e["heading"], "auto_apply": True, "action": ""})
            continue
        m = NO.match(value)
        if not m:
            errors.append(f"line {n}: 'Auto-apply: {value}' must be 'yes' or 'no — <the operator action>'")
            continue
        out.append({"heading": e["heading"], "auto_apply": False, "action": m.group(1)})
    return out, errors


def headings(text: str) -> set[str]:
    """Every dated entry's heading, classified or not: an older file that
    predates the classification lines still names its entries."""
    out, in_fence = set(), False
    for line in text.splitlines():
        if line.startswith("```"):
            in_fence = not in_fence
        elif not in_fence and ENTRY.match(line):
            out.add(line[3:].strip())
    return out


def read(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def cmd_check(path: str) -> int:
    entries, errors = parse(read(path))
    for e in errors:
        print(f"upgrading-notes: {path}: {e}", file=sys.stderr)
    if errors:
        return 1
    print(f"upgrading-notes: {path}: {len(entries)} entries, each classified")
    return 0


def cmd_new(old_path: str, new_path: str) -> int:
    known = headings(read(old_path)) if old_path != "-" else set()
    new, errors = parse(read(new_path))
    if errors:
        for e in errors:
            print(f"upgrading-notes: {new_path}: {e}", file=sys.stderr)
        return 1
    print(json.dumps([e for e in new if e["heading"] not in known]))
    return 0


def git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, stdout=subprocess.PIPE, text=True).stdout


def cmd_pr_check(base: str, head: str = "HEAD") -> int:
    rc = 0
    head_text = git("show", f"{head}:UPGRADING.md")
    entries, errors = parse(head_text)
    for e in errors:
        print(f"upgrading-notes: UPGRADING.md: {e}", file=sys.stderr)
        rc = 1
    mb = git("merge-base", base, head).strip()
    changed = [p for p in git("diff", "--name-only", f"{mb}..{head}").splitlines() if p]
    host = [p for p in changed if HOST_LAYER.match(p) and not any(x.match(p) for x in NOT_HOST_LAYER)]
    if not host:
        print("upgrading-notes: no host-layer change; no entry required")
        return rc
    if os.environ.get("HEAD_REF", "").startswith("renovate/"):
        print("upgrading-notes: a Renovate branch changes pins only; no entry required")
        return rc
    try:
        base_text = git("show", f"{mb}:UPGRADING.md")
    except subprocess.CalledProcessError:
        base_text = ""
    added = {e["heading"] for e in entries} - headings(base_text)
    if not added:
        print("upgrading-notes: this change reaches servers through the site play, so UPGRADING.md needs a new", file=sys.stderr)
        print("entry with an 'Auto-apply:' line. The host-layer files changed are:", file=sys.stderr)
        for p in host[:20]:
            print(f"  {p}", file=sys.stderr)
        return 1
    print(f"upgrading-notes: new entries: {', '.join(sorted(added))}")
    return rc


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[0] == "check":
        return max(cmd_check(p) for p in argv[1:])
    if len(argv) == 3 and argv[0] == "new":
        return cmd_new(argv[1], argv[2])
    if len(argv) in (2, 3) and argv[0] == "pr-check":
        return cmd_pr_check(*argv[1:])
    print("usage: upgrading-notes.py check FILE... | new OLD NEW | pr-check BASE [HEAD]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
