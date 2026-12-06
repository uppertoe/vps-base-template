#!/usr/bin/env python3
"""rule-map: keep the CIS rule map, the role tags, the tailoring and docs/08 in step.

ansible/cis/rule-map.tsv records, for every rule the CIS Level 2 Server
profile selects, how the scaffold answers it:

    implemented   a task in the named role carries the tag cis:<rule>
    default       Ubuntu 24.04 already meets the rule and no task changes it
    excepted      the tailoring deselects the rule; the third column names the
                  docs/08 section that gives the reason
    notapplicable the scanner finds the rule does not apply to these servers
    open          a known gap, left selected so that the scan keeps reporting it

    rule-map.py check [--datastream DS]
        Fail on a selected rule missing from the map, a map row for a rule the
        profile does not select, a cis: tag naming a rule the map does not
        list, an implemented rule with no tagged task in its role, an
        excepted rule whose section is not defined, or a tailoring file or
        docs/08 section that differs from what "write" would produce. With
        DS (the pinned ComplianceAsCode datastream), also fail when
        ansible/cis/profile-rules.tsv differs from the datastream.

    rule-map.py write
        Regenerate the tailoring file and the generated part of docs/08 from
        the map.

    rule-map.py profile DS
        Regenerate ansible/cis/profile-rules.tsv from the datastream: every
        rule the Level 2 Server profile selects, whether Level 1 selects it
        too, and its title.

Only the standard library and PyYAML (which Ansible brings) are used.
"""

from __future__ import annotations

import argparse
import html
import os
import re
import sys
import xml.etree.ElementTree as ET

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MAP = os.path.join(REPO, "ansible/cis/rule-map.tsv")
GROUPS = os.path.join(REPO, "ansible/cis/exception-groups.tsv")
PROFILE = os.path.join(REPO, "ansible/cis/profile-rules.tsv")
TAILORING = os.path.join(REPO, "ansible/files/openscap/ssg-ubuntu2404-tailoring.xml")
DOCS = os.path.join(REPO, "docs/08-security-model.md")
ROLES = os.path.join(REPO, "ansible/roles")

XCCDF = "{http://checklists.nist.gov/xccdf/1.2}"
RULE_PREFIX = "xccdf_org.ssgproject.content_rule_"
PROFILE_PREFIX = "xccdf_org.ssgproject.content_profile_"
STATUSES = ("implemented", "default", "excepted", "notapplicable", "open")
BEGIN = "<!-- cis-exceptions:begin (generated from ansible/cis/rule-map.tsv by scripts/cis/rule-map.py write; edit the map, not this section) -->"
END = "<!-- cis-exceptions:end -->"


def read_tsv(path: str, ncols: int) -> list[tuple[int, list[str]]]:
    rows = []
    with open(path, encoding="utf-8") as fh:
        for n, line in enumerate(fh, 1):
            line = line.rstrip("\n")
            if not line.strip() or line.startswith("#"):
                continue
            cols = line.split("\t")
            rows.append((n, (cols + [""] * ncols)[:ncols]))
    return rows


def load_profile() -> dict[str, dict]:
    out = {}
    for _, (rule, levels, title) in read_tsv(PROFILE, 3):
        out[rule] = {"levels": levels.split(","), "title": title}
    return out


def load_map(errors: list[str]) -> dict[str, dict]:
    out = {}
    for n, (rule, status, where, reason) in read_tsv(MAP, 4):
        where_ = f"rule-map.tsv:{n}"
        if rule in out:
            errors.append(f"{where_}: {rule} is listed twice")
        if status not in STATUSES:
            errors.append(f"{where_}: {rule}: status must be one of {', '.join(STATUSES)}")
        if status == "implemented" and not where:
            errors.append(f"{where_}: {rule}: an implemented rule names its role")
        if status == "excepted" and not where.startswith("docs/08#"):
            errors.append(f"{where_}: {rule}: an excepted rule names its docs/08 section as docs/08#<anchor>")
        if status in ("default", "notapplicable", "open") and not reason:
            errors.append(f"{where_}: {rule}: a {status} rule gives its reason")
        out[rule] = {"status": status, "where": where, "reason": reason, "line": n}
    return out


def load_groups() -> dict[str, dict]:
    out = {}
    for _, (anchor, title, text) in read_tsv(GROUPS, 3):
        out[anchor] = {"title": title, "text": text}
    return out


def slug(title: str) -> str:
    """GitHub's heading anchor."""
    s = re.sub(r"[^\w\- ]", "", title.lower().replace("`", ""))
    return s.replace(" ", "-")


