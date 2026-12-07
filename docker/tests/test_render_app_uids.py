#!/usr/bin/env python3
"""Tests for docker/render-app-uids.py, a uid for each app (finding F4).

    python3 docker/tests/test_render_app_uids.py
"""
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
RENDER = os.path.join(HERE, "..", "render-app-uids.py")

KIT = """services:
  {app}:
    image: example/{app}:1
    user: "65532:65532"
    volumes:
      - {app}_data:/data
      - ./settings.json:/etc/settings.json:ro
      - type: volume
        source: {app}_cache
        target: /cache
  {app}-db:
    image: postgres:18
    user: "70:70"
    volumes:
      - {app}_db:/var/lib/postgresql/data
volumes:
  {app}_data:
  {app}_cache:
  {app}_db:
"""


class Repo:
    def __init__(self):
        self.dir = tempfile.mkdtemp()
        self.out = os.path.join(self.dir, ".generated", "caddy")

    def write(self, rel, text):
        p = os.path.join(self.dir, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)

    def app(self, name, marker="", compose=None):
        self.write(f"apps/{name}/docker-compose.yml", compose or KIT.format(app=name))
        self.write(f"apps/{name}/{name}.caddy", marker + f"{name}.example.org {{\n\trespond 200\n}}\n")

    def run(self, *apps):
        p = subprocess.run([sys.executable, "-I", RENDER, self.dir, self.out, *apps], capture_output=True, text=True)
        return p.returncode, p.stdout, p.stderr

    def read(self, name):
        p = os.path.join(self.out, name)
        if not os.path.exists(p):
            return None
        with open(p) as f:
            return f.read()


class RenderAppUids(unittest.TestCase):
    def test_nothing_opted_in_warns_about_the_shared_uid(self):
        r = Repo()
        r.app("notes")
        r.app("board")
        rc, out, err = r.run("notes", "board")
        self.assertEqual(rc, 0, err)
        self.assertIsNone(r.read("app-users.yml"))
        self.assertEqual(err, "")
        self.assertIn("apps board, notes all run as uid 65532", out)

    def test_opt_in(self):
        r = Repo()
        r.app("notes", "# scaffold-app-uid -- moved first\n")
        r.app("board")
        rc, out, err = r.run("notes", "board")
        self.assertEqual(rc, 0, err)
        self.assertIn("app-uid: notes runs as 61000", out)
        y = r.read("app-users.yml")
        self.assertIn('  notes:\n    user: "61000:61000"', y)
        self.assertIn("      - notes_data:/v/notes_data", y)
        self.assertIn("      - notes_cache:/v/notes_cache", y)
        self.assertNotIn("notes_db", y)
        self.assertNotIn("notes-db", y)
        self.assertNotIn("settings.json", y)
        self.assertIn("network_mode: none", y)
        self.assertIn("condition: service_completed_successfully", y)
        self.assertNotIn("board", y)
        self.assertIn("notes\t61000", r.read("app-uids.tsv"))

    def test_server_wide_keeps_uids_and_never_reuses_one(self):
        r = Repo()
        r.write(".scaffold-server.yml", "app_uids: true\n")
        r.app("alpha")
        r.app("beta")
        r.app("gamma", "# scaffold-app-uid-shared -- not moved yet\n")
        r.write(".generated/caddy/app-uids.tsv", "beta\t61000\nretired\t61001\n")
        rc, out, err = r.run("alpha", "beta", "gamma")
        self.assertEqual(rc, 0, err)
        rows = r.read("app-uids.tsv")
        self.assertIn("beta\t61000", rows)
        self.assertIn("retired\t61001", rows)
        self.assertIn("alpha\t61002", rows)
        self.assertNotIn("gamma", rows)

    def test_app_with_its_own_uid_is_left_alone(self):
        r = Repo()
        r.write(".scaffold-server.yml", "app_uids: true\n")
        r.app("ntfy", compose="services:\n  ntfy:\n    image: x\n    user: \"10011:10011\"\n")
        rc, out, err = r.run("ntfy")
        self.assertEqual(rc, 0, err)
        self.assertIsNone(r.read("app-users.yml"))

    def test_refusals(self):
        for name, setup in {
            "both markers": lambda r: r.app("notes", "# scaffold-app-uid -- a\n# scaffold-app-uid-shared -- b\n"),
            "no why": lambda r: r.app("notes", "# scaffold-app-uid\n"),
            "a setting that is not a boolean": lambda r: (r.write(".scaffold-server.yml", "app_uids: yes\n"), r.app("notes")),
            "a base inside the login range": lambda r: (r.write(".scaffold-server.yml", "app_uid_base: 1000\n"), r.app("notes")),
        }.items():
            with self.subTest(name):
                r = Repo()
                setup(r)
                rc, _, err = r.run("notes")
                self.assertEqual(rc, 1, name)
                self.assertIn("ERROR", err)
                self.assertIsNone(r.read("app-users.yml"))


if __name__ == "__main__":
    unittest.main()
