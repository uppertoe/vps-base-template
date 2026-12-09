#!/usr/bin/env python3
"""Tests for scripts/check-design-docs.py (run: python3 scripts/tests/test_check_design_docs.py)."""

import importlib.util
import os
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("designdocs", os.path.join(HERE, "..", "check-design-docs.py"))
designdocs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(designdocs)


def tree(files):
    root = tempfile.mkdtemp()
    for rel, text in files.items():
        full = os.path.join(root, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as f:
            f.write(text)
    return root


class CheckDesignDocs(unittest.TestCase):
    def test_valid_pages_pass(self):
        root = tree(
            {
                "design-docs/a.md": "---\ntitle: 'Caddy: kept'\nweight: 1\n---\nBody: with a colon.\n",
                "design-docs/sub/b.md": "No front matter here.\n",
                "docs/outside.md": "---\ntitle: bad: yaml\n---\n",
            }
        )
        self.assertEqual(designdocs.check(root), [])

    def test_unquoted_colon_names_file_and_line(self):
        root = tree(
            {
                "design-docs/decisions/x.md": "---\ntitle: Keeping Caddy and the bridge: nginx declined\nweight: 10\n---\nBody\n",
            }
        )
        bad = designdocs.check(root)
        self.assertEqual(len(bad), 1)
        self.assertTrue(bad[0].startswith("design-docs/decisions/x.md:2:"), bad[0])
        self.assertIn("not valid YAML", bad[0])

    def test_error_on_a_later_line_reports_that_line(self):
        root = tree({"design-docs/y.md": "---\ntitle: Fine\nsummary: A thing: and another\n---\n"})
        self.assertTrue(designdocs.check(root)[0].startswith("design-docs/y.md:3:"))

    def test_front_matter_must_be_a_mapping(self):
        root = tree({"design-docs/z.md": "---\n- one\n- two\n---\n"})
        self.assertIn("mapping", designdocs.check(root)[0])

    def test_main_exit_codes(self):
        good = tree({"design-docs/a.md": "---\ntitle: ok\n---\n"})
        bad = tree({"design-docs/a.md": "---\ntitle: a: b\n---\n"})
        self.assertEqual(designdocs.main(["x", good]), 0)
        self.assertEqual(designdocs.main(["x", bad]), 1)


if __name__ == "__main__":
    unittest.main()
