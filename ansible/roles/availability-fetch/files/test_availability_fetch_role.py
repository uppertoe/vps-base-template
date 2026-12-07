#!/usr/bin/env python3
"""The availability-fetch role: off by default and inert while off, its
settings checked, its unit sandboxed and unprivileged, and its bookkeeping
in place.

It reuses the monitor-collector role's test helpers, pointed at this role.
The dynamic parts run the role in --check mode on localhost with no become.

Run: python3 test_availability_fetch_role.py
"""

import configparser
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "monitor-collector", "files"))
import monitor_collector_testlib as lib  # noqa: E402

lib.ROLE = os.path.join(lib.ROOT, "ansible", "roles", "availability-fetch")
lib.UNIT = "availability-fetch"
lib.ENABLED = re.compile(r"\bavailability_fetch_enabled\b")
lib.NEGATED = re.compile(r"\bnot\s*\(?\s*availability_fetch_enabled\b|availability_fetch_enabled[^\n]*?(==|is)\s*(false|False|not\b)")

SECRETS = ("availability_fetch_endpoint_secret", "availability_fetch_bearer_token")


def is_stop_and_disable(row):
    if row["module"] not in ("systemd", "systemd_service", "service"):
        return False
    a = row["args"]
    return (a.get("name") == "availability-fetch.timer" and a.get("enabled") in (False, "false", "no")
            and a.get("state") in (None, "stopped") and not a.get("daemon_reload"))


class Switch(unittest.TestCase):
    def test_off_by_default_with_no_secrets(self):
        d = lib.defaults()
        self.assertIs(d["availability_fetch_enabled"], False)
        for k in SECRETS:
            self.assertEqual(d[k], "", f"{k} must default to empty")

    def test_every_host_change_waits_for_the_switch(self):
        before, after = lib.tasks_with_end_role()
        self.assertTrue(after, "the role must end early while switched off")
        loose = [r["task"].get("name") for r in before
                 if r["module"] in lib.WRITERS and not lib.guarded_on(r["when"]) and not is_stop_and_disable(r)]
        self.assertEqual(loose, [])
        for r in before:
            if r["module"] in ("assert", "fail"):
                self.assertTrue(lib.guarded_on(r["when"]), f"{r['task'].get('name')} runs while off")

    def test_stop_is_guarded_by_a_stat(self):
        rows = [r for r in lib.flatten() if is_stop_and_disable(r)]
        self.assertEqual(len(rows), 1)
        self.assertTrue(lib.guarded_off(rows[0]["when"]))
        self.assertTrue(any("timer_file.stat.exists" in w for w in rows[0]["when"]))

    def test_deletes_nothing(self):
        for r in lib.flatten():
            if r["module"] == "file":
                self.assertNotEqual(r["args"].get("state"), "absent")

    def test_only_the_timer_is_enabled(self):
        for r in lib.flatten():
            if r["module"] == "systemd" and r["args"].get("enabled") in (True, "true", "yes"):
                self.assertEqual(r["args"].get("name"), "availability-fetch.timer")

    def test_disabled_run_changes_nothing(self):
        play = "- hosts: all\n  gather_facts: false\n  roles:\n    - role: availability-fetch\n"
        for hv in ({}, {"availability_fetch_enabled": "false"},
                   {"availability_fetch_enabled": False, "availability_fetch_endpoint_secret": "http://bad"}):
            rc, rows, log, _ = lib.run_playbook(play, {"all": {"hosts": {"off": lib.local_host(**hv)}}}, check=True)
            self.assertEqual(rc, 0, log[-3000:])
            for row in rows:
                if lib.short(row["action"]) in lib.WRITERS and "disable" not in row["task"].lower():
                    self.assertEqual(row["status"], "skipped", row["task"])
                self.assertFalse(row["changed"], row["task"])


