#!/usr/bin/env python3
"""check-renovate-config.py -- hold a Renovate config to two lessons.

  python3 check-renovate-config.py CONFIG [--managed-workflow PATH ...]

1. No packageRule that matches digest updates may set minimumReleaseAge,
   unless minimumReleaseAgeBehaviour is "timestamp-optional" (in the rule or
   at the top level). Renovate cannot date a Docker digest, and under the
   default "timestamp-required" an age requirement leaves every digest bump
   pending for ever; the third-party digest group froze silently from July to
   September 2026 this way.

2. Each --managed-workflow path must be skipped by the config's ignorePaths.
   The scaffold's workflow copies change only through a scaffold bump and
   check-server-files.sh --fix; a Renovate bump inside one fails the drift
   check instead (the codeql-action bumps of November 2026).

The config is JSON5 as Renovate writes it: comments and trailing commas are
removed before parsing. Exits 1 with one line per problem.
"""
import fnmatch
import json
import re
import sys


def strip_json5(text):
    """Remove // and /* */ comments outside strings, then trailing commas."""
    out, i, n = [], 0, len(text)
    quote = None
    while i < n:
        c = text[i]
        if quote:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if c == quote:
                quote = None
            i += 1
            continue
        if c in "\"'":
            quote = c
            out.append(c)
            i += 1
            continue
        if text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        out.append(c)
        i += 1
    return re.sub(r",(\s*[}\]])", r"\1", "".join(out))


def as_list(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0 if argv else 2
    path, rest = argv[0], argv[1:]
    managed = []
    while rest:
        if rest[0] == "--managed-workflow" and len(rest) > 1:
            managed.append(rest[1])
            rest = rest[2:]
        else:
            print(f"check-renovate-config: unknown argument {rest[0]}", file=sys.stderr)
            return 2
    try:
        config = json.loads(strip_json5(open(path, encoding="utf-8").read()))
    except (OSError, ValueError) as exc:
        print(f"check-renovate-config: {path} could not be read as JSON5 ({exc}); "
              "correct the syntax, then run this check again.")
        return 1

    problems = []
    top_behaviour = config.get("minimumReleaseAgeBehaviour")
    for n, rule in enumerate(config.get("packageRules") or [], 1):
        if not isinstance(rule, dict):
            continue
        types = as_list(rule.get("matchUpdateTypes"))
        age = rule.get("minimumReleaseAge")
        behaviour = rule.get("minimumReleaseAgeBehaviour", top_behaviour)
        if ("digest" in types and age not in (None, "", "0", "0 days")
                and behaviour != "timestamp-optional"):
            label = rule.get("description") or rule.get("groupName") or f"packageRules[{n - 1}]"
            problems.append(
                f"{path}: the rule '{label}' matches digest updates and sets "
                f"minimumReleaseAge \"{age}\". Renovate cannot date a digest, so the "
                "bump would wait for ever; remove minimumReleaseAge from that rule, "
                "or set \"minimumReleaseAgeBehaviour\": \"timestamp-optional\" at "
                "the top of the config.")

    ignored = [p for p in as_list(config.get("ignorePaths")) if isinstance(p, str)]
    for wf in managed:
        if not any(wf == p or fnmatch.fnmatch(wf, p) or wf.startswith(p.rstrip("/") + "/")
                   for p in ignored):
            problems.append(
                f"{path}: ignorePaths does not list \"{wf}\". That workflow is the "
                "scaffold's managed copy, and a Renovate bump inside it fails the "
                "shared-files drift check; add \"" + wf + "\" to ignorePaths "
                "(the scaffold keeps its action digests current).")

    for p in problems:
        print(f"check-renovate-config: {p}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
