#!/usr/bin/env python3
"""register-app.py -- add an app to this server repo from its author's handover.

An app made from vps-app-template writes its handover with `make handover`:
one JSON file holding the published image pinned by digest, the app's
declaration (the same object its image carries in the label
org.vps-app-kit.declaration), its server bundle (deploy/apps/<name>/)
unchanged, the setting names from the bundle's .env.example files, its
address, and the author's answers: who should hold each role, and the outside
accounts the app uses.

This script checks the handover and writes apps/<name>/ for a person to
review and commit:

  docker-compose.yml   the bundle's, with the image pinned by digest
  <name>.caddy         the bundle's, unchanged (it is generated in the app)
  .env.example         the bundle's, unchanged
  backup.env.example   the bundle's, when it has one
  accounts.yaml        the declared accounts (docs/25-handover.md), with the
                       owner, payer and vault item left for the organisation

It never commits, never writes outside apps/<name>/, never sets a secret, and
refuses to write over an existing apps/<name>/ unless --force is given. It
then lists the steps that remain for a person.

    python3 scaffold/scripts/server/register-app.py handover.json
    python3 scaffold/scripts/server/register-app.py --check handover.json   check only
    python3 scaffold/scripts/server/register-app.py --force handover.json   replace the files it writes

Exit status: 0 when the app was written (or, with --check, the handover is
sound), 1 when the handover is refused, 2 when a file cannot be read.
Standard library only.
"""
import argparse
import json
import re
import sys
from pathlib import Path

VERSION = 1
MAX_FILE = 4 << 20
MAX_TEXT = 256 << 10
MAX_ITEMS = 256

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
APP_RE = re.compile(r"^[a-z][a-z0-9-]{0,62}$")
SETTING_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,127}$")
IMAGE_RE = re.compile(r"^(ghcr\.io/[a-z0-9._-]+/[a-z0-9._-]+):main@sha256:[0-9a-f]{64}$")
HOST_RE = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?\.\{\$DOMAIN\}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
LINE_RE = re.compile(r"^[^\x00-\x1f\x7f]{1,512}$")
TEXT_RE = re.compile(r"^[^\x00-\x08\x0b-\x1f\x7f]*$")
# Setting names that hold a credential, as check-ownership.py reads them.
SECRET_NAME = re.compile(r"(TOKEN|SECRET|PASSWORD|PASSWD|_PASS$|_KEY$|_KEY_B64$|ACCESS_KEY_ID|API_KEY)")
# A value in .env.example that may be a real credential rather than a
# placeholder.
LONG_RUN = re.compile(r"[A-Za-z0-9+/=_-]{32,}")

TOP = {"handover", "app", "repository", "commit", "image", "host", "declaration", "settings",
       "roles", "accounts", "bundle", "notes"}
TOP_REQUIRED = TOP - {"repository", "commit"}


class Refused(Exception):
    """The handover is not one this script will write from."""


def clean(text):
    return re.sub(r"[^\x20-\x7e]", "?", str(text))


def unique_object(pairs):
    seen = {}
    for k, v in pairs:
        if k in seen:
            raise Refused(f"the key {clean(k)!r} appears twice")
        seen[k] = v
    return seen


def refuse_constant(name):
    raise Refused(f"the JSON holds {name}")


def str_list(value, rx, what):
    if not (isinstance(value, list) and len(value) <= MAX_ITEMS
            and all(isinstance(x, str) and rx.match(x) for x in value)):
        raise Refused(f"{what} is not a list of well-formed names")
    return value


def env_names(text):
    """{name: (value, commented)} for each NAME=value line of an .env.example."""
    out = {}
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        m = re.match(r"^(#\s*)?([A-Z][A-Z0-9_]*)=(.*)$", line)
        if m:
            out.setdefault(m.group(2), (m.group(3), bool(m.group(1))))
        elif not line.startswith("#"):
            raise Refused(f"line {n} of .env.example is neither a comment nor NAME=value")
    return out


