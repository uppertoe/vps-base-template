#!/usr/bin/env python3
"""advance-rings.py: move the ring branches forward (docs/12, "Rings").

    advance-rings.py [--repo DIR] [--remote origin] [--now EPOCH] [--push]
                     [RING=DAYS ...]          default: ring-3=3 ring-7=7

A server joins a ring by naming the ring branch in its .gitmodules, and
Renovate then bumps its scaffold pointer to that branch's head. For each
ring, this script picks the newest commit on main's first-parent line that
is at least DAYS days old (by committer date, which on main is when the
change was merged) and carries a release tag (vYYYY.MM.DD or
vYYYY.MM.DD.N, which the Release workflow cuts only after CI has passed on
that commit). It then moves the ring branch to that commit, but only
forwards:

  - a ring branch that does not exist yet is created at the commit;
  - a ring already at the commit is left alone;
  - a ring whose head is an ancestor of the commit is fast-forwarded;
  - a ring whose head is newer than the commit (a later commit from an
    earlier run, or one pushed by hand) is left alone, never moved back;
  - a ring whose head is not on main at all is refused, and the script
    exits 1, so a person looks at it.

The push is an ordinary one, never --force, so the remote refuses anything
but a fast-forward even if this script were wrong. Without --push it prints
what it would do. It reads the remote with `git fetch` first.
"""
import argparse
import re
import subprocess
import sys
import time

TAG = re.compile(r"^v\d{4}\.\d{2}\.\d{2}(\.\d+)?$")
RING = re.compile(r"^(ring-[a-z0-9-]+)=(\d{1,3})$")


def git(repo, *args, check=True):
    p = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True)
    if check and p.returncode != 0:
        raise SystemExit(f"advance-rings: git {' '.join(args)} failed: {p.stderr.strip()}")
    return p


def is_ancestor(repo, a, b):
    return git(repo, "merge-base", "--is-ancestor", a, b, check=False).returncode == 0


def released(repo, remote_main):
    """Main's first-parent commits that carry a release tag: [(sha, time)], newest first."""
    tagged = {}
    for line in git(repo, "for-each-ref", "--format=%(refname:short) %(*objectname) %(objectname)", "refs/tags").stdout.splitlines():
        name, *shas = line.split()
        if TAG.match(name):
            sha = shas[0] if len(shas) == 2 and shas[0] else shas[-1]
            tagged[sha] = name
    out = []
    for line in git(repo, "rev-list", "--first-parent", "--format=%ct", remote_main).stdout.splitlines():
        if line.startswith("commit "):
            sha = line.split()[1]
            continue
        if sha in tagged:
            out.append((sha, int(line)))
    return out


def plan(repo, remote, rings, now):
    main = f"refs/remotes/{remote}/main"
    commits = released(repo, main)
    steps, bad = [], False
    for ring, days in rings:
        cutoff = now - days * 86400
        target = next((sha for sha, t in commits if t <= cutoff), None)
        cur = git(repo, "rev-parse", "--verify", "-q", f"refs/remotes/{remote}/{ring}^{{commit}}", check=False).stdout.strip()
        if target is None:
            steps.append((ring, None, f"{ring}: no released commit on main is {days} days old yet; nothing to do"))
        elif not cur:
            steps.append((ring, target, f"{ring}: create at {target[:12]}"))
        elif not is_ancestor(repo, cur, main):
            bad = True
            steps.append((ring, None, f"{ring}: refused: its head {cur[:12]} is not on main; a person should look at it"))
        elif cur == target:
            steps.append((ring, None, f"{ring}: already at {target[:12]}"))
        elif is_ancestor(repo, cur, target):
            steps.append((ring, target, f"{ring}: fast-forward {cur[:12]} -> {target[:12]}"))
        else:
            steps.append((ring, None, f"{ring}: left at {cur[:12]}, which is newer than {target[:12]}; a ring never moves back"))
    return steps, bad


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=".")
    ap.add_argument("--remote", default="origin")
    ap.add_argument("--now", type=int, default=None)
    ap.add_argument("--push", action="store_true")
    ap.add_argument("--no-fetch", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("rings", nargs="*", default=["ring-3=3", "ring-7=7"])
    a = ap.parse_args()
    rings = []
    for spec in a.rings:
        m = RING.match(spec)
        if not m:
            ap.error(f"'{spec}' is not RING=DAYS, such as ring-7=7")
        rings.append((m.group(1), int(m.group(2))))
    if not a.no_fetch:
        git(a.repo, "fetch", "--quiet", "--tags", a.remote, f"+refs/heads/main:refs/remotes/{a.remote}/main")
        for r, _ in rings:
            if git(a.repo, "ls-remote", "--heads", a.remote, f"refs/heads/{r}").stdout.strip():
                git(a.repo, "fetch", "--quiet", a.remote, f"+refs/heads/{r}:refs/remotes/{a.remote}/{r}")
            else:
                git(a.repo, "update-ref", "-d", f"refs/remotes/{a.remote}/{r}", check=False)
    steps, bad = plan(a.repo, a.remote, rings, a.now if a.now is not None else int(time.time()))
    for ring, target, line in steps:
        print(line)
        if target and a.push:
            git(a.repo, "push", "--quiet", a.remote, f"{target}:refs/heads/{ring}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