class Settings(unittest.TestCase):
    PLAY = ("- hosts: all\n  gather_facts: false\n  tasks:\n"
            "    - ansible.builtin.import_tasks: " + os.path.join(lib.ROLE, "tasks", "validate.yml") + "\n")

    def run_validate(self, **extra):
        vars_ = dict({"availability_fetch_scope_name": "the server", "availability_fetch_bearer_token": "",
                      "availability_fetch_gatus_keys": ["backbar_club-site"],
                      "availability_fetch_interval_seconds": 300}, **extra)
        rc, rows, log, _ = lib.run_playbook(self.PLAY, {"all": {"hosts": {"h": lib.local_host()}}}, extra=vars_)
        return rc, log

    def test_urls(self):
        good = ["https://checker.example/h.json", "https://checker.example:443/a/b", "https://checker.example"]
        bad = ["http://checker.example/h", "https://user@checker.example/h", "https://checker.example/h?x=1",
               "https://checker.example/h#f", "https://checker.example:8443/h", "", "https:///h"]
        for u in good:
            rc, log = self.run_validate(availability_fetch_endpoint_secret=u)
            self.assertEqual(rc, 0, (u, log[-2000:]))
        for u in bad:
            rc, log = self.run_validate(availability_fetch_endpoint_secret=u)
            self.assertNotEqual(rc, 0, u)
            if u:
                self.assertNotIn(u, log, "a refused URL is echoed")

    def test_token_and_name(self):
        u = "https://checker.example/h"
        rc, log = self.run_validate(availability_fetch_endpoint_secret=u, availability_fetch_bearer_token="has space")
        self.assertNotEqual(rc, 0)
        self.assertNotIn("has space", log)
        rc, log = self.run_validate(availability_fetch_endpoint_secret=u, availability_fetch_bearer_token="tooshort")
        self.assertNotEqual(rc, 0)
        rc, _ = self.run_validate(availability_fetch_endpoint_secret=u, availability_fetch_bearer_token="x" * 16)
        self.assertEqual(rc, 0)
        rc, _ = self.run_validate(availability_fetch_endpoint_secret=u, availability_fetch_scope_name="<b>")
        self.assertNotEqual(rc, 0)

    def test_keys_and_interval(self):
        u = "https://checker.example"
        for keys in ([], ["nogroup"], ["Upper_case"], ["a_b", "a_b"], "a_b", ["a_b"] * 6,
                     ["a_b", "c_d", "e_f", "g_h", "i_j", "k_l"]):
            rc, _ = self.run_validate(availability_fetch_endpoint_secret=u, availability_fetch_gatus_keys=keys)
            self.assertNotEqual(rc, 0, keys)
        for iv in (60, 1000, "abc"):
            rc, _ = self.run_validate(availability_fetch_endpoint_secret=u, availability_fetch_interval_seconds=iv)
            self.assertNotEqual(rc, 0, iv)
        rc, log = self.run_validate(availability_fetch_endpoint_secret=u,
                                    availability_fetch_gatus_keys=["backbar_club-site", "backbar_observatory"],
                                    availability_fetch_interval_seconds=900)
        self.assertEqual(rc, 0, log[-2000:])

    def test_secret_names_are_refused_by_check_inventory(self):
        # check-inventory refuses any secret-shaped name in the tracked
        # inventory; both secrets' names must be shaped that way.
        pat = re.compile(r"(_token|_secret|password|_passphrase|_access_key|_access_key_id|_api_key|_private_key)$")
        for k in SECRETS:
            self.assertRegex(k, pat)

    def test_the_credential_task_is_no_log(self):
        for r in lib.flatten():
            text = repr(r["task"])
            if any(k in text for k in SECRETS) or r["args"].get("src") == "availability.json.j2":
                if r["module"] not in ("assert", "import_tasks"):
                    self.assertTrue(r["task"].get("no_log"), r["task"].get("name"))


def unit(name):
    p = configparser.ConfigParser(strict=False, interpolation=None, delimiters=("=",))
    p.optionxform = str
    with open(os.path.join(HERE, name)) as f:
        p.read_string(f.read())
    return p