def check(h):
    """Check the handover; return the files to write and what the person must do."""
    if not isinstance(h, dict):
        raise Refused("it is not a JSON object")
    if set(h) - TOP or TOP_REQUIRED - set(h):
        raise Refused("its fields are not a version 1 handover's"
                      + (f"; unknown {', '.join(clean(k) for k in sorted(set(h) - TOP))}" if set(h) - TOP else "")
                      + (f"; missing {', '.join(sorted(TOP_REQUIRED - set(h)))}" if TOP_REQUIRED - set(h) else ""))
    if h["handover"] != VERSION or type(h["handover"]) is not int:
        raise Refused(f"it is handover version {clean(h['handover'])}, and this script reads version {VERSION}")
    app = h["app"]
    if not (isinstance(app, str) and APP_RE.match(app)):
        raise Refused("app is not an app name")
    if "commit" in h and not (isinstance(h["commit"], str) and COMMIT_RE.match(h["commit"])):
        raise Refused("commit is not a full commit id")
    if "repository" in h and not (isinstance(h["repository"], str) and LINE_RE.match(h["repository"])):
        raise Refused("repository is not one line of text")
    image = h["image"]
    im = IMAGE_RE.match(image) if isinstance(image, str) else None
    if not im:
        raise Refused("image is not ghcr.io/<owner>/<repo>:main@sha256:<digest>")
    host = h["host"]
    if not (isinstance(host, str) and HOST_RE.match(host)):
        raise Refused("host is not <subdomain>.{$DOMAIN}")

    d = h["declaration"]
    if not (isinstance(d, dict) and d.get("schema") == 1 and type(d.get("schema")) is int):
        raise Refused("the declaration is not a schema 1 declaration")
    if d.get("name") != app:
        raise Refused(f"the declaration names {clean(d.get('name'))}, and the handover {app}")
    hard = d.get("hard_unconfirmed") or []
    if hard:
        raise Refused("the declaration lists hard-to-undo decisions that nobody has confirmed: "
                      + "; ".join(clean(x)[:200] for x in hard[:10] if isinstance(x, str))
                      + ". The app may not be added to a server until a person has confirmed them")
    roles = ["user"] + str_list(d.get("roles", []), NAME_RE, "the declaration's roles") \
        + str_list(d.get("card_roles", []), NAME_RE, "the declaration's card roles")
    members = str_list(d.get("members", []), NAME_RE, "the declaration's members")
    if d.get("data_class") not in ("none", "personal", "health"):
        raise Refused("the declaration's data_class is not none, personal or health")

    s = h["settings"]
    if not (isinstance(s, dict) and set(s) == {"required", "optional", "backup"}):
        raise Refused("settings must hold required, optional and backup")
    required = str_list(s["required"], SETTING_RE, "settings.required")
    optional = str_list(s["optional"], SETTING_RE, "settings.optional")
    backup = str_list(s["backup"], SETTING_RE, "settings.backup")

    hr = h["roles"]
    if not (isinstance(hr, dict) and all(isinstance(k, str) and isinstance(v, str) and LINE_RE.match(v)
                                         for k, v in hr.items())):
        raise Refused("roles must map each role to one line saying who should hold it")
    if set(hr) != set(roles):
        extra, missing = sorted(set(hr) - set(roles)), sorted(set(roles) - set(hr))
        raise Refused("roles must name exactly the app's declared roles"
                      + (f"; not declared: {', '.join(clean(x) for x in extra)}" if extra else "")
                      + (f"; no answer for: {', '.join(missing)}" if missing else ""))

    accounts = h["accounts"]
    if not (isinstance(accounts, list) and len(accounts) <= MAX_ITEMS):
        raise Refused("accounts is not a list")
    for i, a in enumerate(accounts):
        if not (isinstance(a, dict) and set(a) == {"provider", "purpose", "settings"}
                and isinstance(a["provider"], str) and LINE_RE.match(a["provider"])
                and isinstance(a["purpose"], str) and LINE_RE.match(a["purpose"])):
            raise Refused(f"account {i + 1} needs a provider, a purpose and its settings, each on one line")
        for name in str_list(a["settings"], SETTING_RE, f"account {i + 1}'s settings"):
            if name not in required and name not in optional:
                raise Refused(f"account {i + 1} names the setting {name}, which the app's .env.example does not list")

    notes = h["notes"]
    if not (isinstance(notes, list) and all(isinstance(n, str) and LINE_RE.match(n) for n in notes)):
        raise Refused("notes is not a list of lines")

    b = h["bundle"]
    allowed = {"docker-compose.yml", f"{app}.caddy", ".env.example", "backup.env.example"}
    if not (isinstance(b, dict) and set(b) <= allowed and set(b) >= allowed - {"backup.env.example"}):
        raise Refused(f"bundle must hold docker-compose.yml, {app}.caddy and .env.example, "
                      "and may hold backup.env.example, and nothing else")
    for name, text in b.items():
        if not (isinstance(text, str) and len(text.encode()) <= MAX_TEXT and TEXT_RE.match(text)):
            raise Refused(f"the bundle's {name} is not plain text of at most 256 KiB")

    compose = pin_compose(b["docker-compose.yml"], app, im.group(1), image)
    check_caddy(b[f"{app}.caddy"], app, host)
    env = env_names(b[".env.example"])
    if sorted(k for k, (_, c) in env.items() if not c) != sorted(required) \
            or sorted(k for k, (_, c) in env.items() if c) != sorted(optional):
        raise Refused("settings.required and settings.optional differ from the names in the bundle's .env.example")
    for name, (value, _) in env.items():
        if SECRET_NAME.search(name) and value and "CHANGE_ME" not in value:
            raise Refused(f".env.example gives {name} a value; a credential's value never goes in the handover")
        if LONG_RUN.search(value) and "CHANGE_ME" not in value and not value.startswith("/"):
            raise Refused(f".env.example gives {name} a value that looks like a credential")
    if "backup.env.example" in b:
        benv = env_names(b["backup.env.example"])
        if sorted(k for k, (_, c) in benv.items() if not c) != sorted(backup):
            raise Refused("settings.backup differs from the names in the bundle's backup.env.example")

    files = {"docker-compose.yml": compose, f"{app}.caddy": b[f"{app}.caddy"], ".env.example": b[".env.example"],
             "accounts.yaml": accounts_yaml(app, accounts, required + optional)}
    if "backup.env.example" in b:
        files["backup.env.example"] = b["backup.env.example"]
    return files, {"app": app, "image": image, "host": host, "required": required, "backup": backup,
                   "roles": hr, "accounts": accounts, "members": members, "data_class": d["data_class"],
                   "notes": notes, "repository": h.get("repository", ""), "commit": h.get("commit", ""),
                   "examples": {k: v for k, (v, c) in env.items() if not c}}


