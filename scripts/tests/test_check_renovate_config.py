#!/usr/bin/env python3
"""GitHub Actions updates are high risk: the scaffold's Renovate config and
check-renovate-config.py's warning about a server's config.

  python3 scripts/tests/test_check_renovate_config.py

1. The scaffold's renovate.json5, with its packageRules applied in order as
   Renovate applies them (a later matching rule overrides an earlier one),
   stages GitHub Actions releases and releases of the images workflows run:
   each waits at least 14 days and then automerges in a pull request of its
   own. A digest update of either, which Renovate cannot date, is not
   automerged.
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
           "minimumReleaseAge": config.get("minimumReleaseAge"), "groupName": None, "addLabels": []}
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
        for key in ("automerge", "minimumReleaseAge", "groupName"):
            if key in rule:
                out[key] = rule[key]
        out["addLabels"] = out["addLabels"] + rule.get("addLabels", [])
    return out


config = json.loads(crc.strip_json5((ROOT / "renovate.json5").read_text()))
WORKFLOWS = (".github/workflows/ci.yml", "server-files/.github/workflows/ci.yml")
for manager in ("github-actions", "custom.regex"):
    what = "GitHub Actions" if manager == "github-actions" else "workflow tool image"
    for wf in WORKFLOWS:
        for update_type in ("major", "minor", "patch"):
            e = effective(config, manager, update_type, wf)
            days = crc.age_days(e["minimumReleaseAge"])
            report(e["automerge"] is True and days is not None and days >= 14 and e["groupName"] is None,
                   f"scaffold config: a {what} {update_type} release in {wf} waits 14 days, then "
                   "automerges in a pull request of its own", str(e))
        for update_type in ("digest", "pin", "pinDigest"):
            e = effective(config, manager, update_type, wf)
            if manager == "github-actions":
                report(e["automerge"] is False,
                       f"scaffold config: a {what} {update_type} update in {wf} is read by a person", str(e))
            else:
                report(e["automerge"] is True and "staged-by-pr-age" in e["addLabels"],
                       f"scaffold config: a {what} {update_type} update in {wf} is staged by pull request "
                       "age (label staged-by-pr-age)", str(e))
e = effective(config, "custom.regex", "digest", "ansible/roles/vuln-scan/defaults/main.yml")
report(e["automerge"] is True, "scaffold config: an Ansible-pinned image digest still automerges", str(e))
e = effective(config, "docker-compose", "digest", "docker/caddy.base.yml")
report(e["automerge"] is True, "scaffold config: the Caddy base digest still automerges", str(e))
report(config.get("automergeType") == "pr-comment"
       and not any(r.get("automergeType") not in (None, "pr-comment") for r in config.get("packageRules", [])),
       "scaffold config: Renovate only comments; the named-check gate is the only merge path")


def run(cfg_text):
    with tempfile.TemporaryDirectory() as tmp:
        p = pathlib.Path(tmp) / "renovate.json5"
        p.write_text(cfg_text)
        return subprocess.run([sys.executable, "-I", str(CHECKER), str(p)], capture_output=True, text=True)


def rules(*rs):
    return json.dumps({"automergeType": "pr-comment", "packageRules": list(rs)})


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
PRC = {"automergeType": "pr-comment"}
table += [
    ("automerge with Renovate allowed to merge by itself",
     json.dumps({"packageRules": [{"matchManagers": ["docker-compose"], "matchUpdateTypes": ["digest"],
                                   "automerge": True}]}),
     ["Renovate may merge by itself"]),
    ("automerge with pr-comment at the top",
     json.dumps({**PRC, "packageRules": [{"matchManagers": ["docker-compose"], "matchUpdateTypes": ["digest"],
                                          "automerge": True}]}), []),
    ("pr-comment at the top but a rule sets pr",
     json.dumps({**PRC, "packageRules": [{"description": "x", "matchManagers": ["docker-compose"],
                                          "automerge": True, "automergeType": "pr"}]}),
     ["also set in: x"]),
    ("nothing automerged, no pr-comment needed",
     json.dumps({"packageRules": [{"matchManagers": ["docker-compose"], "automerge": False}]}), []),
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

# --- The shared server preset (renovate/server.json5) -------------------------
PRESET_REF = "github>uppertoe/vps-base-template//renovate/server.json5"
preset_text = (ROOT / "renovate/server.json5").read_text()
preset = json.loads(crc.strip_json5(preset_text))
report(preset.get("automergeType") == "pr-comment"
       and not any(r.get("automergeType") not in (None, "pr-comment") for r in preset["packageRules"]),
       "server preset: Renovate only comments; the named-check gate is the only merge path")

# A server that extends the preset and holds only its first-party rule. The
# rule leaves the gateway out with a leading "!", as the server template does.
LOCAL = {
    "extends": ["config:recommended", PRESET_REF],
    "packageRules": [{
        "description": "First-party app images update in their own group",
        "matchDatasources": ["docker"],
        "matchPackageNames": ["ghcr.io/uppertoe/**", "!ghcr.io/uppertoe/vps-scaffold-auth"],
        "matchUpdateTypes": ["digest", "pin", "pinDigest"],
        "minimumReleaseAge": "0 days",
        "groupName": "first-party image digests",
        "automerge": True,
        "rebaseWhen": "conflicted",
    }],
}


def rule_applies(rule, package, manager, update_type, datasource="docker"):
    """Whether one packageRule matches one update, for the matchers these configs use."""
    def glob(pattern, name):
        return fnmatch.fnmatch(name, pattern.replace("**", "*"))
    if "matchManagers" in rule and manager not in rule["matchManagers"]:
        return False
    if "matchUpdateTypes" in rule and update_type not in rule["matchUpdateTypes"]:
        return False
    if "matchDatasources" in rule and datasource not in rule["matchDatasources"]:
        return False
    if "matchCategories" in rule:
        category = {"docker-compose": "docker", "dockerfile": "docker", "github-actions": "ci"}.get(manager)
        if category not in rule["matchCategories"]:
            return False
    if "matchPackageNames" in rule:
        names = rule["matchPackageNames"]
        positive = [n for n in names if not n.startswith("!")]
        negative = [n[1:] for n in names if n.startswith("!")]
        if positive and not any(glob(n, package) for n in positive):
            return False
        if any(glob(n, package) for n in negative):
            return False
    return True


def applied(config, package, manager, update_type, datasource="docker"):
    out = {}
    for rule in with_effective_rules(config):
        if rule_applies(rule, package, manager, update_type, datasource):
            for key in ("automerge", "minimumReleaseAge", "groupName", "enabled", "pinDigests", "rebaseWhen"):
                if key in rule:
                    out[key] = rule[key]
    return out


def with_effective_rules(config):
    return crc.with_presets(config)["packageRules"]


GATEWAY = "ghcr.io/uppertoe/vps-scaffold-auth"
e = applied(LOCAL, GATEWAY, "docker-compose", "digest")
report(e.get("automerge") is False and e.get("groupName") == "sign-in gateway",
       "server preset: a gateway digest is held, in its own pull request, behind the first-party rule", str(e))
e = applied(LOCAL, GATEWAY, "docker-compose", "major")
report(e.get("automerge") is False and e.get("groupName") == "sign-in gateway",
       "server preset: a gateway release is held too", str(e))
e = applied(LOCAL, "ghcr.io/uppertoe/narrator", "docker-compose", "digest")
report(e.get("automerge") is True and e.get("groupName") == "first-party image digests"
       and e.get("minimumReleaseAge") == "0 days",
       "server preset: a first-party digest automerges at once in the first-party group", str(e))
e = applied(LOCAL, "caddy", "docker-compose", "digest")
report(e.get("automerge") is True and e.get("groupName") == "docker image digests"
       and e.get("minimumReleaseAge") == "3 days",
       "server preset: a third-party digest waits 3 days and joins the digest group", str(e))
e = applied(LOCAL, "caddy", "docker-compose", "minor")
report(not e.get("automerge"), "server preset: a third-party version bump is left to a person", str(e))
e = applied(LOCAL, "postgres", "docker-compose", "major")
report(e.get("enabled") is False, "server preset: no Postgres major update", str(e))
e = applied(LOCAL, "postgres", "docker-compose", "minor")
report(e.get("enabled") is not False, "server preset: a Postgres minor update is still proposed", str(e))
e = applied(LOCAL, "actions/checkout", "github-actions", "digest", "github-tags")
report(e.get("automerge") is False, "server preset: an Actions digest update is read by a person", str(e))
for ut in ("major", "minor", "patch", "replacement"):
    e = applied(LOCAL, "actions/checkout", "github-actions", ut, "github-tags")
    report(e.get("automerge") is True and crc.age_days(e.get("minimumReleaseAge")) >= 14,
           f"server preset: an Actions {ut} release waits 14 days, then automerges", str(e))
e = applied(LOCAL, "scaffold", "git-submodules", "digest", "git-refs")
report(e.get("automerge") is True, "server preset: a scaffold bump automerges once CI is green", str(e))
bump = [r for r in preset["packageRules"] if "git-submodules" in r.get("matchManagers", [])][0]
cmd = bump["postUpgradeTasks"]["commands"][0]
report("exec bash scaffold/scripts/server/check-server-files.sh --fix" in cmd and "merge-base --is-ancestor HEAD FETCH_HEAD" in cmd
       and bump["postUpgradeTasks"]["executionMode"] == "branch",
       "server preset: the scaffold bump runs the verified command, never the server's shim", cmd)

# The reason for the "!": without it the later first-party rule takes the gateway back.
unsafe = json.loads(json.dumps(LOCAL))
unsafe["packageRules"][0]["matchPackageNames"] = ["ghcr.io/uppertoe/**"]
e = applied(unsafe, GATEWAY, "docker-compose", "digest")
report(e.get("automerge") is True and e.get("groupName") == "first-party image digests",
       "server preset: without the leading ! a first-party rule would automerge the gateway (why the template has it)", str(e))

# The checks hold the assembled config, and the preset is enough for ignorePaths.
manifest = [l.split() for l in (ROOT / "server-files/MANIFEST").read_text().splitlines()
            if l.strip() and not l.startswith("#")]
live = [p for k, p in manifest if p.startswith(".github/workflows/") and k in ("exact", "ref", "optional")
        and any(l.lstrip(" -").startswith("uses:") for l in (ROOT / "server-files" / p).read_text().splitlines())]
retired = [p for k, p in manifest if p.startswith(".github/workflows/") and k == "retired"]
report(bool(live), "server preset: the MANIFEST names managed workflows with action references", str(live))
ignored = preset["ignorePaths"]
report(all(p in ignored for p in live + retired),
       "server preset: ignorePaths holds every workflow the MANIFEST names with an action reference, and every retired one",
       str([p for p in live + retired if p not in ignored]))
proc = subprocess.run(
    [sys.executable, "-I", str(CHECKER), str(ROOT / "renovate/server.json5")]
    + [a for p in live for a in ("--managed-workflow", p)], capture_output=True, text=True)
report(proc.returncode == 0 and not proc.stderr.strip(), "server preset: the checker passes it with every managed workflow, and no warning",
       proc.stderr + proc.stdout)
with tempfile.TemporaryDirectory() as tmp:
    cfg = pathlib.Path(tmp) / "renovate.json5"
    cfg.write_text(json.dumps(LOCAL))
    proc = subprocess.run([sys.executable, "-I", str(CHECKER), str(cfg)]
                          + [a for p in live for a in ("--managed-workflow", p)], capture_output=True, text=True)
    report(proc.returncode == 0 and not proc.stderr.strip(),
           "server preset: a server that only extends it passes the checker, ignorePaths taken from the preset",
           proc.stderr + proc.stdout)
    cfg.write_text(json.dumps({"extends": ["config:recommended"]}))
    proc = subprocess.run([sys.executable, "-I", str(CHECKER), str(cfg), "--managed-workflow", live[0]],
                          capture_output=True, text=True)
    report(proc.returncode == 1 and "ignorePaths does not list" in proc.stdout,
           "server preset: a server that does not extend it is still held to ignorePaths", proc.stdout)
    # Renovate joins packageRules and customManagers but replaces ignorePaths, so a
    # server that sets its own ignorePaths loses the preset's and the checker says so.
    cfg.write_text(json.dumps({**LOCAL, "ignorePaths": ["extra/**"], "customManagers": [{"customType": "regex"}]}))
    merged = crc.with_presets(json.loads(cfg.read_text()))
    base = crc.with_presets({"extends": [PRESET_REF]})
    report(merged["ignorePaths"] == ["extra/**"] and len(merged["packageRules"]) == len(base["packageRules"]) + 1
           and len(merged["customManagers"]) == len(base["customManagers"]) + 1,
           "server preset: packageRules and customManagers are joined with the preset's, ignorePaths is replaced (as in Renovate)",
           str(merged["ignorePaths"]))
    proc = subprocess.run([sys.executable, "-I", str(CHECKER), str(cfg), "--managed-workflow", live[0]],
                          capture_output=True, text=True)
    report(proc.returncode == 1 and "ignorePaths does not list" in proc.stdout,
           "server preset: a server that replaces ignorePaths is held to the managed workflows", proc.stdout)
    # a hostile local rule that automerges Actions digests is still warned about
    cfg.write_text(json.dumps({**LOCAL, "packageRules": LOCAL["packageRules"] + [
        {"description": "oops", "matchManagers": GA, "matchUpdateTypes": ["digest"], "automerge": True}]}))
    proc = subprocess.run([sys.executable, "-I", str(CHECKER), str(cfg)], capture_output=True, text=True)
    report(proc.returncode == 0 and "'oops' automerges GitHub Actions digest updates" in proc.stderr,
           "server preset: the checker still warns about a local rule that automerges Actions digests", proc.stderr)
    # a preset name that does not exist is ignored, not a crash
    cfg.write_text(json.dumps({"extends": ["github>uppertoe/vps-base-template//renovate/nope.json5"]}))
    proc = subprocess.run([sys.executable, "-I", str(CHECKER), str(cfg)], capture_output=True, text=True)
    report(proc.returncode == 0, "server preset: an unknown preset name does not crash the checker", proc.stderr + proc.stdout)

if fails:
    print(f"{fails} failure(s)")
    sys.exit(1)
print("all Renovate config tests passed")
