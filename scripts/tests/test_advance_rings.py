#!/usr/bin/env python3
"""Tests for scripts/advance-rings.py, the ring branches (docs/12, "Rings").

    python3 scripts/tests/test_advance_rings.py

Each test builds a bare "origin" with a main branch of dated commits, some
carrying release tags, clones it, and runs the script against the clone
with a fixed --now.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "advance-rings.py")
DAY = 86400
NOW = 1_800_000_000


def sh(cwd, *args, env=None):
    p = subprocess.run(args, cwd=cwd, capture_output=True, text=True, env=env)
    if p.returncode != 0:
        raise AssertionError(f"{args}: {p.stderr}")
    return p.stdout.strip()


class Origin:
    def __init__(self):
        self.dir = tempfile.mkdtemp()
        self.bare = os.path.join(self.dir, "origin.git")
        self.work = os.path.join(self.dir, "work")
        self.clone = os.path.join(self.dir, "clone")
        sh(self.dir, "git", "init", "-q", "--bare", "-b", "main", self.bare)
        sh(self.dir, "git", "init", "-q", "-b", "main", self.work)
        for k, v in (("user.name", "t"), ("user.email", "t@example.org"), ("commit.gpgsign", "false"), ("tag.gpgsign", "false")):
            sh(self.work, "git", "config", k, v)
        sh(self.work, "git", "remote", "add", "origin", self.bare)
        self.n = 0

    def commit(self, days_ago, tag=None, annotated=False):
        """A commit on main dated DAYS_AGO before NOW, optionally tagged."""
        self.n += 1
        when = f"{NOW - int(days_ago * DAY)} +0000"
        env = dict(os.environ, GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when)
        with open(os.path.join(self.work, "f"), "w") as f:
            f.write(str(self.n))
        sh(self.work, "git", "add", "f", env=env)
        sh(self.work, "git", "commit", "-q", "-m", f"c{self.n}", env=env)
        sha = sh(self.work, "git", "rev-parse", "HEAD")
        if tag:
            if annotated:
                sh(self.work, "git", "tag", "-a", "-m", tag, tag, env=env)
            else:
                sh(self.work, "git", "tag", tag)
        return sha

    def publish(self):
        sh(self.work, "git", "push", "-q", "--tags", "origin", "main")

    def set_ring(self, ring, sha, force=False):
        sh(self.work, "git", "push", "-q", *(["--force"] if force else []), "origin", f"{sha}:refs/heads/{ring}")

    def ring(self, ring):
        p = subprocess.run(["git", "--git-dir", self.bare, "rev-parse", "-q", "--verify", f"refs/heads/{ring}"],
                           capture_output=True, text=True)
        return p.stdout.strip() or None

    def run(self, *args, now=NOW):
        if not os.path.isdir(self.clone):
            sh(self.dir, "git", "clone", "-q", self.bare, self.clone)
            sh(self.clone, "git", "config", "user.name", "t")
            sh(self.clone, "git", "config", "user.email", "t@example.org")
        return subprocess.run([sys.executable, "-I", SCRIPT, "--repo", self.clone, "--now", str(now), *args],
                              capture_output=True, text=True)


class AdvanceRings(unittest.TestCase):
    def setUp(self):
        self.o = Origin()
        self.addCleanup(shutil.rmtree, self.o.dir)

    def test_each_ring_takes_the_newest_released_commit_old_enough(self):
        o = self.o
        o.commit(10, "v2026.01.01")
        c8 = o.commit(8, "v2026.01.03", annotated=True)
        o.commit(7.5)                       # old enough, but untagged
        c4 = o.commit(4, "v2026.01.07")
        o.commit(2, "v2026.01.09")          # too new for either ring
        o.commit(0.1, "v2026.01.11")
        o.publish()
        p = o.run("--push")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(o.ring("ring-7"), c8)
        self.assertEqual(o.ring("ring-3"), c4)
        self.assertIn("ring-3: create at", p.stdout)

    def test_the_age_is_inclusive_of_the_cutoff(self):
        o = self.o
        exact = o.commit(3, "v2026.01.01")
        o.publish()
        o.run("--push", "ring-3=3")
        self.assertEqual(o.ring("ring-3"), exact)

    def test_without_push_nothing_moves(self):
        o = self.o
        o.commit(9, "v2026.01.01")
        o.publish()
        p = o.run()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("ring-7: create at", p.stdout)
        self.assertIsNone(o.ring("ring-7"))

    def test_nothing_old_enough_leaves_the_ring_absent(self):
        o = self.o
        o.commit(1, "v2026.01.01")
        o.publish()
        p = o.run("--push")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("nothing to do", p.stdout)
        self.assertIsNone(o.ring("ring-3"))

    def test_a_ring_fast_forwards_on_a_later_day(self):
        o = self.o
        c10 = o.commit(10, "v2026.01.01")
        c5 = o.commit(5, "v2026.01.05")
        o.publish()
        o.run("--push", "ring-7=7")
        self.assertEqual(o.ring("ring-7"), c10)
        p = o.run("--push", "ring-7=7", now=NOW + 3 * DAY)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("fast-forward", p.stdout)
        self.assertEqual(o.ring("ring-7"), c5)
        p = o.run("--push", "ring-7=7", now=NOW + 3 * DAY)
        self.assertIn("already at", p.stdout)

    def test_a_ring_never_moves_backwards(self):
        o = self.o
        c10 = o.commit(10, "v2026.01.01")
        c2 = o.commit(2, "v2026.01.09")
        o.publish()
        o.set_ring("ring-7", c2)            # newer than the rule would pick
        p = o.run("--push", "ring-7=7")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("never moves back", p.stdout)
        self.assertEqual(o.ring("ring-7"), c2)
        self.assertNotEqual(o.ring("ring-7"), c10)

    def test_a_ring_off_main_is_refused(self):
        o = self.o
        o.commit(10, "v2026.01.01")
        o.publish()
        sh(o.work, "git", "checkout", "-q", "-b", "side")
        side = o.commit(9, "v2026.01.02")
        o.set_ring("ring-7", side)
        p = o.run("--push", "ring-7=7")
        self.assertEqual(p.returncode, 1)
        self.assertIn("not on main", p.stdout)
        self.assertEqual(o.ring("ring-7"), side)

    def test_only_mains_first_parent_line_counts(self):
        o = self.o
        base = o.commit(20, "v2026.01.01")
        o.publish()
        sh(o.work, "git", "checkout", "-q", "-b", "feature")
        feat = o.commit(15, "v2026.01.02")   # tagged, old, but reached main only by a merge
        sh(o.work, "git", "checkout", "-q", "main")
        when = f"{NOW - 1 * DAY} +0000"
        env = dict(os.environ, GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when)
        sh(o.work, "git", "merge", "-q", "--no-ff", "-m", "merge", "feature", env=env)
        o.publish()
        o.run("--push", "ring-7=7")
        self.assertEqual(o.ring("ring-7"), base)
        self.assertNotEqual(o.ring("ring-7"), feat)

    def test_a_bad_ring_spec_is_refused(self):
        p = self.o.run("ring7")
        self.assertEqual(p.returncode, 2)


if __name__ == "__main__":
    unittest.main()