def pin_compose(text, app, repo, image):
    """The bundle's compose file with the app's image pinned by digest, and a
    header saying where it came from in place of the bundle's own."""
    lines = text.splitlines()
    services = [i for i, l in enumerate(lines) if l.rstrip() == "services:"]
    if len(services) != 1:
        raise Refused("the bundle's docker-compose.yml has no single services: section")
    if not any(re.fullmatch(rf"  {re.escape(app)}:\s*", l) for l in lines):
        raise Refused(f"the bundle's docker-compose.yml has no service named {app}, as the folder must be")
    if any(re.match(r"^\s+ports:", l) for l in lines):
        raise Refused("the bundle's docker-compose.yml publishes ports; only Caddy publishes ports")
    hits = [i for i, l in enumerate(lines) if re.match(r"^\s+image:\s", l)]
    ours = [i for i in hits if re.fullmatch(rf"\s+image:\s*{re.escape(repo)}:main\s*", lines[i])]
    if len(ours) != 1:
        raise Refused(f"the bundle's docker-compose.yml must name {repo}:main on exactly one image line")
    i = ours[0]
    lines[i] = lines[i][:lines[i].index("image:")] + "image: " + image
    # The bundle's own header tells the platform owner to pin the image; it
    # is replaced by one saying where the file came from.
    start = 0
    while start < len(lines) and (lines[start].startswith("#") or not lines[start].strip()):
        start += 1
    head = [
        f"# Added by register-app from the handover of {app}. The image is pinned by",
        "# digest, and Renovate proposes each new digest of the main tag.",
    ]
    return "\n".join(head + lines[start:]) + "\n"


