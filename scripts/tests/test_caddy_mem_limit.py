#!/usr/bin/env python3
"""vps-deploy sizes Caddy's memory limit from the host's memory, and a host of
1800 MiB or more (a 2 GB server) keeps the 256m it always had, as does a
compose file read without vps-deploy. Run: python3 scripts/tests/test_caddy_mem_limit.py"""

import os
import re
import subprocess
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
TEMPLATE = os.path.join(ROOT, "ansible", "roles", "deploy-user", "templates", "vps-deploy.j2")
COMPOSE = os.path.join(ROOT, "docker", "caddy.base.yml")


def pathlib_write(path):
    with open(path, "w") as fh:
        fh.write("MemTotal:  2014000 kB\n")


def block():
    text = open(TEMPLATE, encoding="utf-8").read()
    m = re.search(r"^vps_host_mb=.*?^unset vps_host_mb.*?$", text, re.S | re.M)
    assert m, "the Caddy memory block is not in vps-deploy.j2"
    return m.group(0).replace("/proc/meminfo", "$MEMINFO")


def limit_for(mem_kb):
    with tempfile.TemporaryDirectory() as d:
        info = os.path.join(d, "meminfo")
        with open(info, "w") as fh:
            fh.write(f"MemTotal:  {mem_kb} kB\n" if mem_kb is not None else "")
        script = block() + '\necho "$VPS_CADDY_MEM_LIMIT"\n'
        out = subprocess.run(["bash", "-c", "set -eu\n" + script], env={"MEMINFO": info, "PATH": os.environ["PATH"]},
                             capture_output=True, text=True, check=True)
        return out.stdout.strip()


class CaddyMemLimit(unittest.TestCase):
    def test_two_gb_and_over_unchanged(self):
        # A 2 GB plan shows about 1967 MiB; a 1800 MiB host is the line.
        for mib in (1800, 1967, 3900, 16000):
            self.assertEqual(limit_for(mib * 1024), "256m", mib)

    def test_one_gb(self):
        self.assertEqual(limit_for(979052), "382m")  # 956 MiB, as a 1 GB plan shows

    def test_between(self):
        self.assertEqual(limit_for(1500 * 1024), "384m")
        self.assertEqual(limit_for(1799 * 1024), "384m")

    def test_small_hosts_keep_the_floor(self):
        self.assertEqual(limit_for(463724), "256m")
        self.assertEqual(limit_for(100 * 1024), "256m")

    def test_unreadable_memory_keeps_256m(self):
        self.assertEqual(limit_for(None), "256m")

    def test_compose_default_is_the_old_figure(self):
        text = open(COMPOSE, encoding="utf-8").read()
        self.assertIn("mem_limit: ${VPS_CADDY_MEM_LIMIT:-256m}", text)

    def test_value_is_computed_not_inherited(self):
        # The block never reads a VPS_CADDY_MEM_LIMIT it was handed.
        with tempfile.TemporaryDirectory() as d:
            info = os.path.join(d, "meminfo")
            pathlib_write(info)
            out = subprocess.run(["bash", "-c", "set -eu\n" + block() + '\necho "$VPS_CADDY_MEM_LIMIT"\n'],
                                 env={"MEMINFO": info, "PATH": os.environ["PATH"], "VPS_CADDY_MEM_LIMIT": "9999m"},
                                 capture_output=True, text=True, check=True)
            self.assertEqual(out.stdout.strip(), "256m")


if __name__ == "__main__":
    unittest.main()
