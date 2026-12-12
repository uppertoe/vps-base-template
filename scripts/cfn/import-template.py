#!/usr/bin/env python3
"""Write the template for a CloudFormation resource import, as JSON.

    import-template.py TEMPLATE.yaml RESOURCES.json > import.json

An IMPORT change set may contain only the resources being imported, so this
keeps the resources that RESOURCES.json names (the same file passed to
--resources-to-import) and drops every other resource and the Outputs. The
dropped resources, such as the TLS-only bucket policy, and the outputs are
added by the ordinary update that follows the import (docs/external-services.md, "Adopting the
existing buckets and users").

It refuses a resource list that names a resource the template does not hold,
gives the wrong type, or names a resource without DeletionPolicy, and a kept
resource that refers to a dropped one. Reads files only; no network.
"""
from __future__ import annotations

import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cfn_yaml  # noqa: E402


def refs(value) -> set[str]:
    """Names a value refers to through Ref, Fn::GetAtt or Fn::Sub."""
    found: set[str] = set()
    if isinstance(value, dict):
        for key, inner in value.items():
            if key == "Ref" and isinstance(inner, str):
                found.add(inner)
            elif key == "Fn::GetAtt":
                found.add(inner[0] if isinstance(inner, list) else inner.split(".")[0])
            elif key == "Fn::Sub":
                text = inner[0] if isinstance(inner, list) else inner
                found.update(m.split(".")[0] for m in re.findall(r"\$\{([^}!]+)\}", text))
                if isinstance(inner, list):
                    found |= refs(inner[1])
            else:
                found |= refs(inner)
    elif isinstance(value, list):
        for inner in value:
            found |= refs(inner)
    return found


def build(template: dict, wanted: list[dict]) -> dict:
    resources = template["Resources"]
    keep: dict = {}
    for entry in wanted:
        logical = entry["LogicalResourceId"]
        if logical not in resources:
            raise SystemExit(f"{logical} is not a resource in the template")
        if resources[logical]["Type"] != entry["ResourceType"]:
            raise SystemExit(f"{logical} is a {resources[logical]['Type']}, not a {entry['ResourceType']}")
        if "DeletionPolicy" not in resources[logical]:
            raise SystemExit(f"{logical} has no DeletionPolicy; CloudFormation will not import it")
        keep[logical] = resources[logical]
    dropped = set(resources) - set(keep)
    for logical, body in keep.items():
        bad = refs(body) & dropped
        if bad:
            raise SystemExit(f"{logical} refers to {', '.join(sorted(bad))}, which is not being imported; "
                             "import it as well")
    out = {k: v for k, v in template.items() if k not in ("Resources", "Outputs")}
    out["Resources"] = keep
    return out


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    template = cfn_yaml.load(argv[1])
    with open(argv[2], encoding="utf-8") as handle:
        wanted = json.load(handle)
    json.dump(build(template, wanted), sys.stdout, indent=2)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
