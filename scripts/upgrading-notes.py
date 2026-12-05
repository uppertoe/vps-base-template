#!/usr/bin/env python3
"""upgrading-notes: read the classification lines in UPGRADING.md.

UPGRADING.md opens with an introduction, which ends at its first line of
"---". Every "##" heading after that line is an entry, and every entry
carries exactly one line of the form

    Auto-apply: yes
    Auto-apply: no — <the operator action>

"yes" means a server may apply the host layer for this entry by itself, with
no person acting first. "no" means a person must act before (or instead of)
the unattended site play, and the text after the dash names the action. An
entry without the line is an error, never a "yes".

    upgrading-notes.py check FILE...
        Fail when an entry lacks the line, carries it twice, or carries a
        value other than the two forms above, or when a heading repeats.

    upgrading-notes.py new OLD_FILE NEW_FILE
        Print, as JSON, the entries in NEW_FILE whose heading is not in
        OLD_FILE: [{"heading": ..., "auto_apply": true|false, "action": ...}].
        Fails (exit 1) if NEW_FILE does not pass "check".

    upgrading-notes.py pr-check BASE [HEAD]
        For a pull request: run "check" on UPGRADING.md at HEAD and, when the
        diff against the merge base of BASE and HEAD touches the host layer
        (see HOST_LAYER below), require UPGRADING.md at HEAD to carry at least
        one entry that the merge base does not. A pull request whose author,
        given in PR_AUTHOR, is one of the Renovate identities in
        RENOVATE_AUTHORS (space-separated; default "renovate[bot]") is exempt
        from that requirement: Renovate changes only digest and version pins.

    upgrading-notes.py plan --git-dir DIR --applied A --deployed D
                            --scaffold RELEASE_SCAFFOLD
        For vps-host-apply, on the box, as root: decide whether a person must
        act before the host layer moves from scaffold A to scaffold D. Reads
        the changed files from the git directory DIR (root's scaffold mirror),
        A's UPGRADING.md from DIR, and D's UPGRADING.md and
        ansible/host-apply-needs-person.tsv from RELEASE_SCAFFOLD. Prints JSON:
        {"reasons": [...], "actions": [...]}. Any reason means a person must
        act; "actions" are the new entries' "Auto-apply: no" texts. Exits 0
        whenever it could decide, and the reasons then say why not.

Only the standard library is used, and nothing in an entry is ever evaluated
or passed to a shell.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import subprocess
import sys

LINE = re.compile(r"^Auto-apply:\s*(.*?)\s*$")
NO = re.compile(r"^no\s+—\s+(\S.*)$")

# Paths whose change reaches a server only through a site play.
HOST_LAYER = re.compile(r"^ansible/")
NOT_HOST_LAYER = [
    re.compile(r"^ansible/audit-[^/]+\.yml$"),
    re.compile(r"^ansible/files/"),
    re.compile(r"^ansible/inventory/"),
    re.compile(r"^ansible/host-expectations\.tsv$"),
    re.compile(r"^ansible/host-apply-needs-person\.tsv$"),
    re.compile(r"^ansible/roles/[^/]+/files/test_[^/]+$"),
]
NEEDS_PERSON = "ansible/host-apply-needs-person.tsv"


def is_host_layer(path: str) -> bool:
    return bool(HOST_LAYER.match(path)) and not any(x.match(path) for x in NOT_HOST_LAYER)


def _scan(text: str):
    """Walk the file once. Returns the entries, each [line, heading,
    [(line, value)]], every "##" heading after the introduction's first "---"
    line, outside fences; and the line numbers of Auto-apply lines found in
    the introduction."""
    entries: list[list] = []
    stray: list[int] = []
    in_fence = False
    intro = True
    for n, line in enumerate(text.splitlines(), 1):
        if line.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if intro:
            if line.strip() == "---":
                intro = False
            elif LINE.match(line):
                stray.append(n)
            continue
        if line.startswith("## "):
            entries.append([n, line[3:].strip(), []])
            continue
        m = LINE.match(line)
        if m and entries:
            entries[-1][2].append((n, m.group(1)))
    return entries, stray


def headings(text: str) -> set[str]:
    """Every entry's heading, classified or not: an older file that predates
    the classification lines still names its entries."""
    return {h for _, h, _ in _scan(text)[0]}


def parse(text: str) -> tuple[list[dict], list[str]]:
    """The entries in order, and the problems found."""
    entries, stray = _scan(text)
    errors = [f"line {n}: an Auto-apply line in the introduction, before the first '---'" for n in stray]
    seen = set()
    out = []
    for n0, heading, values in entries:
        if heading in seen:
            errors.append(f"line {n0}: the heading '{heading}' appears twice; headings identify entries")
        seen.add(heading)
        if not values:
            errors.append(f"line {n0}: '{heading}' has no 'Auto-apply:' line")
            continue
        if len(values) > 1:
            errors.append(f"line {n0}: '{heading}' has more than one 'Auto-apply:' line")
            continue
        n, value = values[0]
        if value == "yes":
            out.append({"heading": heading, "auto_apply": True, "action": ""})
            continue
        m = NO.match(value)
        if not m:
            errors.append(f"line {n}: 'Auto-apply: {value}' must be 'yes' or 'no — <the operator action>'")
            continue
        out.append({"heading": heading, "auto_apply": False, "action": m.group(1)})
    return out, errors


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


def git(*args: str, git_dir: str | None = None) -> str:
    env = None
    cmd = ["git"]
    if git_dir:
        # Root's mirror: no system or global configuration, no hooks and no
        # replacement objects, as vps-release reads it.
        env = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "HOME": "/nonexistent",
               "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
               "GIT_NO_REPLACE_OBJECTS": "1"}
        cmd += ["--git-dir", git_dir, "-c", "core.hooksPath=/dev/null"]
    return subprocess.run(cmd + list(args), check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, text=True, env=env).stdout


def cmd_pr_check(base: str, head: str = "HEAD") -> int:
    rc = 0
    head_text = git("show", f"{head}:UPGRADING.md")
    entries, errors = parse(head_text)
    for e in errors:
        print(f"upgrading-notes: UPGRADING.md: {e}", file=sys.stderr)
        rc = 1
    mb = git("merge-base", base, head).strip()
    changed = [p for p in git("diff", "--name-only", f"{mb}..{head}").splitlines() if p]
    host = [p for p in changed if is_host_layer(p)]
    if not host:
        print("upgrading-notes: no host-layer change; no entry required")
        return rc
    author = os.environ.get("PR_AUTHOR", "")
    renovate = os.environ.get("RENOVATE_AUTHORS", "renovate[bot]").split()
    if author and author in renovate:
        print(f"upgrading-notes: a Renovate pull request ({author}) moves pins only; no entry required")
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


def load_needs_person(path: str) -> list[tuple[str, str]]:
    rows = []
    for n, raw in enumerate(read(path).splitlines(), 1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        pat, sep, reason = raw.partition("\t")
        if not sep or not pat.strip() or not reason.strip():
            raise ValueError(f"{path} line {n}: expected 'GLOB<TAB>REASON'")
        rows.append((pat.strip(), reason.strip()))
    return rows


def cmd_plan(argv: list[str]) -> int:
    opts = {}
    it = iter(argv)
    for a in it:
        if a in ("--git-dir", "--applied", "--deployed", "--scaffold"):
            opts[a[2:]] = next(it, "")
        else:
            print(f"upgrading-notes: plan: unknown argument {a}", file=sys.stderr)
            return 2
    sha = re.compile(r"^[0-9a-f]{40}$")
    if not (sha.match(opts.get("applied", "")) and sha.match(opts.get("deployed", ""))
            and opts.get("git-dir") and opts.get("scaffold")):
        print("upgrading-notes: plan needs --git-dir, --applied, --deployed and --scaffold", file=sys.stderr)
        return 2
    gd, a, d, sc = opts["git-dir"], opts["applied"], opts["deployed"], opts["scaffold"]
    reasons: list[str] = []
    actions: list[str] = []

    def done() -> int:
        print(json.dumps({"reasons": reasons, "actions": actions}))
        return 0

    try:
        git("merge-base", "--is-ancestor", a, d, git_dir=gd)
    except subprocess.CalledProcessError:
        reasons.append(f"the deployed scaffold {d[:7]} does not descend from the applied {a[:7]} (a rollback, or a commit root's mirror lacks)")
        return done()
    try:
        changed = [p for p in git("diff", "--name-only", a, d, git_dir=gd).splitlines() if p]
        old_text = git("show", f"{a}:UPGRADING.md", git_dir=gd)
    except subprocess.CalledProcessError:
        reasons.append(f"the changes since the applied scaffold {a[:7]} could not be read from root's mirror")
        return done()
    try:
        new_entries, errors = parse(read(os.path.join(sc, "UPGRADING.md")))
    except OSError:
        new_entries, errors = [], ["UPGRADING.md is missing"]
    if errors:
        reasons.append("the deployed scaffold's UPGRADING.md does not classify every entry")
        return done()
    known = headings(old_text)
    new = [e for e in new_entries if e["heading"] not in known]
    for e in new:
        if not e["auto_apply"]:
            actions.append(f"{e['heading'][:120]}: {e['action'][:300]}")
    if actions:
        reasons.append("UPGRADING.md asks a person to act before the play")
    host = [p for p in changed if is_host_layer(p)]
    if host and not new:
        reasons.append(f"the host layer changed ({len(host)} file(s), such as {host[0]}) but no new upgrade note says whether it may be applied unattended")
    try:
        rows = load_needs_person(os.path.join(sc, NEEDS_PERSON))
    except (OSError, ValueError) as e:
        reasons.append(f"the list of changes that need a person could not be read ({e})")
        rows = []
    for pat, why in rows:
        hits = [p for p in changed if fnmatch.fnmatchcase(p, pat)]
        if hits:
            reasons.append(f"{hits[0]} changed, and a change there needs a person: {why}")
    return done()


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[0] == "check":
        return max(cmd_check(p) for p in argv[1:])
    if len(argv) == 3 and argv[0] == "new":
        return cmd_new(argv[1], argv[2])
    if len(argv) in (2, 3) and argv[0] == "pr-check":
        return cmd_pr_check(*argv[1:])
    if argv and argv[0] == "plan":
        return cmd_plan(argv[1:])
    print("usage: upgrading-notes.py check FILE... | new OLD NEW | pr-check BASE [HEAD] | plan ...", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
