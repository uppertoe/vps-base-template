#!/usr/bin/env python3
"""GitHub Actions updates are high risk: the scaffold's Renovate config and
check-renovate-config.py's warning about a server's config.

  python3 scripts/tests/test_check_renovate_config.py

1. The scaffold's renovate.json5, with its packageRules applied in order as
   Renovate applies them (a later matching rule overrides an earlier one),
   automerges no GitHub Actions update and no image a workflow runs, and
   makes every Actions release wait at least 14 days.
2. check-renovate-config.py warns, on stderr and without failing, about a
   rule that automerges Actions digest updates or Actions releases after less
   than 14 days, and stays quiet about rules that do neither.
"""
import fnmatch
import importlib.util
import json
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
CHECKER = ROOT / "scripts/server/check-renovate-config.py"

spec = importlib.util.spec_from_file_location("check_renovate_config", CHECKER)
crc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(crc)

fails = 0


def report(ok, label, detail=""):
    global fails
    print(f"{'ok  ' if ok else 'FAIL'} {label}")
    if not ok:
        fails += 1
        if detail:
            print("  " + detail.replace("\n", "\n  "))


def effective(config, manager, update_type, file_name):
    """The automerge and minimumReleaseAge Renovate would apply to one update."""
    out = {"automerge": config.get("automerge", False),
           "minimumReleaseAge": config.get("minimumReleaseAge")}
    for rule in config.get("packageRules", []):
        if "matchManagers" in rule and manager not in rule["matchManagers"]:
            continue
        if "matchUpdateTypes" in rule and update_type not in rule["matchUpdateTypes"]:
            continue
        if "matchFileNames" in rule and not any(
                fnmatch.fnmatch(file_name, g.replace("**", "*")) for g in rule["matchFileNames"]):
            continue
        if any(k in rule for k in ("matchDatasources", "matchPackageNames", "matchCategories")):
            continue  # none of the scaffold's Actions rules use these
        for key in ("automerge", "minimumReleaseAge"):
            if key in rule:
                out[key] = rule[key]
    return out


config = json.loads(crc.strip_json5((ROOT / "renovate.json5").read_text()))
for update_type in ("major", "minor", "patch", "digest", "pin", "pinDigest"):
    for wf in (".github/workflows/ci.yml", "server-files/.github/workflows/ci.yml"):
        e = effective(config, "github-actions", update_type, wf)
        report(e["automerge"] is False,
               f"scaffold config: a GitHub Actions {update_type} update in {wf} is not automerged", str(e))
    if update_type in ("major", "minor", "patch"):
        e = effective(config, "github-actions", update_type, ".github/workflows/ci.yml")
        days = crc.age_days(e["minimumReleaseAge"])
        report(days is not None and days >= 14,
               f"scaffold config: a GitHub Actions {update_type} release waits 14 days", str(e))
for wf in (".github/workflows/ci.yml", "server-files/.github/workflows/container-security.yml"):
    e = effective(config, "custom.regex", "digest", wf)
    report(e["automerge"] is False, f"scaffold config: an image run by {wf} is not automerged", str(e))
e = effective(config, "custom.regex", "digest", "ansible/roles/vuln-scan/defaults/main.yml")
report(e["automerge"] is True, "scaffold config: an Ansible-pinned image digest still automerges", str(e))
e = effective(config, "docker-compose", "digest", "docker/caddy.base.yml")
report(e["automerge"] is True, "scaffold config: the Caddy base digest still automerges", str(e))


def run(cfg_text):
    with tempfile.TemporaryDirectory() as tmp:
        p = pathlib.Path(tmp) / "renovate.json5"
        p.write_text(cfg_text)
        return subprocess.run([sys.executable, "-I", str(CHECKER), str(p)], capture_output=True, text=True)


def rules(*rs):
    return json.dumps({"packageRules": list(rs)})


GA = ["github-actions"]
table = [
    ("the instance template's rules (digest automerge, 3-day releases)",
     rules({"description": "digests", "matchManagers": GA, "matchUpdateTypes": ["digest", "pin", "pinDigest"], "automerge": True},
           {"description": "releases", "matchManagers": GA, "matchUpdateTypes": ["major", "minor", "patch"],
            "minimumReleaseAge": "3 days", "automerge": True}),
     ["'digests' automerges GitHub Actions digest updates", "'releases' automerges GitHub Actions updates after \"3 days\""]),
    ("releases automerged after 14 days",
     rules({"description": "r", "matchManagers": GA, "matchUpdateTypes": ["major", "minor", "patch"],
            "minimumReleaseAge": "14 days", "automerge": True}), []),
    ("releases automerged after 2 weeks",
     rules({"description": "r", "matchManagers": GA, "matchUpdateTypes": ["minor"],
            "minimumReleaseAge": "2 weeks", "automerge": True}), []),
    ("releases automerged after 10 days",
     rules({"description": "r", "matchManagers": GA, "matchUpdateTypes": ["minor"],
            "minimumReleaseAge": "10 days", "automerge": True}), ["after \"10 days\""]),
    ("an age Renovate's format allows but this check cannot read",
     rules({"description": "r", "matchManagers": GA, "matchUpdateTypes": ["minor"],
            "minimumReleaseAge": "soon", "automerge": True}), ["after \"soon\""]),
    ("every Actions update automerged with no types named",
     rules({"description": "all", "matchManagers": GA, "automerge": True}),
     ["automerges GitHub Actions digest updates", "after \"no wait\""]),
    ("Actions updates not automerged",
     rules({"description": "r", "matchManagers": GA, "automerge": False}), []),
    ("an image digest rule that automerges",
     rules({"description": "img", "matchManagers": ["docker-compose"], "matchUpdateTypes": ["digest"], "automerge": True}), []),
]
for label, cfg, expected in table:
    proc = run(cfg)
    warnings = [l for l in proc.stderr.splitlines() if "warning:" in l]
    ok = proc.returncode == 0 and len(warnings) == len(expected) and all(
        any(x in w for w in warnings) for x in expected)
    report(ok, f"server config, {label}: {len(expected)} warning(s), exit 0",
           f"rc={proc.returncode}\n{proc.stderr}{proc.stdout}")

proc = subprocess.run([sys.executable, "-I", str(CHECKER), str(ROOT / "renovate.json5")], capture_output=True, text=True)
report(proc.returncode == 0 and not proc.stderr.strip(), "the scaffold's renovate.json5 passes with no warning",
       proc.stderr + proc.stdout)

if fails:
    print(f"{fails} failure(s)")
    sys.exit(1)
print("all Renovate config tests passed")
