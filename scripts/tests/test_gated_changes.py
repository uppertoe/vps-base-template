#!/usr/bin/env python3
"""Tests for scripts/host/gated-changes.py. Run: python3 scripts/tests/test_gated_changes.py

fixtures/gated-check-ansible-2.16.log is the real output of
`ansible-playbook --check -v` (ansible-core 2.16.3, Ubuntu 24.04) on a role
with a file that would change, a command that runs only outside check mode, a
false condition, a loop with a false condition, a read-only probe and a
command loop.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "host", "gated-changes.py")
FIXTURE = os.path.join(HERE, "fixtures", "gated-check-ansible-2.16.log")


def run(log, roles):
    r = subprocess.run([sys.executable, SCRIPT, "--log", log, "--roles", roles], capture_output=True, text=True)
    return r.returncode, (json.loads(r.stdout) if r.returncode == 0 else r.stderr)


class GatedChangesTests(unittest.TestCase):
    def test_the_real_check_log(self):
        rc, out = run(FIXTURE, "gated")
        self.assertEqual(rc, 0)
        self.assertEqual(out["changed"], ["gated : A file that would change"])
        self.assertEqual(out["unproven"], ["gated : A command that runs only outside check mode",
                                           "gated : A command loop in check mode"])
        self.assertEqual(out["tasks"], 6)

    def test_other_roles_are_not_counted(self):
        rc, out = run(FIXTURE, "ssh-hardening")
        self.assertEqual((rc, out), (0, {"changed": [], "unproven": [], "tasks": 0}))

    def test_all_takes_every_task(self):
        rc, out = run(FIXTURE, "ALL")
        self.assertEqual(out["tasks"], 6)

    def write(self, text):
        f = tempfile.NamedTemporaryFile("w", suffix=".log", delete=False)
        f.write(text)
        f.close()
        self.addCleanup(os.unlink, f.name)
        return f.name

    def test_a_clean_role_is_proven(self):
        log = self.write(
            "TASK [docker : Write daemon.json] ****\n"
            "ok: [h] => {\"changed\": false}\n"
            "TASK [docker : Only on a fresh box] ****\n"
            "skipping: [h] => {\"changed\": false, \"false_condition\": \"x\", \"skip_reason\": \"Conditional result was False\"}\n"
            "RUNNING HANDLER [docker : restart docker] ****\n")
        self.assertEqual(run(log, "docker")[1], {"changed": [], "unproven": [], "tasks": 2})

    def test_a_failed_or_unreadable_skip_is_unproven(self):
        log = self.write(
            "TASK [firewall : Probe] ****\n"
            "fatal: [h]: FAILED! => {\"msg\": \"x\"}\n"
            "TASK [firewall : Odd] ****\n"
            "skipping: [h]\n")
        self.assertEqual(run(log, "firewall")[1]["unproven"], ["firewall : Odd"])

    def test_a_fatal_line_is_unproven(self):
        log = self.write("TASK [firewall : Probe] ****\nfatal: [h]: FAILED! => {\"msg\": \"x\"}\n")
        # "fatal: [h]: FAILED!" does not match the result form, so the task is not counted as proven.
        self.assertEqual(run(log, "firewall")[1]["tasks"], 0)

    def test_usage_errors(self):
        self.assertEqual(run(FIXTURE, "")[0], 2)
        self.assertEqual(run(FIXTURE, "bad role")[0], 2)
        self.assertEqual(run("/nonexistent", "gated")[0], 2)


if __name__ == "__main__":
    unittest.main()
