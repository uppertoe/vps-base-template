#!/usr/bin/env python3
"""Tests for vps-pam-normalise-faillock. Run: python3 ansible/roles/baseline-hardening/files/test_vps_pam_normalise_faillock.py

Each test copies a fixture into a temporary directory and points the script
at the copy, so nothing needs root.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "vps-pam-normalise-faillock")
FIXTURES = os.path.join(HERE, "pam-fixtures")


def fixture(name):
    with open(os.path.join(FIXTURES, name)) as f:
        return f.read()


class NormaliseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "common-auth")
        self.backup = os.path.join(self.tmp.name, "backup")

    def tearDown(self):
        self.tmp.cleanup()

    def run_script(self, *extra):
        return subprocess.run(
            [sys.executable, SCRIPT, "--path", self.path, "--backup-dir", self.backup, *extra],
            capture_output=True, text=True)

    def run_on(self, name, *extra):
        shutil.copy(os.path.join(FIXTURES, name), self.path)
        return self.run_script(*extra)

    def read(self):
        with open(self.path) as f:
            return f.read()

    def test_rch_file_loses_the_duplicate_and_lands_on_permit(self):
        r = self.run_on("common-auth.rch")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "changed"), r.stderr)
        text = self.read()
        self.assertEqual(text.count("pam_faillock.so authfail"), 1)
        self.assertEqual(text.count("pam_faillock.so preauth"), 1)
        self.assertIn("success=2", text)
        self.assertNotIn("success=3", text)
        self.assertIn("# end of pam-auth-update config", text)

    def test_previous_file_is_kept(self):
        self.run_on("common-auth.rch")
        with open(os.path.join(self.backup, "common-auth.previous")) as f:
            self.assertEqual(f.read(), fixture("common-auth.rch"))

    def test_second_run_changes_nothing(self):
        self.run_on("common-auth.rch")
        first = self.read()
        r = self.run_script()
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "unchanged"))
        self.assertEqual(self.read(), first)

    def test_clean_shape_is_left_alone(self):
        r = self.run_on("common-auth.clean")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "unchanged"), r.stderr)
        self.assertEqual(self.read(), fixture("common-auth.clean"))
        self.assertFalse(os.path.exists(self.backup))

    def test_a_wrong_jump_is_counted_again(self):
        r = self.run_on("common-auth.wrong-jump")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("success=2", self.read())

    def test_missing_preauth_is_refused_and_left_alone(self):
        r = self.run_on("common-auth.no-preauth")
        self.assertEqual(r.returncode, 3)
        self.assertEqual(self.read(), fixture("common-auth.no-preauth"))
        self.assertFalse(os.path.exists(self.backup))

    def test_dry_run_reports_but_writes_nothing(self):
        r = self.run_on("common-auth.rch", "--dry-run")
        self.assertEqual(r.stdout.strip(), "changed")
        self.assertEqual(self.read(), fixture("common-auth.rch"))
        self.assertFalse(os.path.exists(self.backup))

    def test_unknown_module_is_refused(self):
        with open(self.path, "w") as f:
            f.write(fixture("common-auth.rch") + "auth\toptional\tpam_sss.so\n")
        self.assertEqual(self.run_script().returncode, 2)

    def test_no_permit_after_unix_is_refused(self):
        with open(self.path, "w") as f:
            f.write("auth requisite pam_faillock.so preauth\n"
                    "auth [success=1 default=ignore] pam_unix.so\n"
                    "auth [default=die] pam_faillock.so authfail\n"
                    "auth [default=die] pam_faillock.so authfail\n"
                    "auth requisite pam_deny.so\n")
        self.assertEqual(self.run_script().returncode, 2)


if __name__ == "__main__":
    unittest.main()