def task_tags() -> dict[str, list[str]]:
    """Every cis:<rule> tag in the roles' task files, as rule -> [role:file]."""
    import yaml

    found: dict[str, list[str]] = {}

    def walk(items, role, rel):
        for item in items or []:
            if not isinstance(item, dict):
                continue
            tags = item.get("tags", [])
            if isinstance(tags, str):
                tags = [t.strip() for t in tags.split(",")]
            for tag in tags:
                if isinstance(tag, str) and tag.startswith("cis:"):
                    found.setdefault(tag[4:], []).append(f"{role}:{rel}")
            for key in ("block", "rescue", "always"):
                walk(item.get(key), role, rel)

    for role in sorted(os.listdir(ROLES)):
        tasks = os.path.join(ROLES, role, "tasks")
        if not os.path.isdir(tasks):
            continue
        for name in sorted(os.listdir(tasks)):
            if name.endswith((".yml", ".yaml")):
                with open(os.path.join(tasks, name), encoding="utf-8") as fh:
                    walk(yaml.safe_load(fh), role, f"tasks/{name}")
    return found


def render_tailoring(rules: dict, profile: dict, groups: dict) -> str:
    def profile_block(level: str, base: str) -> str:
        lines = [f'\t<xccdf-1.2:Profile id="{PROFILE_PREFIX}{base}_cloud_vps" extends="{PROFILE_PREFIX}{base}">',
                 f'\t\t<xccdf-1.2:title override="true">CIS Ubuntu 24.04 {level.upper()} Server - vps-scaffold cloud VPS tailoring</xccdf-1.2:title>']
        by_group: dict[str, list[str]] = {}
        for rule in sorted(rules):
            r = rules[rule]
            if r["status"] == "excepted" and rule in profile and level in profile[rule]["levels"]:
                by_group.setdefault(r["where"].split("#", 1)[1], []).append(rule)
        for anchor in sorted(by_group, key=lambda a: groups.get(a, {}).get("title", a)):
            title = groups.get(anchor, {}).get("title", anchor)
            lines.append(f"\t\t<!-- {html.escape(title, quote=False).replace('--', '-')}: docs/08-security-model.md#{anchor} -->")
            for rule in by_group[anchor]:
                lines.append(f'\t\t<xccdf-1.2:select idref="{RULE_PREFIX}{rule}" selected="false"/>')
        lines.append("\t</xccdf-1.2:Profile>")
        return "\n".join(lines)

    return "\n".join([
        '<?xml version="1.0" ?>',
        "<!--",
        "  OpenSCAP XCCDF tailoring for servers built by vps-scaffold.",
        "",
        "  GENERATED from ansible/cis/rule-map.tsv by scripts/cis/rule-map.py write.",
        "  Do not edit by hand: change the map (status \"excepted\" deselects a rule)",
        "  and regenerate. CI fails while this file and the map differ.",
        "",
        "  Each profile extends the CIS Ubuntu 24.04 v1.0.0 profile of the same level",
        "  and deselects the rules the scaffold accepts as exceptions. The reason for",
        "  each group is in the docs/08-security-model.md section named beside it.",
        "-->",
        '<xccdf-1.2:Tailoring xmlns:xccdf-1.2="http://checklists.nist.gov/xccdf/1.2" id="xccdf_auto_tailoring_default">',
        '\t<xccdf-1.2:benchmark href="ssg-ubuntu2404-ds.xml"/>',
        '\t<xccdf-1.2:version time="2026-12-06T00:00:00">2</xccdf-1.2:version>',
        profile_block("l1", "cis_level1_server"),
        profile_block("l2", "cis_level2_server"),
        "</xccdf-1.2:Tailoring>",
        "",
    ])


def render_docs(rules: dict, profile: dict, groups: dict) -> str:
    out = [BEGIN, ""]
    by_group: dict[str, list[str]] = {}
    for rule in sorted(rules):
        if rules[rule]["status"] == "excepted":
            by_group.setdefault(rules[rule]["where"].split("#", 1)[1], []).append(rule)
    for anchor in sorted(by_group, key=lambda a: groups.get(a, {}).get("title", a)):
        g = groups.get(anchor, {"title": anchor, "text": ""})
        out.append(f"#### {g['title']}")
        out.append("")
        out.append(g["text"])
        out.append("")
        names = []
        for rule in by_group[anchor]:
            lv = profile.get(rule, {}).get("levels", [])
            names.append(f"`{rule}`" + ("" if "l1" in lv else " (Level 2 only)"))
        out.append("Rules: " + ", ".join(names) + ".")
        out.append("")
    out.append(END)
    return "\n".join(out)


def splice_docs(text: str, block: str) -> str:
    if BEGIN not in text or END not in text:
        raise SystemExit(f"rule-map: {DOCS} has no generated section ({BEGIN[:40]}...)")
    a = text.index(BEGIN)
    b = text.index(END) + len(END)
    return text[:a] + block + text[b:]


