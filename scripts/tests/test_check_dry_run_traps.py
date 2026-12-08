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

    UNIT_ROLE = """
        - name: Install the timer
          ansible.builtin.copy:
            src: x.timer
            dest: /etc/systemd/system/x.timer
        - name: Enable the timer
          ansible.builtin.systemd:
            name: x.timer
            enabled: true
            state: started
    """

    def test_enabling_a_unit_the_role_installs_is_a_trap(self):
        found = run(self.UNIT_ROLE)
        self.assertEqual(len(found), 1)
        self.assertIn("x.timer", found[0])

    def test_a_loop_of_templated_units_is_a_trap(self):
        self.assertEqual(len(run("""
            - name: Install
              ansible.builtin.template:
                src: "{{ item }}.j2"
                dest: "/etc/systemd/system/{{ item }}"
              loop: [y.service, y.timer]
            - name: Enable
              ansible.builtin.systemd:
                name: "{{ item }}"
                enabled: "{{ on | bool }}"
              loop: [y.timer]
        """)), 1)

    def test_a_check_mode_guard_clears_an_enable(self):
        self.assertEqual(run(self.UNIT_ROLE + """
          register: e
          failed_when: >-
            e.failed | default(false) and not (ansible_check_mode and
            'Could not find the requested service' in (e.msg | default('')))
        """), [])

    def test_disabling_or_a_unit_the_role_does_not_install_is_not_a_trap(self):
        self.assertEqual(run("""
            - name: Install
              ansible.builtin.copy:
                src: x.timer
                dest: /etc/systemd/system/x.timer
            - name: Disable
              ansible.builtin.systemd:
                name: x.timer
                enabled: false
                state: stopped
            - name: A packaged unit
              ansible.builtin.systemd:
                name: ssh.service
                enabled: true
            - name: A drop-in is not the unit
              ansible.builtin.copy:
                src: d.conf
                dest: /etc/systemd/system/p.service.d/d.conf
            - name: Enable the packaged unit
              ansible.builtin.systemd:
                name: p.service
                enabled: true
        """), [])

    DIR_ROLE = """
        - name: Make the directory
          ansible.builtin.file:
            path: /usr/local/lib/x
            state: directory
          register: made
    """

    def test_a_download_into_a_directory_the_role_makes_is_a_trap(self):
        found = run(self.DIR_ROLE + """
        - name: Download
          ansible.builtin.get_url:
            url: https://example.invalid/x.tgz
            dest: /usr/local/lib/x/x.tgz
        """)
        self.assertEqual(len(found), 1)
        self.assertIn("get_url", found[0])

    def test_a_download_beside_a_templated_directory_is_a_trap(self):
        self.assertEqual(len(run("""
            - name: Make the directory
              ansible.builtin.file:
                path: "{{ x_dir }}"
                state: directory
            - name: Download
              ansible.builtin.get_url:
                url: https://example.invalid/x.tgz
                dest: "{{ x_dir }}.tar.gz"
            - name: Unpack
              ansible.builtin.unarchive:
                src: "{{ x_dir }}.tar.gz"
                dest: "{{ x_dir }}"
                remote_src: true
        """)), 2)

    def test_a_check_mode_guard_clears_a_download(self):
        self.assertEqual(run(self.DIR_ROLE + """
        - name: Download
          ansible.builtin.get_url:
            url: https://example.invalid/x.tgz
            dest: /usr/local/lib/x/x.tgz
          when: not (ansible_check_mode and made is changed)
        """), [])

    def test_a_block_guard_clears_a_download(self):
        self.assertEqual(run(self.DIR_ROLE + """
        - name: Fetch
          when: not ansible_check_mode
          block:
            - name: Download
              ansible.builtin.get_url:
                url: https://example.invalid/x.tgz
                dest: /usr/local/lib/x/x.tgz
        """), [])

    def test_a_directory_made_by_another_role_or_a_path_not_made_is_not_a_trap(self):
        self.assertEqual(run(self.DIR_ROLE + """
        - name: Download elsewhere
          ansible.builtin.get_url:
            url: https://example.invalid/x.tgz
            dest: /usr/local/lib/other/x.tgz
        - name: Download before the directory exists in this role's order
          ansible.builtin.get_url:
            url: https://example.invalid/y
            dest: /etc/y
        """), [])

    def test_copy_template_and_lineinfile_with_create_are_not_traps(self):
        self.assertEqual(run(self.DIR_ROLE + """
        - name: Copy
          ansible.builtin.copy:
            dest: /usr/local/lib/x/a
            content: a
        - name: Line
          ansible.builtin.lineinfile:
            path: /usr/local/lib/x/b
            line: b
            create: true
        - name: Link
          ansible.builtin.file:
            src: /usr/local/lib/x/a
            dest: /usr/local/lib/x/c
            state: link
        """), [])

    def test_a_task_that_reads_or_sets_mode_on_a_file_the_role_writes_is_a_trap(self):
        found = run("""
            - name: Write
              ansible.builtin.command: make-key -o /etc/k/key
              args:
                creates: /etc/k/key
            - name: Restrict
              ansible.builtin.file:
                path: /etc/k/key
                mode: "0400"
            - name: Read
              ansible.builtin.slurp:
                src: /etc/k/key
            - name: Edit
              ansible.builtin.lineinfile:
                path: /etc/k/key
                line: x
        """)
        self.assertEqual(len(found), 3)

    def test_a_forgiven_read_or_a_file_with_state_directory_is_not_a_trap(self):
        self.assertEqual(run("""
            - name: Write
              ansible.builtin.copy:
                dest: /etc/k/key
                content: x
            - name: Read
              ansible.builtin.slurp:
                src: /etc/k/key
              failed_when: false
            - name: Edit
              ansible.builtin.lineinfile:
                path: /etc/k/key
                line: x
              failed_when: >-
                r.failed | default(false) and not (ansible_check_mode and 'does not exist' in r.msg)
            - name: Directory
              ansible.builtin.file:
                path: /etc/k/key
                state: directory
                mode: "0700"
        """), [])

    def test_a_command_in_a_directory_the_role_makes_is_a_trap(self):
        found = run(self.DIR_ROLE + """
        - name: Build
          ansible.builtin.command: make
          args:
            chdir: /usr/local/lib/x
        """)
        self.assertEqual(len(found), 1)
        self.assertIn("chdir", found[0])

    def test_a_file_owner_the_role_creates_is_a_trap(self):
        found = run("""
            - name: Account
              ansible.builtin.user:
                name: svc
            - name: Own
              ansible.builtin.file:
                path: /var/lib/svc
                owner: svc
        """)
        self.assertEqual(len(found), 1)
        self.assertIn("svc", found[0])

    STAT_ROLE = """
        - name: Stage
          ansible.builtin.get_url:
            url: https://example.invalid/x
            dest: /usr/local/sbin/.x.staged
        - name: Hash
          ansible.builtin.stat:
            path: /usr/local/sbin/.x.staged
          register: staged
    """

    def test_an_assert_on_a_stat_of_a_file_the_role_writes_is_a_trap(self):
        found = run(self.STAT_ROLE + """
        - name: Check
          ansible.builtin.assert:
            that: staged.stat.checksum == 'abc'
        """)
        self.assertEqual(len(found), 1)
        self.assertIn("staged", found[0])

    def test_a_guard_that_names_check_mode_clears_a_stat_assert(self):
        self.assertEqual(run(self.STAT_ROLE + """
        - name: Check
          ansible.builtin.assert:
            that: staged.stat.checksum == 'abc'
          when: not ansible_check_mode or staged.stat.exists
        """), [])

    def test_a_stat_of_a_file_the_role_does_not_write_is_not_a_trap(self):
        self.assertEqual(run("""
            - name: Hash
              ansible.builtin.stat:
                path: /etc/other
              register: other
            - name: Check
              ansible.builtin.assert:
                that: other.stat.exists
        """), [])

    def test_a_remote_copy_of_a_file_the_role_writes_is_a_trap(self):
        found = run(self.STAT_ROLE + """
        - name: Install
          ansible.builtin.copy:
            src: /usr/local/sbin/.x.staged
            dest: /usr/local/sbin/x
            remote_src: true
        """)
        self.assertEqual(len(found), 1)
        self.assertIn("remote_src", found[0])

    def test_the_web_flow_key_read_runs_in_a_dry_run_and_its_assert_waits_for_the_file(self):
        """The 2026-12-08 markbot failure: the key check read nothing in --check."""
        import yaml

        path = os.path.join(HERE, "..", "..", "ansible/roles/deploy-user/tasks/main.yml")
        with open(path, encoding="utf-8") as fh:
            data = yaml.load(fh, Loader=traps.Loader)
        flat = []
        traps.walk(data, path, None, [], flat)
        tasks = [t for _, t, _, _ in flat]
        read = next(t for t in tasks if t.get("register") == "webflow_fprs")
        self.assertIs(read.get("check_mode"), False)
        check = next(t for t in tasks if "ansible.builtin.assert" in t and "webflow_fprs" in str(t))
        self.assertIn("webflow_fprs.rc == 0", str(check["when"]))
        engine = next(t for t in tasks if t.get("name") == "The staged engine matches deployd/SHA256SUMS")
        self.assertIn("ansible_check_mode", str(engine["when"]))
        install = next(t for t in tasks if t.get("name") == "Install the engine")
        self.assertIn("ansible_check_mode", str(install["when"]))

    def test_the_scaffold_has_no_traps(self):
        self.assertEqual(traps.find_traps(os.path.abspath(os.path.join(HERE, "..", ".."))), [])


if __name__ == "__main__":
    unittest.main()
