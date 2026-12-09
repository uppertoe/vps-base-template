#!/usr/bin/env python3
"""Refuse a design doc whose front matter is not valid YAML.

    check-design-docs.py [ROOT]

Reads every design-docs/**/*.md under ROOT (the repository root by default).
A page that opens with a "---" line has YAML front matter up to the next
"---" line, and it must parse as a mapping. An unquoted colon in a title,
such as "title: Keeping Caddy: nginx declined", is the usual fault: the docs
site cannot build the page, and its build then fails for the whole site.

Exits 1 and prints "file:line: reason" for each page at fault.
"""

from __future__ import annotations

import os
import sys

import yaml


def front_matter(text: str) -> tuple[str, int] | None:
    """The YAML between the opening and closing --- lines, and the line number
    (1-based) at which it starts; None when the page has no front matter."""
    lines = text.splitlines()
    if not lines or lines[0].rstrip() != "---":
        return None
    for i in range(1, len(lines)):
        if lines[i].rstrip() == "---":
            return "\n".join(lines[1:i]) + "\n", 2
    return "\n".join(lines[1:]) + "\n", 2


def problems(path: str, shown: str) -> list[str]:
    with open(path, encoding="utf-8") as f:
        found = front_matter(f.read())
    if found is None:
        return []
    block, first = found
    try:
        data = yaml.safe_load(block)
    except yaml.YAMLError as err:
        mark = getattr(err, "problem_mark", None)
        line = first + mark.line if mark else first
        reason = getattr(err, "problem", None) or str(err)
        context = getattr(err, "context", None)
        if context:
            reason = f"{context}: {reason}"
        return [f"{shown}:{line}: front matter is not valid YAML ({reason}); quote any value that contains a colon"]
    if data is not None and not isinstance(data, dict):
        return [f"{shown}:{first}: front matter must be a mapping of names to values"]
    return []


def check(root: str) -> list[str]:
    found: list[str] = []
    base = os.path.join(root, "design-docs")
    for dirpath, dirs, files in os.walk(base):
        dirs.sort()
        for name in sorted(files):
            if name.endswith(".md"):
                full = os.path.join(dirpath, name)
                found += problems(full, os.path.relpath(full, root).replace(os.sep, "/"))
    return found


def main(argv: list[str]) -> int:
    root = argv[1] if len(argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
    bad = check(root)
    for line in bad:
        print(line, file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
