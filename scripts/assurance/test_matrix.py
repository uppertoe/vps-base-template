#!/usr/bin/env python3
"""Tests for scripts/assurance/matrix.py: the page matches its registers, a
missing evidence path, an unknown field and the forbidden word are refused,
and the gateway's register is counted when it exists and marked pending when
it does not.

Run: python3 scripts/assurance/test_matrix.py
"""
import importlib.util
import json
import os
import shutil
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("matrix", os.path.join(HERE, "matrix.py"))
matrix = importlib.util.module_from_spec(spec)
spec.loader.exec_module(matrix)


class MatrixTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.saved = (matrix.COMPONENTS, matrix.EXTERNAL)
        self.components = os.path.join(self.tmp, "components.yaml")
        self.external = os.path.join(self.tmp, "external.json")
        shutil.copy(self.saved[0], self.components)
        shutil.copy(self.saved[1], self.external)
        matrix.COMPONENTS, matrix.EXTERNAL = self.components, self.external

    def tearDown(self):
        matrix.COMPONENTS, matrix.EXTERNAL = self.saved
        shutil.rmtree(self.tmp)

    def edit(self, old, new):
        with open(self.components, encoding="utf-8") as f:
            s = f.read()
        self.assertIn(old, s)
        with open(self.components, "w", encoding="utf-8") as f:
            f.write(s.replace(old, new, 1))

    def test_committed_page_is_current(self):
        matrix.COMPONENTS, matrix.EXTERNAL = self.saved
        with open(matrix.PAGE, encoding="utf-8") as f:
            self.assertEqual(f.read(), matrix.render())

    def test_rule_map_numbers_are_filled_in(self):
        fields = matrix.cis_fields()
        self.assertIn(f"each of the {fields['cis_total']} rules", matrix.render())

    def test_missing_evidence_path_is_refused(self):
        self.edit("- ansible/cis/rule-map.tsv", "- ansible/cis/no-such-file.tsv")
        with self.assertRaisesRegex(matrix.MatrixError, "no-such-file"):
            matrix.render()

    def test_unknown_field_is_refused(self):
        self.edit("{cis_excepted}", "{cis_nonsense}")
        with self.assertRaisesRegex(matrix.MatrixError, "cis_nonsense"):
            matrix.render()

    def test_forbidden_word_is_refused(self):
        self.edit("standard: Restore drills and rebuild drills", "standard: Certified restore drills")
        with self.assertRaisesRegex(matrix.MatrixError, "forbidden"):
            matrix.render()

    def test_gateway_register_counted_or_pending(self):
        with open(self.external, "w", encoding="utf-8") as f:
            json.dump({"gateway": {"commit": "a" * 40}}, f)
        self.assertIn("Pending: the gateway's ASVS register", matrix.render())
        with open(self.external, "w", encoding="utf-8") as f:
            json.dump({"gateway": {"commit": "a" * 40, "statuses": {"automated": 7, "reviewed": 2, "fail": 1}}}, f)
        page = matrix.render()
        self.assertIn("7 of the 10 requirements", page)
        self.assertIn("2 requirements reviewed by a person; the rest are 1 fail", page)

    def test_register_entries_found_wherever_they_sit(self):
        doc = {"version": "5.0.0", "requirements": [{"id": "V1.1.1", "status": "automated"}, {"id": "x"}]}
        self.assertEqual(len(matrix.asvs_entries(doc)), 1)
        self.assertEqual(len(matrix.asvs_entries([{"status": "reviewed"}])), 1)


if __name__ == "__main__":
    unittest.main()
