#!/usr/bin/env python3
"""Tests for scripts/check-feature-register.py (run: python3 scripts/tests/test_check_feature_register.py)."""

import importlib.util
import os
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("register", os.path.join(HERE, "..", "check-feature-register.py"))
register = importlib.util.module_from_spec(spec)
spec.loader.exec_module(register)

HEAD = "## Machine\n\n| Feature | State | What it is | Evidence |\n|---|---|---|---|\n"


def tree(rows, files=("scripts/a.py", "scripts/tests/test_a.py", "design-docs/decisions/x.md")):
    root = tempfile.mkdtemp()
    for rel in files:
        full = os.path.join(root, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        open(full, "w").close()
    os.makedirs(os.path.join(root, "design-docs"), exist_ok=True)
    with open(os.path.join(root, "design-docs", "register.md"), "w") as f:
        f.write(HEAD + rows)
    return root


def run(rows, **kw):
    kw.setdefault("offline", True)
    return register.check(tree(rows), **kw)


class CheckRegister(unittest.TestCase):
    def test_valid_rows_pass(self):
        errors, _ = run(
            "| Rings | built | Staged release. | `scripts/a.py`; `scripts/tests/test_a.py` |\n"
            "| Spend cap | accepted | A cap. | `design-docs/decisions/x.md#the-decision` |\n"
            "| Hooks | in progress | Hooks. | `vps-base-template#305` |\n"
            "| Old | declined/superseded | Gone. | `design-docs/decisions/x.md` |\n"
        )
        self.assertEqual(errors, [])

    def test_missing_path_is_refused(self):
        errors, _ = run("| A | accepted | x. | `design-docs/nope.md` |\n")
        self.assertEqual(len(errors), 1)
        self.assertIn("does not exist", errors[0])

    def test_built_needs_code_and_test(self):
        errors, _ = run("| A | built | x. | `scripts/a.py` |\n| B | built | x. | `scripts/tests/test_a.py` |\n")
        self.assertEqual(len(errors), 2)

    def test_untested_code_is_its_own_state(self):
        errors, _ = run("| A | built, untested | x. | `scripts/a.py` |\n| B | built, untested | x. | nothing |\n")
        self.assertEqual(len(errors), 1)

    def test_in_progress_needs_a_pull_request(self):
        errors, _ = run("| A | in progress | x. | `scripts/a.py` |\n")
        self.assertIn("pull request", errors[0])

    def test_unknown_state_duplicate_and_no_evidence(self):
        errors, _ = run(
            "| A | done | x. | `scripts/a.py` |\n"
            "| B | idea | x. | `scripts/a.py` |\n"
            "| B | idea | x. | `scripts/a.py` |\n"
            "| C | idea | x. | nothing |\n"
        )
        self.assertEqual(len(errors), 3)

    def test_owner_decision_warns_and_cannot_make_built(self):
        errors, warnings = run(
            "| A | accepted | x. | `owner-decision:2026-12-09` |\n| B | built | x. | `owner-decision:2026-12-09` |\n"
        )
        self.assertEqual(len(warnings), 2)
        self.assertEqual(len(errors), 1)

    def test_other_repository_paths_use_the_sibling_checkout(self):
        sib = tempfile.mkdtemp()
        os.makedirs(os.path.join(sib, "vps-app-kit", "kit"))
        open(os.path.join(sib, "vps-app-kit", "kit", "a.go"), "w").close()
        errors, _ = run(
            "| A | accepted | x. | `vps-app-kit:kit/a.go` |\n| B | accepted | x. | `vps-app-kit:kit/b.go` |\n",
            offline=False,
            sibling_root=sib,
        )
        self.assertEqual(len(errors), 1)
        self.assertIn("b.go", errors[0])

    def test_remote_lookup_reads_one_tree_per_repository(self):
        reads = []

        def tree(repo):
            reads.append(repo)
            return {"kit/a.go"}

        def fetch(url):
            return url.endswith("/9")

        errors, _ = run(
            "| A | accepted | x. | `vps-app-kit:kit/a.go` |\n"
            "| B | accepted | x. | `vps-app-kit:kit/b.go` |\n"
            "| C | in progress | x. | `vps-app-kit#9` |\n"
            "| D | in progress | x. | `vps-app-kit#8` |\n",
            offline=False,
            fetch=fetch,
            tree=tree,
        )
        self.assertEqual(reads, ["vps-app-kit"])
        self.assertEqual(len(errors), 2)
        self.assertTrue(any("b.go" in e for e in errors))
        self.assertTrue(any("#8" in e for e in errors))

    def test_unreadable_repository_warns_without_failing(self):
        errors, warnings = run(
            "| A | accepted | x. | `induction:cmd/a.go` |\n", offline=False, tree=lambda repo: None
        )
        self.assertEqual(errors, [])
        self.assertEqual(len(warnings), 1)

    def test_unknown_repository_is_refused(self):
        errors, _ = run("| A | in progress | x. | `nosuch#1` |\n")
        self.assertIn("unknown repository", errors[0])


if __name__ == "__main__":
    unittest.main()
