#!/usr/bin/env python3
"""A failed site play gives back its own site-play lock; a new pin set holds
its collections.

1. Both site plays run every role inside one block whose rescue imports
   ansible/tasks/site-play-failed.yml, and that file, run for real by
   ansible-playbook with a stand-in for the lock release, releases the lock
   and still fails the play when a role fails, when a handler fails, and
   under a --tags filter; a play that succeeds never reaches it.
2. The host-apply role installs the collections into a new pin set with a
   clean environment (env -i, the set's own collection path and -p), checks
   every pinned version and resolves the site play's modules before the set
   is marked complete, and reinstalls a set that is marked complete but lacks
   a collection.

Run: python3 scripts/tests/test_site_play_rescue.py (part 1's play needs
ansible-playbook on PATH and is skipped without it).
"""

import os
import shutil
import subprocess
import tempfile
import textwrap
import unittest

import yaml

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
FAILED = os.path.join(ROOT, "ansible", "tasks", "site-play-failed.yml")


class Loader(yaml.SafeLoader):
    pass


Loader.add_multi_constructor("!", lambda loader, suffix, node: None)


def load(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return yaml.load(fh, Loader=Loader)


class SitePlayShape(unittest.TestCase):
    def test_every_role_runs_inside_the_rescued_block(self):
        roles_dir = os.path.join(ROOT, "ansible", "roles")
        for play_file in ("ansible/site-quick.yml", "ansible/site-first-run.yml"):
            play = load(play_file)[0]
            self.assertNotIn("roles", play, f"{play_file}: roles: runs outside the rescued block")
            self.assertTrue(play.get("force_handlers"), play_file)
            tasks = play["tasks"]
            self.assertEqual(len(tasks), 1, f"{play_file}: only the rescued block belongs in tasks:")
            block = tasks[0]
            imported = [t["ansible.builtin.import_role"]["name"] for t in block["block"]
                        if "ansible.builtin.import_role" in t]
            self.assertGreater(len(imported), 5, play_file)
            for name in imported:
                self.assertTrue(os.path.isdir(os.path.join(roles_dir, name)), f"{play_file}: {name}")
            self.assertIn("ansible.builtin.meta", block["block"][-1], f"{play_file}: the block must end by flushing handlers")
            rescue = block["rescue"]
            self.assertEqual([t.get("ansible.builtin.import_tasks") for t in rescue], ["tasks/site-play-failed.yml"], play_file)
            self.assertIn("always", rescue[0].get("tags", []), play_file)
            post = [t.get("ansible.builtin.import_tasks") for t in play["post_tasks"]]
            self.assertEqual(post[-1], "tasks/site-lock-release.yml", play_file)


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not installed")
class RescueRuns(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.d, "tasks"))
        os.makedirs(os.path.join(self.d, "roles", "r", "tasks"))
        os.makedirs(os.path.join(self.d, "roles", "r", "handlers"))
        shutil.copy(FAILED, os.path.join(self.d, "tasks"))
        self.marker = os.path.join(self.d, "released")
        with open(os.path.join(self.d, "tasks", "site-lock-release.yml"), "w") as fh:
            fh.write(textwrap.dedent(f"""\
                - name: Release the site-play lock (stand-in)
                  ansible.builtin.copy:
                    dest: {self.marker}
                    content: "{{{{ site_lock.stdout }}}}"
                  check_mode: false
                  when: (site_lock.stdout | default('')).startswith('acquired ')
                """))
        with open(os.path.join(self.d, "roles", "r", "tasks", "main.yml"), "w") as fh:
            fh.write(textwrap.dedent("""\
                - name: Change something
                  ansible.builtin.command: "true"
                  notify: Handler
                - name: Fail with a secret
                  ansible.builtin.fail:
                    msg: the token s3cr3t-value
                  no_log: true
                  when: secret_fails | bool
                - name: Fail part-way
                  ansible.builtin.fail:
                    msg: the original error
                  when: role_fails | bool
                """))
        with open(os.path.join(self.d, "roles", "r", "handlers", "main.yml"), "w") as fh:
            fh.write(textwrap.dedent("""\
                - name: Handler
                  ansible.builtin.debug:
                    msg: handler ran
                  failed_when: handler_fails | bool
                """))
        # The site plays' own structure around a stand-in role.
        site = load("ansible/site-quick.yml")[0]
        rescue = site["tasks"][0]["rescue"]
        play = [{
            "hosts": "localhost", "gather_facts": False, "force_handlers": True,
            "vars": {"role_fails": True, "handler_fails": False, "secret_fails": False},
            "pre_tasks": [{"name": "Take the lock (stand-in)", "ansible.builtin.command": "echo acquired 0123",
                           "register": "site_lock", "changed_when": False, "check_mode": False, "tags": ["always"]}],
            "tasks": [{"name": "Apply the roles", "block": [
                {"name": "Apply r", "ansible.builtin.import_role": {"name": "r"}, "tags": ["r"]},
                {"name": "Flush", "ansible.builtin.meta": "flush_handlers"}], "rescue": rescue}],
            "post_tasks": [{"name": "Released at the end", "ansible.builtin.import_tasks": "tasks/site-lock-release.yml",
                            "tags": ["always"]}],
        }]
        with open(os.path.join(self.d, "play.yml"), "w") as fh:
            yaml.safe_dump(play, fh, sort_keys=False)
        with open(os.path.join(self.d, "ansible.cfg"), "w") as fh:
            fh.write("[defaults]\nroles_path = roles\n")

    def tearDown(self):
        shutil.rmtree(self.d)

    def run_play(self, *args):
        env = dict(os.environ, ANSIBLE_CONFIG=os.path.join(self.d, "ansible.cfg"), ANSIBLE_NOCOLOR="1")
        return subprocess.run(["ansible-playbook", "-c", "local", "-i", "localhost,", "play.yml", *args],
                              cwd=self.d, env=env, capture_output=True, text=True)

    def test_a_failed_role_releases_the_lock_and_fails_the_play(self):
        r = self.run_play()
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertTrue(os.path.exists(self.marker), r.stdout)
        self.assertIn("handler ran", r.stdout)
        self.assertIn("Fail part-way failed: the original error", r.stdout)

    def test_a_failed_handler_still_releases_the_lock(self):
        r = self.run_play("-e", "handler_fails=true")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertTrue(os.path.exists(self.marker), r.stdout)

    def test_a_tag_filter_still_releases_the_lock(self):
        r = self.run_play("--tags", "r")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertTrue(os.path.exists(self.marker), r.stdout)

    def test_a_dry_run_releases_the_lock(self):
        r = self.run_play("--check")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertTrue(os.path.exists(self.marker), r.stdout)

    def test_a_no_log_failure_is_not_repeated(self):
        r = self.run_play("-e", "secret_fails=true")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertTrue(os.path.exists(self.marker), r.stdout)
        self.assertIn("Fail with a secret failed: the message is hidden because the task is no_log", r.stdout)
        # Newer ansible-core prints a failed fail task's own message in its
        # error header whatever no_log says; what matters here is the rescue's
        # line, which vps-host-apply sends on.
        rescue_out = r.stdout.split("TASK [Fail the play with the original error]", 1)[1]
        self.assertNotIn("s3cr3t-value", rescue_out)

    def test_a_successful_play_does_not_reach_the_rescue(self):
        r = self.run_play("-e", "role_fails=false")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertNotIn("Fail the play with the original error", r.stdout)
        self.assertTrue(os.path.exists(self.marker), r.stdout)  # the post_task released it


