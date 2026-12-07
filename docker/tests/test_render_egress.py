#!/usr/bin/env python3
"""Tests for docker/render-egress.py, the outbound allow-list (finding F1).

    python3 docker/tests/test_render_egress.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
RENDER = os.path.join(HERE, "..", "render-egress.py")

COMPOSE = """services:
  {app}:
    image: example/{app}:1
    user: "65532:65532"
    networks:
      - backend
  {app}-worker:
    image: example/{app}:1
  {app}-db:
    image: postgres:18
    networks:
      - backend
networks:
  backend: {{}}
"""


class Repo:
    def __init__(self):
        self.dir = tempfile.mkdtemp()
        self.out = os.path.join(self.dir, ".generated", "caddy")

    def app(self, name, snippet="", compose=None):
        d = os.path.join(self.dir, "apps", name)
        os.makedirs(d, exist_ok=True)
        open(os.path.join(d, "docker-compose.yml"), "w").write(compose or COMPOSE.format(app=name))
        open(os.path.join(d, f"{name}.caddy"), "w").write(snippet + f"{name}.example.org {{\n\trespond 200\n}}\n")

    def setting(self, text):
        open(os.path.join(self.dir, ".scaffold-server.yml"), "w").write(text)

    def run(self, *apps):
        p = subprocess.run([sys.executable, "-I", RENDER, self.dir, self.out, *apps], capture_output=True, text=True)
        return p.returncode, p.stdout, p.stderr

    def read(self, name):
        p = os.path.join(self.out, name)
        return open(p).read() if os.path.exists(p) else None


class RenderEgress(unittest.TestCase):
    def test_nothing_enforced_writes_nothing_and_warns_once(self):
        r = Repo()
        r.app("notes")
        r.app("board")
        rc, out, err = r.run("notes", "board")
        self.assertEqual(rc, 0, err)
        self.assertIsNone(r.read("egress.yml"))
        self.assertEqual(err, "")
        self.assertIn("egress: not yet enforced for board, notes", out)

    def test_opt_in_with_grants(self):
        r = Repo()
        r.app("notes", "# scaffold-egress: api.example.org email-smtp.example.org:587 -- lookups and mail\n"
                       "# scaffold-egress-enforce -- moved first\n")
        r.app("board")
        rc, out, err = r.run("notes", "board")
        self.assertEqual(rc, 0, err)
        self.assertIn("egress: notes is enforced", out)
        y = r.read("egress.yml")
        self.assertIn("  egress-notes:\n    extends:\n      file: ../../scaffold/docker/egress-proxy.yml", y)
        self.assertIn("      - ./egress/notes.conf:/etc/nginx/nginx.conf:ro", y)
        self.assertIn('      - "api.example.org:10.231.0.2"', y)
        self.assertIn('      - "email-smtp.example.org:10.231.0.2"', y)
        self.assertIn("  notes_proxy:\n    internal: true", y)
        self.assertIn("  backend:\n    internal: true", y)
        # A service with no networks joins the app's own internal network.
        self.assertIn("  notes-worker:\n    labels:\n      - \"vps-scaffold.egress=enforced\"\n    networks:\n      - notes_private", y)
        self.assertIn("  notes_private:\n    internal: true", y)
        self.assertIn("        - subnet: 10.231.0.0/28\n          ip_range: 10.231.0.8/29", y)
        self.assertIn("        ipv4_address: 10.231.0.2", y)
        self.assertNotIn("board", y)
        self.assertIn("not yet enforced for board", out)
        conf = r.read("egress/notes.conf")
        self.assertIn("listen 10.231.0.2:443;", conf)
        self.assertIn("        api.example.org api.example.org:443;", conf)
        self.assertIn("default 127.0.0.1:9;", conf)
        self.assertIn("listen 10.231.0.2:587;", conf)
        self.assertIn("default email-smtp.example.org:587;", conf)
        self.assertIn("limit_conn perlistener 128;", conf)
        self.assertIsNone(r.read("egress-proxy.conf"))
        self.assertIn("notes\t10.231.0.0/28", r.read("egress-subnets.tsv"))

    def test_server_wide_with_exception_and_no_grants(self):
        r = Repo()
        r.setting("egress_enforced: true\n")
        r.app("notes")
        r.app("ntfy", "# scaffold-egress-open -- publishes the loopback port\n")
        rc, out, err = r.run("notes", "ntfy")
        self.assertEqual(rc, 0, err)
        self.assertEqual(err, "")
        y = r.read("egress.yml")
        self.assertIn("  notes_proxy:\n    internal: true", y)
        self.assertNotIn("ntfy", y)
        self.assertNotIn("egress-proxy.yml", y)
        self.assertFalse(os.path.isdir(os.path.join(r.out, "egress")))

    def test_subnets_are_kept(self):
        r = Repo()
        r.setting("egress_enforced: true\n")
        for a in ("alpha", "beta"):
            r.app(a, "# scaffold-egress: api.example.org -- x\n")
        os.makedirs(r.out)
        open(os.path.join(r.out, "egress-subnets.tsv"), "w").write("beta\t10.231.0.0/28\n")
        rc, _, err = r.run("alpha", "beta")
        self.assertEqual(rc, 0, err)
        rows = r.read("egress-subnets.tsv")
        self.assertIn("beta\t10.231.0.0/28", rows)
        self.assertIn("alpha\t10.231.0.16/28", rows)

    def test_refusals(self):
        cases = {
            "a bad host": "# scaffold-egress: bad_host! -- x\n# scaffold-egress-enforce -- y\n",
            "a port other than mail": "# scaffold-egress: api.example.org:22 -- x\n# scaffold-egress-enforce -- y\n",
            "two relays on one port": "# scaffold-egress: a.example.org:587 b.example.org:587 -- x\n",
            "enforce and open": "# scaffold-egress-enforce -- y\n# scaffold-egress-open -- z\n",
            "no why": "# scaffold-egress-enforce\n",
            "an unknown service": "# scaffold-egress-services: nothere -- x\n# scaffold-egress-enforce -- y\n",
        }
        for name, snippet in cases.items():
            with self.subTest(name):
                r = Repo()
                r.app("notes", snippet)
                rc, _, err = r.run("notes")
                self.assertEqual(rc, 1, name)
                self.assertIn("ERROR", err)
                self.assertIsNone(r.read("egress.yml"))

    def test_published_port_is_refused_when_enforced(self):
        r = Repo()
        r.app("ntfy", "# scaffold-egress-enforce -- y\n",
              "services:\n  ntfy:\n    image: x\n    ports:\n      - 127.0.0.1:8080:80\n")
        rc, _, err = r.run("ntfy")
        self.assertEqual(rc, 1)
        self.assertIn("publishes ports", err)

    def test_setting_must_be_a_boolean(self):
        r = Repo()
        r.setting("egress_enforced: yes\n")
        r.app("notes")
        rc, _, err = r.run("notes")
        self.assertEqual(rc, 1)
        self.assertIn("exactly true or false", err)

    def test_extra_services(self):
        r = Repo()
        r.app("notes", "# scaffold-egress: api.example.org -- x\n# scaffold-egress-services: notes-worker -- calls out\n"
                       "# scaffold-egress-enforce -- y\n")
        rc, _, err = r.run("notes")
        self.assertEqual(rc, 0, err)
        y = r.read("egress.yml")
        self.assertIn("  notes-worker:\n    labels:\n      - \"vps-scaffold.egress=enforced\"\n    networks:\n      - notes_private\n      - notes_egress\n    extra_hosts:", y)
        self.assertNotIn("  notes-db:\n    labels:\n      - \"vps-scaffold.egress=enforced\"\n    networks:", y)


class OneProxyForEachApp(unittest.TestCase):
    def test_no_proxy_joins_two_apps_networks(self):
        r = Repo()
        r.setting("egress_enforced: true\n")
        r.app("alpha", "# scaffold-egress: a.example.org -- x\n")
        r.app("beta", "# scaffold-egress: b.example.org -- x\n")
        rc, _, err = r.run("alpha", "beta")
        self.assertEqual(rc, 0, err)
        y = r.read("egress.yml")
        self.assertIn("  egress-alpha:", y)
        self.assertIn("  egress-beta:", y)
        alpha = y[y.index("  egress-alpha:"):y.index("  egress-beta:")]
        self.assertIn("alpha_egress", alpha)
        self.assertNotIn("beta_egress", alpha)
        self.assertIn('com.docker.network.bridge.enable_icc: "false"', y)
        self.assertNotIn("b.example.org", r.read("egress/alpha.conf"))
        # A removed app's configuration goes with it.
        rc, _, err = r.run("alpha")
        self.assertIsNone(r.read("egress/beta.conf"))


def config(services, networks, name="deploy"):
    return {"name": name, "services": services, "networks": networks}


class Verify(unittest.TestCase):
    """render-egress.py --verify, the check of the resolved stack that the
    line-by-line reading of compose files cannot be (review 2026-12-07, F1)."""

    def setUp(self):
        self.r = Repo()
        self.r.setting("egress_enforced: true\n")
        self.r.app("notes")
        self.r.app("ntfy", "# scaffold-egress-open -- loopback port\n")
        with open(os.path.join(self.r.dir, "docker-compose.yml"), "w") as f:
            f.write("include:\n  - apps/notes/docker-compose.yml\n  - apps/ntfy/docker-compose.yml\n")

    def verify(self, cfg, version="29.1.0"):
        p = subprocess.run([sys.executable, "-I", RENDER, "--verify", self.r.dir, version],
                           input=json.dumps(cfg), capture_output=True, text=True)
        return p.returncode, p.stderr

    def good(self):
        return config(
            {"caddy": {"networks": {"edge": {}, "notes_proxy": {}}},
             "notes": {"networks": {"notes_proxy": {}, "backend": {}}},
             "notes-worker": {"networks": {"notes_private": {}}},
             "ntfy": {"networks": {"ntfy_proxy": {}}, "ports": [{"target": 80}]},
             "caddy-init": {"network_mode": "none"}},
            {"edge": {"name": "deploy_edge"}, "notes_proxy": {"name": "deploy_notes_proxy", "internal": True},
             "backend": {"name": "deploy_backend", "internal": True},
             "notes_private": {"name": "deploy_notes_private", "internal": True},
             "ntfy_proxy": {"name": "deploy_ntfy_proxy"}})

    def test_a_clean_stack_passes(self):
        rc, err = self.verify(self.good())
        self.assertEqual(rc, 0, err)

    def test_refusals(self):
        cases = {
            # Flow style the line reader misses: the network stays as written.
            "a network that is not internal": lambda c: c["networks"]["backend"].pop("internal"),
            "the default network": lambda c: c["services"]["notes-worker"].update(networks={"default": {}}),
            "no networks at all, so the default": lambda c: c["services"]["notes-worker"].pop("networks"),
            "network_mode service:caddy": lambda c: c["services"]["notes"].update(network_mode="service:caddy", networks={}),
            "network_mode service:egress-x": lambda c: c["services"]["notes"].update(network_mode="service:egress-x", networks={}),
            "network_mode container:x": lambda c: c["services"]["notes"].update(network_mode="container:x", networks={}),
            "network_mode host": lambda c: c["services"]["notes"].update(network_mode="host", networks={}),
            "a network with name:": lambda c: c["networks"]["backend"].update(name="deploy_ntfy_proxy"),
            "an external network": lambda c: c["networks"]["backend"].update(external=True),
            "a service the renderer never saw": lambda c: c["services"].update(stray={"networks": {"edge": {}}}),
            "a proxy on another app's network": lambda c: c["services"].update(
                **{"egress-notes": {"networks": {"egress_out": {}, "notes_egress": {}, "ntfy_proxy": {}}}}),
        }
        for name, change in cases.items():
            with self.subTest(name):
                cfg = self.good()
                change(cfg)
                rc, err = self.verify(cfg)
                self.assertEqual(rc, 1, name)
                self.assertIn("ERROR: egress:", err)

    def plan(self, app="notes"):
        d = os.path.join(self.r.dir, ".generated", "caddy", "egress")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, f"{app}.conf"), "w") as f:
            f.write("# conf\n")
        with open(os.path.join(self.r.dir, ".generated", "caddy", "egress-subnets.tsv"), "w") as f:
            f.write(f"{app}\t10.231.0.0/28\n")
        return os.path.join(self.r.dir, ".generated", "caddy", "egress", f"{app}.conf")

    def proxy(self, conf, **over):
        image = open(os.path.join(HERE, "..", "egress-proxy.yml")).read().split("image: ", 1)[1].split("\n", 1)[0].strip()
        p = {"image": image, "user": "101:101", "networks": {"egress_out": {}, "notes_egress": {}},
             "volumes": [{"type": "bind", "source": conf, "target": "/etc/nginx/nginx.conf", "read_only": True}]}
        p.update(over)
        return p

    def with_proxy(self, cfg):
        cfg["networks"].update(egress_out={"name": "deploy_egress_out"},
                               notes_egress={"name": "deploy_notes_egress", "internal": True})
        return cfg

    def test_the_planned_proxy_passes(self):
        conf = self.plan()
        cfg = self.with_proxy(self.good())
        cfg["services"]["egress-notes"] = self.proxy(conf)
        rc, err = self.verify(cfg)
        self.assertEqual(rc, 0, err)

    def test_proxy_refusals(self):
        """Review 2026-12-07, R2: egress-<app> is trusted only as the render
        planned it."""
        conf = self.plan()
        for name, svc in {
            "not planned": ("egress-other", self.proxy(conf)),
            "another image": ("egress-notes", self.proxy(conf, image="alpine:3")),
            "another configuration": ("egress-notes", self.proxy(conf, volumes=[
                {"type": "bind", "source": "/tmp/mine.conf", "target": "/etc/nginx/nginx.conf"}])),
            "root": ("egress-notes", self.proxy(conf, user="0:0")),
            "a capability": ("egress-notes", self.proxy(conf, cap_add=["NET_RAW"])),
        }.items():
            with self.subTest(name):
                cfg = self.with_proxy(self.good())
                cfg["services"][svc[0]] = svc[1]
                rc, err = self.verify(cfg)
                self.assertEqual(rc, 1, name)

    def test_a_proxy_defined_by_an_app_is_refused(self):
        with open(os.path.join(self.r.dir, "apps", "notes", "docker-compose.yml"), "a") as f:
            pass
        self.r.app("notes", compose=COMPOSE.format(app="notes") .replace("networks:\n  backend: {}\n",
                   "  egress-notes:\n    image: x\nnetworks:\n  backend: {}\n"))
        rc, err = self.verify(self.good())
        self.assertEqual(rc, 1)
        self.assertIn("a name the scaffold keeps", err)
        rc, _, err = self.r.run("notes", "ntfy")
        self.assertEqual(rc, 1)
        self.assertIn("a name the scaffold keeps", err)

    def test_foreign_networks_are_refused(self):
        """Review 2026-12-07, R1: an app may not join another app's networks,
        internal and correctly named though they are."""
        for name, change in {
            "another app's proxy network": lambda c: c["services"]["notes-worker"]["networks"].update(ntfy_proxy={}),
            "another app's egress network": lambda c: c["services"]["notes-worker"]["networks"].update(ntfy_egress={}),
            "another app's members network": lambda c: c["services"]["notes"]["networks"].update(ntfy_members={}),
            "egress_out": lambda c: c["services"]["notes-worker"]["networks"].update(egress_out={}),
            "edge": lambda c: c["services"]["notes"]["networks"].update(edge={}),
            "an open app on an enforced app's network": lambda c: c["services"]["ntfy"]["networks"].update(notes_proxy={}),
            "an unknown service on an app's network": lambda c: c["services"].update(stray={"networks": {"notes_private": {}}}),
        }.items():
            with self.subTest(name):
                cfg = self.good()
                cfg["networks"].update(ntfy_egress={"name": "deploy_ntfy_egress", "internal": True},
                                       ntfy_members={"name": "deploy_ntfy_members", "internal": True},
                                       egress_out={"name": "deploy_egress_out"})
                cfg["networks"]["ntfy_proxy"]["internal"] = True
                change(cfg)
                rc, err = self.verify(cfg)
                self.assertEqual(rc, 1, name)

    def test_a_gateway_may_join_members_networks(self):
        self.r.app("auth")
        with open(os.path.join(self.r.dir, "docker-compose.yml"), "a") as f:
            f.write("  - apps/auth/docker-compose.yml\n")
        cfg = self.good()
        cfg["services"]["auth"] = {"networks": {"auth_proxy": {}, "notes_members": {}}}
        cfg["networks"].update(auth_proxy={"name": "deploy_auth_proxy", "internal": True},
                               notes_members={"name": "deploy_notes_members", "internal": True})
        rc, err = self.verify(cfg)
        self.assertEqual(rc, 0, err)

    def test_old_docker_is_refused(self):
        rc, err = self.verify(self.good(), "25.0.3")
        self.assertEqual(rc, 1)
        self.assertIn("older than 26", err)

    def test_nothing_enforced_checks_nothing(self):
        self.r.setting("egress_enforced: false\n")
        cfg = self.good()
        cfg["networks"]["backend"].pop("internal")
        rc, err = self.verify(cfg)
        self.assertEqual(rc, 0, err)


@unittest.skipUnless(shutil.which("docker") and subprocess.run(["docker", "compose", "version"], capture_output=True).returncode == 0,
                     "needs docker compose")
class VerifyWithCompose(unittest.TestCase):
    """The forms the reviewer reproduced, through docker compose config: each
    is missed by the line reader and must be refused by the verifier."""

    APPS = {
        "flow-style networks": "services:\n  notes:\n    image: x\n    user: \"65532:65532\"\n    networks: {backend: {}}\n"
                               "networks: {backend: {}}\n",
        "networks: [default]": "services:\n  notes:\n    image: x\n  notes-worker:\n    image: x\n    networks: [default]\n",
        "network_mode service:caddy": "services:\n  notes:\n    image: x\n  notes-worker:\n    image: x\n"
                                      "    network_mode: \"service:caddy\"\n",
        "network_mode container": "services:\n  notes:\n    image: x\n  notes-worker:\n    image: x\n"
                                  "    network_mode: \"container:somewhere\"\n",
        "a named network": "services:\n  notes:\n    image: x\n    networks:\n      - backend\nnetworks:\n  backend:\n"
                           "    name: shared_internet\n",
    }

    def test_compose_forms_are_refused(self):
        for name, compose in self.APPS.items():
            with self.subTest(name):
                r = Repo()
                r.setting("egress_enforced: true\n")
                r.app("notes", compose=compose)
                with open(os.path.join(r.dir, "docker-compose.yml"), "w") as f:
                    f.write("include:\n  - .generated/caddy/networks.yml\n  - apps/notes/docker-compose.yml\n"
                            "services:\n  caddy:\n    image: x\n")
                rc, _, err = r.run("notes")
                self.assertEqual(rc, 0, err)
                with open(os.path.join(r.out, "networks.yml"), "w") as f:
                    f.write("include:\n  - egress.yml\nservices:\n  notes:\n    networks:\n      - notes_proxy\n"
                            "networks:\n  notes_proxy: {}\n")
                cfg = subprocess.run(["docker", "compose", "config", "--format", "json"], cwd=r.dir,
                                     capture_output=True, text=True)
                self.assertEqual(cfg.returncode, 0, cfg.stderr)
                p = subprocess.run([sys.executable, "-I", RENDER, "--verify", r.dir, "29.1.0"],
                                   input=cfg.stdout, capture_output=True, text=True)
                self.assertEqual(p.returncode, 1, f"{name}: {p.stderr}")


if __name__ == "__main__":
    unittest.main()