def check(args) -> int:
    errors: list[str] = []
    profile = load_profile()
    rules = load_map(errors)
    groups = load_groups()
    tags = task_tags()
    for rule in sorted(set(profile) - set(rules)):
        errors.append(f"{rule}: selected by the Level 2 profile but missing from rule-map.tsv")
    for rule in sorted(set(rules) - set(profile)):
        errors.append(f"rule-map.tsv:{rules[rule]['line']}: {rule} is not selected by the Level 2 profile")
    for rule, places in sorted(tags.items()):
        if rule not in rules:
            errors.append(f"{', '.join(places)}: tag cis:{rule} names a rule the map does not list")
        elif rules[rule]["status"] != "implemented":
            errors.append(f"{', '.join(places)}: tag cis:{rule} is on a task, but the map marks the rule {rules[rule]['status']}")
    for rule, r in sorted(rules.items()):
        if r["status"] == "implemented":
            roles = {p.split(":", 1)[0] for p in tags.get(rule, [])}
            if r["where"] not in roles:
                errors.append(f"rule-map.tsv:{r['line']}: {rule} is implemented in {r['where']}, "
                              f"but no task there carries the tag cis:{rule}")
        if r["status"] == "excepted":
            anchor = r["where"].split("#", 1)[1] if "#" in r["where"] else ""
            if anchor not in groups:
                errors.append(f"rule-map.tsv:{r['line']}: {rule}: no section {anchor!r} in exception-groups.tsv")
    for anchor, g in groups.items():
        if slug(g["title"]) != anchor:
            errors.append(f"exception-groups.tsv: {anchor}: the title's anchor is {slug(g['title'])!r}")
    with open(TAILORING, encoding="utf-8") as fh:
        if fh.read() != render_tailoring(rules, profile, groups):
            errors.append(f"{os.path.relpath(TAILORING, REPO)} differs from the map: run scripts/cis/rule-map.py write")
    with open(DOCS, encoding="utf-8") as fh:
        text = fh.read()
    if BEGIN not in text or splice_docs(text, render_docs(rules, profile, groups)) != text:
        errors.append("docs/08-security-model.md's exceptions section differs from the map: run scripts/cis/rule-map.py write")
    if args.datastream:
        if read_profile_text(args.datastream) != open(PROFILE, encoding="utf-8").read():
            errors.append(f"ansible/cis/profile-rules.tsv differs from {args.datastream}: run scripts/cis/rule-map.py profile")
    for e in errors:
        print(f"rule-map: {e}", file=sys.stderr)
    counts = {s: sum(1 for r in rules.values() if r["status"] == s) for s in STATUSES}
    if not errors:
        print(f"rule-map: OK ({len(rules)} rules: " + ", ".join(f"{v} {k}" for k, v in counts.items())
              + f"; {sum(len(v) for v in tags.values())} tags)")
    return 1 if errors else 0


def write(_args) -> int:
    errors: list[str] = []
    profile, rules, groups = load_profile(), load_map(errors), load_groups()
    if errors:
        for e in errors:
            print(f"rule-map: {e}", file=sys.stderr)
        return 1
    with open(TAILORING, "w", encoding="utf-8") as fh:
        fh.write(render_tailoring(rules, profile, groups))
    with open(DOCS, encoding="utf-8") as fh:
        text = fh.read()
    with open(DOCS, "w", encoding="utf-8") as fh:
        fh.write(splice_docs(text, render_docs(rules, profile, groups)))
    print("rule-map: wrote the tailoring file and docs/08's exceptions section")
    return 0


def read_profile_text(ds: str) -> str:
    root = ET.parse(ds).getroot()
    bench = root.find(f".//{XCCDF}Benchmark")
    rules = {r.get("id"): r for r in bench.iter(f"{XCCDF}Rule")}
    profiles = {p.get("id"): p for p in bench.iter(f"{XCCDF}Profile")}

    def selected(pid: str) -> set[str]:
        p = profiles[pid]
        sel = selected(p.get("extends")) if p.get("extends") else set()
        for s in p.findall(f"{XCCDF}select"):
            rid = s.get("idref")
            if rid in rules:
                (sel.add if s.get("selected") == "true" else sel.discard)(rid)
        return sel

    l1 = selected(PROFILE_PREFIX + "cis_level1_server")
    l2 = selected(PROFILE_PREFIX + "cis_level2_server")
    lines = ["# Every rule the CIS Level 2 Server profile selects in the pinned ComplianceAsCode",
             "# datastream, the levels that select it and its title. GENERATED by",
             "# scripts/cis/rule-map.py profile; regenerate when the pin moves.", ""]
    for rid in sorted(l2):
        title = " ".join((rules[rid].findtext(f"{XCCDF}title") or "").split())
        levels = "l1,l2" if rid in l1 else "l2"
        lines.append(f"{rid[len(RULE_PREFIX):]}\t{levels}\t{title}")
    return "\n".join(lines) + "\n"


def profile_cmd(args) -> int:
    with open(PROFILE, "w", encoding="utf-8") as fh:
        fh.write(read_profile_text(args.datastream))
    print(f"rule-map: wrote {os.path.relpath(PROFILE, REPO)}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check")
    p.add_argument("--datastream")
    sub.add_parser("write")
    p = sub.add_parser("profile")
    p.add_argument("datastream")
    args = ap.parse_args()
    return {"check": check, "write": write, "profile": profile_cmd}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
