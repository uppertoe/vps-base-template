#!/usr/bin/env python3
"""Tests for docker/render-app-uids.py, a uid for each app (finding F4).

    python3 docker/tests/test_render_app_uids.py
"""
import json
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
        self.assertIn("app-uid: notes runs as 60578", out)
        y = r.read("app-users.yml")
        self.assertIn('  notes:\n    user: "60578:60578"\n    labels:\n      - "vps-scaffold.app=notes"', y)
        self.assertIn("      - CHOWN\n      - DAC_OVERRIDE\n", y)
        self.assertNotIn("DAC_READ_SEARCH", y)
        self.assertIn("      - notes_data:/v/notes_data", y)
        self.assertIn("      - notes_cache:/v/notes_cache", y)
        self.assertNotIn("notes_db", y)
        self.assertNotIn("notes-db", y)
        self.assertNotIn("settings.json", y)
        self.assertIn("network_mode: none", y)
        self.assertIn("condition: service_completed_successfully", y)
        self.assertNotIn("board", y)
        self.assertIn("notes\t60578", r.read("app-uids.tsv"))

    def test_server_wide_keeps_uids_and_never_reuses_one(self):
        r = Repo()
        r.write(".scaffold-server.yml", "app_uids: true\n")
        r.app("alpha")
        r.app("beta")
        r.app("gamma", "# scaffold-app-uid-shared -- not moved yet\n")
        r.write(".generated/caddy/app-uids.tsv", "beta\t60578\nretired\t60579\n")
        rc, out, err = r.run("alpha", "beta", "gamma")
        self.assertEqual(rc, 0, err)
        rows = r.read("app-uids.tsv")
        self.assertIn("beta\t60578", rows)
        self.assertIn("retired\t60579", rows)
        self.assertIn("alpha\t60580", rows)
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
            "a base inside systemd's dynamic users": lambda r: (r.write(".scaffold-server.yml", "app_uid_base: 61184\n"), r.app("notes")),
            "a uid given to two apps": lambda r: (r.write(".generated/caddy/app-uids.tsv", "a\t60578\nb\t60578\n"),
                                                   r.app("notes", "# scaffold-app-uid -- x\n")),
            "a uid outside the range": lambda r: (r.write(".generated/caddy/app-uids.tsv", "a\t65534\n"),
                                                  r.app("notes", "# scaffold-app-uid -- x\n")),
        }.items():
            with self.subTest(name):
                r = Repo()
                setup(r)
                rc, _, err = r.run("notes")
                self.assertEqual(rc, 1, name)
                self.assertIn("ERROR", err)
                self.assertIsNone(r.read("app-users.yml"))


class VolumeOptions(unittest.TestCase):
    """Review 2026-12-07, U1: the init changes owners as root, so a moved
    app's volumes must be its own plain named volumes."""

    def test_volume_options_are_refused(self):
        for name, decl in {
            "a host directory through driver_opts": "  notes_data:\n    driver: local\n    driver_opts:\n      type: none\n"
                                                     "      o: bind\n      device: /etc\n",
            "another app's volume by name": "  notes_data:\n    name: deploy_beta_data\n",
            "the same, written inline": "  notes_data: {name: deploy_beta_data}\n",
            "an external volume": "  notes_data:\n    external: true\n",
        }.items():
            with self.subTest(name):
                r = Repo()
                compose = KIT.format(app="notes").replace("  notes_data:\n", decl)
                r.app("notes", "# scaffold-app-uid -- x\n", compose)
                rc, _, err = r.run("notes")
                self.assertEqual(rc, 1, f"{name}: {err}")
                self.assertIn("declared bare", err)


def cfg(services, volumes, name="deploy"):
    return {"name": name, "services": services, "volumes": volumes}


class Verify(unittest.TestCase):
    def verify(self, c):
        p = subprocess.run([sys.executable, "-I", RENDER, "--verify"], input=json.dumps(c), capture_output=True, text=True)
        return p.returncode, p.stderr

    def good(self):
        init = {"volumes": [{"type": "volume", "source": "notes_data", "target": "/v/notes_data"}],
                "labels": {"vps-scaffold.app": "notes"}}
        app = {"volumes": [{"type": "volume", "source": "notes_data", "target": "/data"}],
               "labels": {"vps-scaffold.app": "notes"}}
        return cfg({"notes-uid-init": init, "notes": app}, {"notes_data": {"name": "deploy_notes_data"}})

    def test_clean(self):
        rc, err = self.verify(self.good())
        self.assertEqual(rc, 0, err)

    def test_refusals(self):
        for name, change in {
            "a name of another project's volume": lambda c: c["volumes"]["notes_data"].update(name="deploy_beta_data"),
            "driver_opts": lambda c: c["volumes"]["notes_data"].update(driver_opts={"type": "none", "o": "bind", "device": "/"}),
            "a driver": lambda c: c["volumes"]["notes_data"].update(driver="local-persist"),
            "external": lambda c: c["volumes"]["notes_data"].update(external=True),
            "another app mounts it": lambda c: c["services"].update(
                beta={"volumes": [{"type": "volume", "source": "notes_data"}], "labels": {"vps-scaffold.app": "beta"}}),
            "an unlabelled service mounts it": lambda c: c["services"].update(
                stray={"volumes": [{"type": "volume", "source": "notes_data"}]}),
            "a bind mount given to the init": lambda c: c["services"]["notes-uid-init"]["volumes"].append(
                {"type": "bind", "source": "/etc", "target": "/v/etc"}),
        }.items():
            with self.subTest(name):
                c = self.good()
                change(c)
                rc, err = self.verify(c)
                self.assertEqual(rc, 1, name)
                self.assertIn("ERROR: app-uid:", err)


if __name__ == "__main__":
    unittest.main()