def check_caddy(text, app, host):
    """The route renderer counts braces, so a brace in a comment corrupts
    the bundle; the site must be the handover's host and reach the app."""
    depth = 0
    for n, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if stripped.startswith("#"):
            if "{" in stripped or "}" in stripped:
                raise Refused(f"line {n} of the bundle's .caddy has a brace in a comment, which the route renderer cannot read")
            continue
        depth += line.count("{") - line.count("}")
        if depth < 0:
            raise Refused("the bundle's .caddy closes a brace it never opened")
    if depth != 0:
        raise Refused("the bundle's .caddy leaves a brace open")
    if not re.search(rf"(?m)^{re.escape(host)}\s*\{{\s*$", text):
        raise Refused(f"the bundle's .caddy does not serve {host}")
    if not re.search(rf"\b{re.escape(app)}:\d+\b", text):
        raise Refused(f"the bundle's .caddy never reaches the service {app}")


def q(text):
    """A YAML double-quoted scalar; JSON's string form is one."""
    return json.dumps(text, ensure_ascii=False)


def accounts_yaml(app, accounts, settings):
    out = [
        f"# apps/{app}/accounts.yaml (docs/25-handover.md): the outside accounts this",
        "# app uses, and the secrets the server makes for it. register-app wrote the",
        "# provider, purpose and settings from the author's handover. Record who owns",
        "# and pays for each account, and the title of its vault item.",
        "",
    ]
    if accounts:
        out.append("accounts:")
        for a in accounts:
            out += [f"  - provider: {q(a['provider'])}",
                    f"    purpose: {q(a['purpose'])}",
                    f"    settings: [{', '.join(a['settings'])}]",
                    "    owner: unknown        # organisation, person or unknown",
                    "    paid_by: unknown      # organisation, person, free or unknown",
                    "    # vault: <the title of the account's vault item>"]
    else:
        out.append("accounts: []")
    covered = {s for a in accounts for s in a["settings"]}
    loose = sorted({s for s in settings if SECRET_NAME.search(s) and s not in covered})
    out += ["",
            "# Secrets the server makes for the app, which no outside account backs."]
    if loose:
        out += ["# These settings look like credentials and belong to no account above. List",
                "# each one the server makes here, and give each other one an account:",
                f"# {', '.join(loose)}."]
    out.append("generated: []")
    return "\n".join(out) + "\n"


def server_class(root):
    path = root / "ansible" / "inventory.yml"
    if not path.is_file():
        return None
    found = set(re.findall(r"(?m)^\s*provision_data_class:\s*[\"']?(public|personal|health)[\"']?\s*(?:#.*)?$",
                           path.read_text(errors="replace")))
    return found.pop() if len(found) == 1 else None


