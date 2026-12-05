#!/usr/bin/env python3
"""Tests for scripts/upgrading-notes.py (run: python3 scripts/tests/test_upgrading_notes.py)."""

import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "upgrading-notes.py")
spec = importlib.util.spec_from_file_location("notes", SCRIPT)
notes = importlib.util.module_from_spec(spec)
spec.loader.exec_module(notes)

GOOD = """# Upgrading

## How to upgrade

Auto-apply lines are not needed here.

---

## 2026-12-05 — Two

Auto-apply: no — move the inventory into the repo

## 2026-12-04 — One

Auto-apply: yes

```
Auto-apply: ignored inside a fence
```
"""


class Parse(unittest.TestCase):
    def test_good(self):
        entries, errors = notes.parse(GOOD)
        self.assertEqual(errors, [])
        self.assertEqual([e["auto_apply"] for e in entries], [False, True])
        self.assertEqual(entries[0]["action"], "move the inventory into the repo")

    def test_missing_line(self):
        _, errors = notes.parse("## 2026-12-04 — One\n\ntext\n")
        self.assertTrue(any("no 'Auto-apply:' line" in e for e in errors))

    def test_twice(self):
        _, errors = notes.parse("## 2026-12-04 — One\n\nAuto-apply: yes\nAuto-apply: yes\n")
        self.assertTrue(any("more than one" in e for e in errors))

    def test_bad_values(self):
        for v in ("Yes", "no", "no - hyphen", "no —", "maybe"):
            _, errors = notes.parse(f"## 2026-12-04 — One\n\nAuto-apply: {v}\n")
            self.assertTrue(errors, v)

    def test_duplicate_heading(self):
        _, errors = notes.parse("## 2026-12-04 — One\n\nAuto-apply: yes\n\n## 2026-12-04 — One\n\nAuto-apply: yes\n")
        self.assertTrue(any("appears twice" in e for e in errors))


class New(unittest.TestCase):
    def run_new(self, old, new):
        with tempfile.TemporaryDirectory() as d:
            a, b = os.path.join(d, "a"), os.path.join(d, "b")
            open(a, "w").write(old)
            open(b, "w").write(new)
            return subprocess.run([sys.executable, SCRIPT, "new", a, b], capture_output=True, text=True)

    def test_only_new_entries(self):
        old = "## 2026-12-04 — One\n\nAuto-apply: yes\n"
        r = self.run_new(old, GOOD)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("2026-12-05", r.stdout)
        self.assertNotIn("2026-12-04", r.stdout)

    def test_an_unclassified_old_file_still_names_its_entries(self):
        old = "## 2026-12-04 — One\n\ntext without a line\n"
        r = self.run_new(old, GOOD)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("2026-12-04", r.stdout)

    def test_invalid_new_file_fails(self):
        r = self.run_new("", "## 2026-12-04 — One\n")
        self.assertEqual(r.returncode, 1)


class PrCheck(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.invalid")
        self.git("config", "user.name", "t")
        self.write("UPGRADING.md", "## 2026-12-04 — One\n\nAuto-apply: yes\n")
        self.write("ansible/roles/x/tasks/main.yml", "---\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "base")
        self.git("checkout", "-qb", "topic")

    def tearDown(self):
        self.d.cleanup()

    def git(self, *a):
        subprocess.run(["git", *a], cwd=self.d.name, check=True)

    def write(self, rel, text):
        p = os.path.join(self.d.name, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w").write(text)

    def check(self, ref="topic"):
        env = dict(os.environ, HEAD_REF=ref)
        return subprocess.run([sys.executable, SCRIPT, "pr-check", "main"], cwd=self.d.name,
                              capture_output=True, text=True, env=env)

    def test_role_change_without_entry_fails(self):
        self.write("ansible/roles/x/tasks/main.yml", "---\n# changed\n")
        self.git("commit", "-qam", "role")
        self.assertEqual(self.check().returncode, 1)

    def test_role_change_with_entry_passes(self):
        self.write("ansible/roles/x/tasks/main.yml", "---\n# changed\n")
        self.write("UPGRADING.md", "## 2026-12-05 — Two\n\nAuto-apply: yes\n\n## 2026-12-04 — One\n\nAuto-apply: yes\n")
        self.git("commit", "-qam", "role")
        r = self.check()
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_renovate_branch_exempt(self):
        self.write("ansible/roles/x/tasks/main.yml", "---\n# digest\n")
        self.git("commit", "-qam", "pin")
        self.assertEqual(self.check("renovate/digests").returncode, 0)

    def test_docs_change_needs_no_entry(self):
        self.write("docs/x.md", "x\n")
        self.write("ansible/roles/x/files/test_x.sh", "x\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "docs")
        self.assertEqual(self.check().returncode, 0)

    def test_unclassified_entry_fails(self):
        self.write("UPGRADING.md", "## 2026-12-05 — Two\n\n## 2026-12-04 — One\n\nAuto-apply: yes\n")
        self.git("commit", "-qam", "notes")
        self.assertEqual(self.check().returncode, 1)


if __name__ == "__main__":
    unittest.main()
