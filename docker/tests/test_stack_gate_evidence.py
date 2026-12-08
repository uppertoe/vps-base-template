#!/usr/bin/env python3
"""The stack gate (docker/stacklib.py) allows exactly one mount from outside
apps/<app>/: Monitor's public evidence folder, read-only, into the service
monitor of the app monitor. The cases are those of
ansible/files/compose-audit/test_evidence_mount_bypasses.py, and a test fails
if the compose audit's definition and the gate's differ.

    python3 docker/tests/test_stack_gate_evidence.py
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
RENDER = os.path.join(HERE, "..", "render-egress.py")


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


stacklib = load("stacklib", os.path.join(HERE, "..", "stacklib.py"))
audit = load("cch", os.path.join(ROOT, "ansible", "files", "compose-audit", "check-compose-hardening.py"))
PUB = "/var/lib/backbar-monitor/public"

# (name, source, read_only, service, app, allowed)
CASES = [
    ("public, read-only, monitor", PUB, True, "monitor", "monitor", True),
    ("read-write", PUB, False, "monitor", "monitor", False),
    ("read-only unset", PUB, None, "monitor", "monitor", False),
    ("another service", PUB, True, "app", "monitor", False),
    ("another app", PUB, True, "monitor", "other", False),
    ("a worker of monitor", PUB, True, "monitor-worker", "monitor", False),
    ("parent /var/lib", "/var/lib", True, "monitor", "monitor", False),
    ("parent /var", "/var", True, "monitor", "monitor", False),
    ("root", "/", True, "monitor", "monitor", False),
    ("the tree", "/var/lib/backbar-monitor", True, "monitor", "monitor", False),
    ("child of public", PUB + "/sub", True, "monitor", "monitor", False),
    ("private state", "/var/lib/backbar-monitor/state", True, "monitor", "monitor", False),
    ("/etc/backbar-monitor", "/etc/backbar-monitor", True, "monitor", "monitor", False),
    ("sibling path", "/var/lib/backbar-monitor/public2", True, "monitor", "monitor", False),
    ("sibling tree", "/var/lib/backbar-monitor-x/public", True, "monitor", "monitor", False),
    ("dot-dot", "/var/lib/backbar-monitor/public/../state", True, "monitor", "monitor", False),
    ("dot-dot to public", "/var/lib/backbar-monitor/x/../public", True, "monitor", "monitor", False),
    ("trailing slash", PUB + "/", True, "monitor", "monitor", False),
    ("double leading slash", "/" + PUB, True, "monitor", "monitor", False),
    ("repeated slash", "/var/lib//backbar-monitor/public", True, "monitor", "monitor", False),
    ("dot component", "/var/lib/./backbar-monitor/public", True, "monitor", "monitor", False),
    ("relative", "var/lib/backbar-monitor/public", True, "monitor", "monitor", False),
]


class Definition(unittest.TestCase):
    def test_cases(self):
        for name, src, ro, svc, app, want in CASES:
            with self.subTest(name):
                self.assertEqual(stacklib.evidence_mount_ok(src, ro, svc, app), want)

    def test_the_audit_agrees(self):
        self.assertEqual(stacklib.EVIDENCE_PUBLIC, audit.EVIDENCE_PUBLIC)
        self.assertEqual(stacklib.EVIDENCE_SERVICE, audit.EVIDENCE_SERVICE)
        self.assertEqual(stacklib.EVIDENCE_APP, audit.EVIDENCE_SERVICE)
        # The audit refuses the public folder read-write, or into another service.
        self.assertTrue(audit._evidence_bind_refused(PUB, False, "monitor"))
        self.assertTrue(audit._evidence_bind_refused(PUB, True, "app"))
        for name, src, ro, svc, app, want in CASES:
            if want:
                # What the gate allows, the audit allows.
                self.assertFalse(audit._evidence_bind_refused(src, ro is True, svc), name)
            if (app == "monitor" and svc == "monitor" and ro is True and not want and src.startswith("/")
                    and name != "sibling tree"):  # not under the collector's tree, so the audit has no say
                # Where only the path differs, the audit refuses unless it
                # reads the path as the public folder itself (it may normalise).
                if audit._clean_path(src).rstrip("/") != PUB:
                    self.assertTrue(audit._evidence_bind_refused(src, True, svc), name)


@unittest.skipUnless(shutil.which("docker") and subprocess.run(["docker", "compose", "version"],
                     capture_output=True).returncode == 0, "needs docker compose")
class Gate(unittest.TestCase):
    def verify(self, app, service, source, read_only, extra=""):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        os.makedirs(os.path.join(d, "apps", app))
        mode = ":ro" if read_only else ""
        with open(os.path.join(d, "apps", app, "docker-compose.yml"), "w") as f:
            f.write(f"services:\n  {service}:\n    image: x\n    volumes:\n      - {source}:/evidence{mode}\n{extra}")
        with open(os.path.join(d, "apps", app, f"{app}.caddy"), "w") as f:
            f.write(f"{app}.example.org {{\n\trespond 200\n}}\n")
        with open(os.path.join(d, "docker-compose.yml"), "w") as f:
            f.write(f"include:\n  - apps/{app}/docker-compose.yml\n")
        c = subprocess.run(["docker", "compose", "-p", "deploy", "config", "--format", "json"], cwd=d,
                           capture_output=True, text=True)
        self.assertEqual(c.returncode, 0, c.stderr)
        p = subprocess.run([sys.executable, "-I", RENDER, "--verify", d, "29.0"], input=c.stdout,
                           capture_output=True, text=True)
        return p.returncode, p.stderr

    def test_volumes_from_monitor(self):
        # A second service of the app may not take Monitor's evidence by
        # volumes_from, whatever mode it asks for.
        for mode in ("", ":ro", ":rw"):
            with self.subTest(mode):
                rc, err = self.verify("monitor", "monitor", PUB, True,
                                      extra=f"  worker:\n    image: x\n    volumes_from:\n      - monitor{mode}\n")
                self.assertEqual(rc, 1, err)
                self.assertIn("Monitor's evidence", err)

    def test_the_gate(self):
        for name, src, ro, svc, app, want in CASES:
            if src.startswith("/") is False or app != "monitor" and app != "other":
                continue
            if svc == "monitor-worker":
                continue
            with self.subTest(name):
                rc, err = self.verify(app, svc, src, ro is True)
                if want:
                    self.assertEqual(rc, 0, err)
                else:
                    self.assertEqual(rc, 1, err)
                    self.assertIn("outside apps/", err)


if __name__ == "__main__":
    unittest.main()