def next_steps(root, info):
    app, steps = info["app"], []
    sub = info["host"].split(".", 1)[0]
    compose = root / "docker-compose.yml"
    included = compose.is_file() and re.search(rf"(?m)^\s*-\s*apps/{re.escape(app)}/docker-compose\.yml\s*$",
                                               compose.read_text(errors="replace"))
    steps.append(f"Review apps/{app}/ with git status and git diff.")
    if not included:
        steps.append(f"Add \"  - apps/{app}/docker-compose.yml\" to the include: list in docker-compose.yml.")
    steps.append("Render the routes: bash scaffold/docker/render-caddy-routes.sh && git add .generated")
    for name in info["required"]:
        value = info["examples"].get(name, "")
        hint = ""
        if name == "PUBLIC_URL":
            hint = f" (https://{sub}.<the server's domain>)"
        elif value and "CHANGE_ME" not in value and not SECRET_NAME.search(name):
            hint = f" (the app's example is {clean(value)[:80]})"
        steps.append(f"Set {name}{hint}: bash scripts/set-app-secret.sh {app} {name} --prompt")
    if info["backup"]:
        steps.append(f"If the app holds anything worth keeping, set the backup settings with "
                     f"bash scripts/set-app-secret.sh --backup {app} <NAME>: {', '.join(info['backup'])}.")
    if info["accounts"]:
        steps.append(f"Record who owns and pays for each account in apps/{app}/accounts.yaml, and its vault item, "
                     "then set its settings as above.")
    if info["members"]:
        steps.append(f"The app reads the members of {', '.join(info['members'])}: set the shared token as "
                     "\"Group members\" in the app template's docs/DEPLOYING.md describes.")
    cls = server_class(root)
    rank = {"none": 0, "public": 0, "personal": 1, "health": 2}
    if cls is not None and rank[info["data_class"]] > rank[cls]:
        steps.append(f"The app declares {info['data_class']} information, and this server is set up for {cls} at most "
                     "(provision_data_class in ansible/inventory.yml). The deploy's declaration check refuses it "
                     "until the server's class is raised.")
    steps.append(f"Point {sub}.<the server's domain> at the server, then commit signed and push.")
    steps.append("Once the app is deployed, give its roles on the sign-in service's admin pages, as the author asked:")
    steps += [f"    {r}: {clean(who)}" for r, who in sorted(info["roles"].items())]
    steps.append("If the image is private, the server must be signed in to GHCR before the first deploy "
                 "(the app template's docs/DEPLOYING.md, \"A private image\").")
    return steps


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("handover", help="the handover file that make handover wrote")
    ap.add_argument("--root", default=".", help="the server repo (default: the current directory)")
    ap.add_argument("--check", action="store_true", help="check the handover and write nothing")
    ap.add_argument("--force", action="store_true", help="replace the files it writes in an existing apps/<name>/")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    try:
        raw = Path(args.handover).read_bytes()
    except OSError as e:
        print(f"register-app: cannot read {args.handover}: {e.strerror}", file=sys.stderr)
        return 2
    if not (root / "apps").is_dir() and not args.check:
        print(f"register-app: {root} has no apps/ folder; run it from the server repo, or give --root", file=sys.stderr)
        return 2
    try:
        if len(raw) > MAX_FILE:
            raise Refused("it is larger than 4 MiB")
        try:
            h = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object, parse_constant=refuse_constant)
        except (ValueError, RecursionError) as e:
            raise Refused(f"it is not valid JSON ({clean(e)[:80]})")
        files, info = check(h)
    except Refused as e:
        print(f"register-app: refused: {clean(e)}.", file=sys.stderr)
        return 1
    for n in info["notes"]:
        print(f"register-app: note from the author's handover: {clean(n)}")
    if args.check:
        print(f"register-app: the handover of {info['app']} is sound.")
        return 0
    target = root / "apps" / info["app"]
    if target.exists() and not args.force:
        print(f"register-app: refused: apps/{info['app']} already exists. Give --force to replace the files "
              "register-app writes, and check git diff before committing.", file=sys.stderr)
        return 1
    target.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (target / name).write_text(text)
    source = info["repository"] + (f" at {info['commit'][:12]}" if info["commit"] else "")
    print(f"register-app: wrote apps/{info['app']}/ ({', '.join(sorted(files))})"
          + (f" from {clean(source)}" if source else "") + ". Nothing has been committed.")
    print("\nWhat remains:")
    n = 0
    for step in next_steps(root, info):
        if step.startswith("    "):
            print(step)
        else:
            n += 1
            print(f"{n}. {step}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
