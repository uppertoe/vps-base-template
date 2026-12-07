#!/usr/bin/env python3
"""Tests for scripts/check-dry-run-traps.py, on small role fixtures.

Run: python3 scripts/tests/test_check_dry_run_traps.py
"""

import importlib.util
import os
import tempfile
import textwrap
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("traps", os.path.join(HERE, "..", "check-dry-run-traps.py"))
traps = importlib.util.module_from_spec(spec)
spec.loader.exec_module(traps)


def run(tasks_yaml):
    with tempfile.TemporaryDirectory() as root:
        os.makedirs(os.path.join(root, "ansible/roles/r/tasks"))
        with open(os.path.join(root, "ansible/roles/r/tasks/main.yml"), "w", encoding="utf-8") as fh:
            fh.write(textwrap.dedent(tasks_yaml))
        return traps.find_traps(root)


class DryRunTraps(unittest.TestCase):
    def test_assert_on_a_skipped_shell_is_a_trap(self):
        found = run("""
            - name: Read
              ansible.builtin.shell: cat /etc/x
              register: x
              changed_when: false
            - name: Check
              ansible.builtin.assert:
                that: x.stdout_lines | length > 0
        """)
        self.assertEqual(len(found), 1)
        self.assertIn("reads x", found[0])

    def test_check_mode_false_clears_it(self):
        self.assertEqual(run("""
            - name: Read
              ansible.builtin.command: cat /etc/x
              register: x
              check_mode: false
            - name: Check
              ansible.builtin.fail:
                msg: empty
              when: x.stdout | length == 0
        """), [])

    def test_check_mode_false_on_the_block_clears_it(self):
        self.assertEqual(run("""
            - name: Probes
              check_mode: false
              block:
                - name: Read
                  ansible.builtin.command: cat /etc/x
                  register: x
            - name: Check
              ansible.builtin.assert:
                that: x.rc == 0
        """), [])

    def test_a_check_mode_guard_clears_it(self):
        self.assertEqual(run("""
            - name: Change
              ansible.builtin.command: update-grub
              register: g
            - name: Read back
              block:
                - name: Check
                  ansible.builtin.assert:
                    that: g.rc == 0
              when: not ansible_check_mode
        """), [])

    def test_failed_when_on_another_task_is_a_trap(self):
        found = run("""
            - name: Read
              ansible.builtin.command: cat /etc/x
              register: x
            - name: Use
              ansible.builtin.command: echo
              failed_when: x.rc != 0
        """)
        self.assertEqual(len(found), 1)

    def test_own_failed_when_and_stat_are_not_traps(self):
        self.assertEqual(run("""
            - name: Run
              ansible.builtin.command: vps-trim apply
              register: t
              failed_when: t.rc not in [0, 3]
            - name: Look
              ansible.builtin.stat:
                path: /etc/x
              register: s
            - name: Check
              ansible.builtin.assert:
                that: s.stat.exists
        """), [])

    def test_the_scaffold_has_no_traps(self):
        self.assertEqual(traps.find_traps(os.path.abspath(os.path.join(HERE, "..", ".."))), [])


if __name__ == "__main__":
    unittest.main()