class Unit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(HERE, "availability-fetch.service")) as f:
            cls.text = f.read()
        cls.s = unit("availability-fetch.service")["Service"]

    def test_not_root_and_credential_not_environment(self):
        self.assertEqual(self.s["User"], "availability-fetch")
        self.assertNotIn("EnvironmentFile", self.text)
        self.assertNotIn("Environment=", self.text)
        self.assertEqual(self.s["LoadCredential"], "availability:/etc/backbar-monitor/availability.json")
        self.assertEqual(self.s["ExecStart"],
                         "/usr/bin/python3 -I /usr/local/lib/availability-fetch/availability_fetch.py")

    def test_sandbox(self):
        want = {"LimitCORE": "0", "ProtectSystem": "strict", "ProtectHome": "yes", "PrivateTmp": "yes",
                "PrivateDevices": "yes", "NoNewPrivileges": "yes", "CapabilityBoundingSet": "",
                "ProtectKernelTunables": "yes", "ProtectKernelModules": "yes", "ProtectKernelLogs": "yes",
                "ProtectClock": "yes", "ProtectProc": "invisible", "ProcSubset": "pid",
                "RestrictNamespaces": "yes", "RestrictSUIDSGID": "yes", "LockPersonality": "yes",
                "ReadWritePaths": "-/var/lib/backbar-monitor/external-records", "UMask": "0022",
                "IPAddressAllow": "127.0.0.53", "LimitFSIZE": "2M",
                "StateDirectory": "availability-fetch", "StateDirectoryMode": "0700"}
        for k, v in want.items():
            self.assertEqual(self.s.get(k), v, k)
        self.assertIn("SystemCallFilter=@system-service", self.text)
        self.assertNotIn("PrivateNetwork", self.text)

    def test_internal_addresses_denied(self):
        deny = self.s["IPAddressDeny"].split()
        for r in ("localhost", "link-local", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
                  "100.64.0.0/10", "169.254.0.0/16", "fc00::/7"):
            self.assertIn(r, deny)

    def test_folders(self):
        for r in lib.flatten():
            if r["module"] == "file" and r["task"].get("loop"):
                rows = {x["path"]: x for x in r["task"]["loop"]}
                ext = rows["/var/lib/backbar-monitor/external-records"]
                self.assertEqual((ext["owner"], ext["mode"]), ("availability-fetch", "0755"))
                self.assertEqual(rows["/etc/backbar-monitor"]["mode"], "0700")

    def test_credential_file_is_root_0600(self):
        t = [r for r in lib.flatten() if r["module"] == "template"]
        self.assertEqual(len(t), 1)
        a = t[0]["args"]
        self.assertEqual((a["dest"], a["owner"], a["mode"]), ("/etc/backbar-monitor/availability.json", "root", "0600"))


class Bookkeeping(unittest.TestCase):
    def read(self, *p):
        with open(os.path.join(lib.ROOT, *p)) as f:
            return f.read()

    def test_timer_row(self):
        rows = [ln.split() for ln in self.read("ansible", "host-expectations.tsv").splitlines()
                if ln.startswith("availability-fetch.timer")]
        self.assertEqual(rows, [["availability-fetch.timer", "var:availability_fetch_enabled:false", "30min"]])

    def test_job_results(self):
        self.assertIn("  - availability-fetch.service\n", self.read("ansible", "roles", "notify", "defaults", "main.yml"))

    def test_before_notify_and_the_collector_in_both_plays(self):
        for play in ("site-quick.yml", "site-first-run.yml"):
            roles = re.findall(r"- role: ([a-z-]+)", self.read("ansible", play))
            self.assertIn("availability-fetch", roles, play)
            self.assertLess(roles.index("availability-fetch"), roles.index("monitor-collector"), play)
            self.assertLess(roles.index("availability-fetch"), roles.index("notify"), play)

    def test_upgrade_note_and_readme(self):
        notes = [n for n in os.listdir(os.path.join(lib.ROOT, "upgrading.d")) if "availability" in n]
        self.assertTrue(notes)
        self.assertIn("Auto-apply: yes", self.read("upgrading.d", notes[0]))
        readme = self.read("ansible", "roles", "availability-fetch", "README.md")
        self.assertIn("/api/v1/endpoints/<key>/statuses", readme)
        self.assertIn("maximum-number-of-results", readme)

    def test_state_is_excluded_from_aide(self):
        self.assertIn("  - /var/lib/availability-fetch\n",
                      self.read("ansible", "roles", "baseline-hardening", "defaults", "main.yml"))

    def test_credential_template_carries_every_setting(self):
        t = self.read("ansible", "roles", "availability-fetch", "templates", "availability.json.j2")
        for k in ('"url"', '"token"', '"keys"', '"interval_seconds"', '"scope_name"', "to_json"):
            self.assertIn(k, t)

    def test_collector_reads_the_folder_only_when_on(self):
        t = self.read("ansible", "roles", "monitor-collector", "templates", "collector.json.j2")
        self.assertIn("external_records_dir", t)
        self.assertRegex(t, r"if availability_fetch_enabled[^%]*%\}\s*\{%-\s*set _ = sources.update\(\{'external_records_dir'")


if __name__ == "__main__":
    unittest.main(verbosity=1)