class PinSetCollections(unittest.TestCase):
    def setUp(self):
        self.tasks = load("ansible/roles/host-apply/tasks/main.yml")
        self.install = next(t for t in self.tasks if t.get("name") == "Install the pinned Ansible")
        self.names = [t.get("name") for t in self.install["block"]]

    def task(self, name):
        return next(t for t in self.install["block"] if t.get("name") == name)

    def test_the_galaxy_install_sees_only_the_new_set(self):
        argv = self.task("Install the collections from the downloaded files")["ansible.builtin.command"]["argv"]
        self.assertEqual(argv[:2], ["/usr/bin/env", "-i"])
        self.assertIn("ANSIBLE_COLLECTIONS_PATH={{ host_apply_dir }}/collections", argv)
        # A system Ansible's bundled collections in site-packages, which the
        # venv sees, also make ansible-galaxy skip (Molecule, 2026-12-07).
        self.assertIn("--force", argv)
        self.assertEqual(argv[argv.index("-p") + 1], "{{ host_apply_dir }}/collections")
        self.assertFalse(any(a.startswith("ANSIBLE_CONFIG=") for a in argv))

    def test_the_set_is_checked_before_it_is_marked_complete(self):
        done = self.names.index("Mark this pin set complete")
        for name in ("List the collections this pin set resolves",
                     "Refuse a pin set that lacks a pinned collection",
                     "Resolve the modules the site play uses with this pin set"):
            self.assertLess(self.names.index(name), done, name)
        listing = self.task("List the collections this pin set resolves")["ansible.builtin.command"]["argv"]
        self.assertEqual(listing[:2], ["/usr/bin/env", "-i"])
        # Only the set's own directory counts, not a collection seen elsewhere.
        check = yaml.safe_dump(self.task("Refuse a pin set that lacks a pinned collection"))
        self.assertIn("host_apply_dir ~ '/collections/ansible_collections'", check)
        names = [t.get("name") for t in self.tasks]
        self.assertLess(names.index("Install the pinned Ansible"), names.index("Point current at this pin set"))

    def test_a_complete_set_without_its_collections_is_installed_again(self):
        self.assertIn("host_apply_collection_manifests", self.install["when"])


if __name__ == "__main__":
    unittest.main()
