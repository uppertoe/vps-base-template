#!/usr/bin/env python3
"""Refuse a feature register whose evidence does not exist.

    check-feature-register.py [--offline] [--sibling-root DIR] [ROOT]

Reads ROOT/design-docs/register.md (ROOT is the repository root by default).
Each component has one table whose rows are: Feature, State, What it is,
Evidence. Every row must carry a state from STATES and evidence in backticks,
and the check refuses a row at fault with "register.md:line: reason".

An item of evidence takes one of four forms:

    design-docs/decisions/team-model.md   a path in this repository (an
                                          optional #anchor is ignored)
    vps-app-kit:kit/team/team.go          a path in another Backbar repository
    vps-app-kit#115                       a pull request or issue in one
    owner-decision:2026-12-09             a decision with no public record yet
                                          (accepted with a warning, and never
                                          enough to call a feature built)

A path or pull request in another repository is looked up on GitHub, or in a
checkout under --sibling-root DIR (a directory holding one folder per
repository) when that is given, and is skipped with --offline.

State rules: a built row cites at least one code path and one test path (a
path with "test", "verify" or "molecule/" in it); a built, untested row cites
its code path and no test, which keeps the gap on the page; an in progress row cites a pull request; a declined or
superseded row cites a path.
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.request

STATES = ("built", "built, untested", "in progress", "accepted", "proposed", "idea", "declined/superseded")

# Repository name to owner, for the components whose evidence lives elsewhere.
REPOS = {
    "vps-base-template": "uppertoe",
    "vps-scaffold-auth": "uppertoe",
    "vps-app-kit": "uppertoe",
    "vps-app-template": "uppertoe",
    "vps-static-site-template": "uppertoe",
    "vps-site-brands": "uppertoe",
    "server-instance-template": "uppertoe",
    "hugo-orchestrate": "uppertoe",
    "cms-auth": "uppertoe",
    "monitor": "backbar-dev",
    "induction": "backbar-dev",
}

ITEM = re.compile(r"`([^`]+)`")
PR = re.compile(r"^([a-z0-9-]+)#(\d+)$")
REMOTE_PATH = re.compile(r"^([a-z0-9-]+):(.+)$")
DECISION = re.compile(r"^owner-decision:\d{4}-\d{2}-\d{2}$")


def table_rows(text: str):
    """Yield (line number, cells) for each data row of each table."""
    lines = text.splitlines()
    for i, line in enumerate(lines, 1):
        s = line.strip()
        if not s.startswith("|"):
            continue
        cells = [c.strip() for c in s.strip("|").split(" | ")] if " | " in s else [c.strip() for c in s.strip("|").split("|")]
        if all(re.fullmatch(r":?-{2,}:?", c) for c in cells):
            continue
        if cells and cells[0].lower() == "feature":
            continue
        yield i, cells


def http_ok(url: str) -> bool:
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "backbar-register-check"})
    token = os.environ.get("GITHUB_TOKEN")
    if token and "api.github.com" in url:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status == 200
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return False
        raise
    except urllib.error.URLError:
        raise


def remote_tree(repo: str):
    """The set of file paths on the default branch of a Backbar repository, or
    None when the repository cannot be read (a private one, for example)."""
    url = f"https://api.github.com/repos/{REPOS[repo]}/{repo}/git/trees/HEAD?recursive=1"
    req = urllib.request.Request(url, headers={"User-Agent": "backbar-register-check"})
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        if e.code in (403, 404):
            return None
        raise
    return {t["path"] for t in data.get("tree", [])}


def check(root: str, offline: bool = False, sibling_root: str | None = None, fetch=http_ok, tree=remote_tree):
    """Return (errors, warnings), each a list of "register.md:line: reason"."""
    path = os.path.join(root, "design-docs", "register.md")
    errors: list[str] = []
    warnings: list[str] = []
    with open(path, encoding="utf-8") as f:
        text = f.read()
    trees: dict[str, object] = {}
    seen: dict[tuple[str, str], int] = {}
    component = ""
    comp_at: dict[int, str] = {}
    for n, line in enumerate(text.splitlines(), 1):
        if line.startswith("## "):
            component = line[3:].strip()
        comp_at[n] = component
    for n, cells in table_rows(text):
        where = f"register.md:{n}"
        if len(cells) != 4:
            errors.append(f"{where}: a row needs four cells (feature, state, what it is, evidence), found {len(cells)}")
            continue
        name, state, what, evidence = cells
        if state not in STATES:
            errors.append(f"{where}: state '{state}' is not one of {', '.join(STATES)}")
            continue
        key = (comp_at.get(n, ""), name.lower())
        if key in seen:
            errors.append(f"{where}: '{name}' appears twice under {key[0]} (first at line {seen[key]})")
        seen[key] = n
        if not what:
            errors.append(f"{where}: '{name}' has no description")
        items = ITEM.findall(evidence)
        if not items:
            errors.append(f"{where}: '{name}' cites no evidence in backticks")
            continue
        paths: list[str] = []
        prs: list[str] = []
        for item in items:
            if DECISION.match(item):
                warnings.append(f"{where}: '{name}' rests on {item}, which has no public record")
                continue
            m = PR.match(item)
            if m:
                prs.append(item)
                repo, num = m.group(1), m.group(2)
                if repo not in REPOS:
                    errors.append(f"{where}: unknown repository in {item}")
                elif not offline and sibling_root is None:
                    try:
                        if not fetch(f"https://api.github.com/repos/{REPOS[repo]}/{repo}/issues/{num}"):
                            errors.append(f"{where}: {item} does not exist")
                    except OSError as e:
                        warnings.append(f"{where}: could not look up {item}: {e}")
                continue
            m = REMOTE_PATH.match(item)
            if m and m.group(1) in REPOS:
                repo, rel = m.group(1), m.group(2).split("#")[0]
                paths.append(rel)
                if sibling_root is not None:
                    if not os.path.exists(os.path.join(sibling_root, repo, rel)):
                        errors.append(f"{where}: {item} does not exist")
                elif not offline:
                    try:
                        if repo not in trees:
                            trees[repo] = tree(repo)
                    except OSError as e:
                        trees[repo] = None
                        warnings.append(f"{where}: could not read {repo}: {e}")
                    found = trees[repo]
                    if found is None:
                        warnings.append(f"{where}: {item} could not be checked, as {repo} cannot be read")
                    elif rel not in found:
                        errors.append(f"{where}: {item} does not exist")
                continue
            if ":" in item.split("/")[0] or " " in item:
                errors.append(f"{where}: cannot read '{item}' as a path, a pull request or an owner decision")
                continue
            rel = item.split("#")[0]
            paths.append(rel)
            if not os.path.exists(os.path.join(root, rel)):
                errors.append(f"{where}: {item} does not exist")
        tests = [p for p in paths if re.search(r"test|molecule/|verify", p.lower())]
        if state == "built" and (not tests or len(paths) - len(tests) < 1):
            errors.append(f"{where}: '{name}' is built, so it must cite a code path and a test path")
        if state == "built, untested" and not paths:
            errors.append(f"{where}: '{name}' is built, untested, so it must cite its code path")
        if state == "in progress" and not prs:
            errors.append(f"{where}: '{name}' is in progress, so it must cite an open pull request")
        if state == "declined/superseded" and not paths and not any(DECISION.match(i) for i in items):
            errors.append(f"{where}: '{name}' is declined or superseded, so it must cite a record")
    return errors, warnings


def main(argv: list[str]) -> int:
    offline = "--offline" in argv
    sibling = None
    args = [a for a in argv if a != "--offline"]
    if "--sibling-root" in args:
        i = args.index("--sibling-root")
        sibling = args[i + 1]
        del args[i : i + 2]
    root = args[0] if args else os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
    errors, warnings = check(root, offline, sibling)
    for w in warnings:
        print(f"warning: {w}", file=sys.stderr)
    for e in errors:
        print(e)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
