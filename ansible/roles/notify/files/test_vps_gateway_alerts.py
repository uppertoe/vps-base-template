#!/usr/bin/env python3
"""Tests for vps-gateway-alerts, against a fake docker that models ntfy's users,
access rules and tokens. Run: python3 ansible/roles/notify/files/test_vps_gateway_alerts.py
"""
import json
import os
import pathlib
import stat
import subprocess
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
SCRIPT = HERE / "vps-gateway-alerts"
URL = "https://ntfy.clinic.example.org/alerts"

FAKE_DOCKER = r'''#!/usr/bin/env python3
import json, os, sys
a = sys.argv[1:]
st_path = os.environ["FAKE_NTFY_STATE"]
st = json.load(open(st_path))
open(os.environ["FAKE_NTFY_ARGV"], "a").write(json.dumps(a) + "\n")
def save(): json.dump(st, open(st_path, "w"))
if a[:1] == ["ps"]:
    if st.get("running", True): print("abc123")
    sys.exit(0)
assert a[0] == "exec"
i = 1
env_names = []
while a[i] == "-e":
    env_names.append(a[i + 1]); i += 2
cmd = a[i + 2:]  # after the container id and "ntfy"
if cmd[:2] == ["user", "list"]:
    for u in st["users"]: print("user " + u + " (role: user, tier: none)")
elif cmd[:2] == ["user", "add"]:
    assert env_names == ["NTFY_PASSWORD"] and os.environ.get("NTFY_PASSWORD"), "password must come from the environment"
    assert os.environ["NTFY_PASSWORD"] not in " ".join(a)
    st["users"][cmd[-1]] = {"access": {}, "tokens": []}; save()
elif cmd[0] == "access":
    st["users"][cmd[1]]["access"][cmd[2]] = cmd[3]; save()
elif cmd[:2] == ["token", "list"]:
    for t in st["users"].get(cmd[2], {}).get("tokens", []): print("- " + t + " (no expiry)")
elif cmd[:2] == ["token", "add"]:
    st["counter"] = st.get("counter", 0) + 1
    t = "tk_" + ("%08d" % st["counter"]) + "abcdefghijklmnopqrstuvwxyz"[:20]
    st["users"][cmd[2]]["tokens"].append(t); save()
    print("token " + t + " created for user " + cmd[2])
else:
    sys.exit(1)
'''


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = pathlib.Path(self.tmp.name)
        self.docker = d / "docker"
        self.docker.write_text(FAKE_DOCKER)
        self.docker.chmod(0o755)
        self.state = d / "state.json"
        self.argv = d / "argv.log"
        self.out = d / "etc" / "gateway-alerts.env"
        self.set_state({"users": {"admin": {"access": {}, "tokens": ["tk_adminadminadmin0000"]}}})  # gitleaks:allow (a made-up test value)

    def tearDown(self):
        self.tmp.cleanup()

    def set_state(self, st):
        self.state.write_text(json.dumps(st))

    def st(self):
        return json.loads(self.state.read_text())

    def run_script(self, url=URL):
        env = dict(os.environ, GATEWAY_ALERTS_FILE=str(self.out), GATEWAY_ALERTS_DOCKER=str(self.docker),
                   FAKE_NTFY_STATE=str(self.state), FAKE_NTFY_ARGV=str(self.argv), GATEWAY_ALERTS_URL=url)
        return subprocess.run([sys.executable, str(SCRIPT)], env=env, capture_output=True, text=True)

    def values(self):
        return dict(l.split("=", 1) for l in self.out.read_text().splitlines() if "=" in l and not l.startswith("#"))

    def test_makes_a_write_only_user_and_token_and_keeps_it(self):
        p = self.run_script()
        self.assertEqual(p.returncode, 0, p.stderr)
        user = self.st()["users"]["gateway-bot"]
        self.assertEqual(user["access"], {"alerts": "write-only"}, "write-only to one topic, nothing else")
        v = self.values()
        self.assertEqual(v["NTFY_URL"], URL)
        self.assertEqual(v["NTFY_TOKEN"], user["tokens"][0])
        self.assertNotEqual(v["NTFY_TOKEN"], "tk_adminadminadmin0000", "never the admin token")  # gitleaks:allow (a made-up test value)
        self.assertNotIn(v["NTFY_TOKEN"], p.stdout + p.stderr)
        self.assertEqual(stat.S_IMODE(self.out.stat().st_mode), 0o600)
        # A token never reaches a command line, and the user has no read rule.
        self.assertNotIn(v["NTFY_TOKEN"], self.argv.read_text())
        self.assertNotIn("read", json.dumps(user["access"]).replace("write-only", ""))
        # A second run changes nothing.
        before = self.argv.read_text().count("token\", \"add")
        p = self.run_script()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(len(self.st()["users"]["gateway-bot"]["tokens"]), 1)
        self.assertEqual(self.values()["NTFY_TOKEN"], v["NTFY_TOKEN"])
        self.assertEqual(self.argv.read_text().count("token\", \"add"), before)

    def test_only_this_user_and_this_topic_are_ever_touched(self):
        self.run_script()
        for line in self.argv.read_text().splitlines():
            a = json.loads(line)
            if "access" in a:
                self.assertEqual(a[a.index("access") + 1:], ["gateway-bot", "alerts", "write-only"])
            if "user" in a and "add" in a:
                self.assertIn("gateway-bot", a)
                self.assertNotIn("--role=admin", a)
            self.assertNotIn("admin", a)

    def test_a_token_ntfy_no_longer_lists_is_replaced(self):
        self.run_script()
        self.set_state({"users": {"gateway-bot": {"access": {"alerts": "write-only"}, "tokens": []}}})
        p = self.run_script()
        self.assertEqual(p.returncode, 0, p.stderr)
        tokens = self.st()["users"]["gateway-bot"]["tokens"]
        self.assertEqual(len(tokens), 1)
        self.assertEqual(self.values()["NTFY_TOKEN"], tokens[0])

    def test_an_existing_user_gets_its_access_set_again(self):
        self.set_state({"users": {"gateway-bot": {"access": {"alerts": "read-write", "other": "read-write"}, "tokens": []}}})
        self.run_script()
        self.assertEqual(self.st()["users"]["gateway-bot"]["access"]["alerts"], "write-only")

    def test_without_ntfy_running_only_the_address_is_written(self):
        self.set_state({"running": False, "users": {}})
        p = self.run_script()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.values(), {"NTFY_URL": URL})

    def test_an_address_that_is_not_https_is_refused(self):
        p = self.run_script("http://ntfy.example.org/alerts")
        self.assertEqual(p.returncode, 2)
        self.assertFalse(self.out.exists())


if __name__ == "__main__":
    unittest.main()
