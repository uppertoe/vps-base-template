#!/usr/bin/env python3
"""restic-versions.py -- rebuild a restic repository from S3 object versions.

The backup bucket is versioned: when the box's key deletes or overwrites an
object, S3 keeps the old version as a noncurrent version for 90 days (the
bucket's lifecycle rule), and with Object Lock nobody can remove it sooner
without a governance bypass. This script turns those versions back into a
usable repository, for the case where the repository's current objects have
been deleted or overwritten: a `restic forget --prune` run by an intruder, a
drill box pruning production by mistake, or garbage written over the packs.

It never writes to the source prefix. Three commands:

  timeline      Lists, hour by hour, how many objects were written, replaced
                and deleted under the repository's prefix, so the operator
                can choose a time just before the damage.
  materialise   Rebuilds the repository as it stood at --at, either into a
                local directory (--to-dir, a restic "local" repository) or
                by server-side copy into another bucket or prefix
                (--to-repo, a restic "s3" repository). Each content-addressed
                file (data, index, snapshots, keys) is checked against its
                name, which is its SHA-256, on the way.
  check-only    Lists what materialise would take, and stops.

The repository is named the way restic names it, so RESTIC_REPOSITORY from a
service's settings can be passed as is:

  restic-versions.py timeline --repo s3:s3.amazonaws.com/BUCKET/backups/SVC
  restic-versions.py materialise --repo "$RESTIC_REPOSITORY" \\
      --at 2026-12-01T03:00:00Z --to-dir /var/lib/backup-drill/scratch/repo
  restic-versions.py materialise --repo "$RESTIC_REPOSITORY" \\
      --at 2026-12-01T03:00:00Z \\
      --to-repo s3:s3.amazonaws.com/RECOVERY-BUCKET/recovered/SVC

The box's own key may list versions and read them (s3:ListBucketVersions,
s3:GetObjectVersion) but may not delete them, so the quarterly drill runs
there with --to-dir. A real recovery after a compromise runs from the
owner's laptop with an administrator profile (--profile), usually with
--to-repo into a fresh bucket (docs/09, "Recovering from object versions").

Lock files (locks/) are never copied: a lock from the damaged repository
would only block restic in the rebuilt one.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

# restic names these files by the SHA-256 of their content.
CONTENT_ADDRESSED = ("data/", "index/", "snapshots/", "keys/")
# The only names a restic repository holds. Anything else under the prefix
# (a key with "..", a stray file) is never copied: the box's own key can write
# any key under backups/, and --to-dir must not write outside its directory.
RESTIC_NAME = re.compile(r"^(config|(keys|index|snapshots|locks)/[0-9a-f]{64}|data/[0-9a-f]{2}/[0-9a-f]{64})$")
SKIPPED = ("locks/",)
REPO_DIRS = ("data", "index", "keys", "locks", "snapshots")


def aws_host(host: str) -> bool:
    """s3.amazonaws.com, or a regional form such as s3.ap-southeast-2.amazonaws.com."""
    return (host.startswith(("s3.", "s3-")) and host.endswith(".amazonaws.com")
            and all(c.isalnum() or c in ".-" for c in host))


class Refused(Exception):
    """A request this script will not carry out; the message says why."""


@dataclass(frozen=True)
class Repo:
    endpoint: str | None  # None: AWS's own endpoint
    bucket: str
    prefix: str  # no leading or trailing slash; may be empty

    def key(self, rel: str) -> str:
        return f"{self.prefix}/{rel}" if self.prefix else rel

    def rel(self, key: str) -> str:
        return key[len(self.prefix) + 1:] if self.prefix else key

    def overlaps(self, other: "Repo") -> bool:
        if self.bucket != other.bucket or self.endpoint != other.endpoint:
            return False
        a, b = self.prefix + "/", other.prefix + "/"
        return a.startswith(b) or b.startswith(a)


def parse_repo(spec: str) -> Repo:
    """Read a restic s3 repository string: s3:[scheme://]host/bucket[/prefix]."""
    if not spec.startswith("s3:"):
        raise Refused(f"{spec!r} is not an S3 repository (it should start with s3:)")
    rest = spec[3:]
    scheme = "https"
    m = re.match(r"^(https?)://(.*)$", rest)
    if m:
        scheme, rest = m.group(1), m.group(2)
    parts = rest.strip("/").split("/", 2)
    if len(parts) < 2 or not parts[0] or not parts[1]:
        raise Refused(f"{spec!r} does not name a host and a bucket")
    host, bucket = parts[0], parts[1]
    prefix = parts[2].strip("/") if len(parts) == 3 else ""
    endpoint = None if aws_host(host) and scheme == "https" else f"{scheme}://{host}"
    return Repo(endpoint, bucket, prefix)


def parse_time(text: str) -> datetime:
    """An ISO 8601 time; a time without a zone is taken as UTC."""
    try:
        t = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise Refused(f"--at {text!r} is not an ISO 8601 time, such as 2026-12-01T03:00:00Z") from exc
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


@dataclass
class Pick:
    rel: str
    version_id: str
    size: int
    current: bool
    modified: datetime


def list_events(s3, repo: Repo):
    """Every version and delete marker under the repository, by key.

    Each key's events are newest first. S3 lists them newest first within
    each of its two lists; where a version and a marker share a second, the
    one S3 marks as latest is treated as the newer.
    """
    events = defaultdict(list)
    prefix = repo.key("")
    paginator = s3.get_paginator("list_object_versions")
    for page in paginator.paginate(Bucket=repo.bucket, Prefix=prefix):
        for v in page.get("Versions", []):
            events[v["Key"]].append(("put", v["LastModified"], v.get("IsLatest", False),
                                     v["VersionId"], v.get("Size", 0)))
        for d in page.get("DeleteMarkers", []):
            events[d["Key"]].append(("delete", d["LastModified"], d.get("IsLatest", False),
                                     d["VersionId"], 0))
    for key in events:
        events[key].sort(key=lambda e: (e[1], e[2]), reverse=True)
    return events


def choose(events, repo: Repo, at: datetime) -> list[Pick]:
    """The version of each key that was current at `at`, without lock files."""
    picks = []
    for key, evs in events.items():
        rel = repo.rel(key)
        if not RESTIC_NAME.match(rel):
            if rel and not rel.endswith("/"):
                print(f"restic-versions: ignored {key!r}, which is not a restic repository file",
                      file=sys.stderr)
            continue
        if rel.startswith(SKIPPED):
            continue
        for kind, when, latest, version_id, size in evs:
            if when <= at:
                if kind == "put":
                    picks.append(Pick(rel, version_id, size, latest, when))
                break
    picks.sort(key=lambda p: p.rel)
    return picks


def summary(picks: list[Pick]) -> str:
    noncurrent = sum(1 for p in picks if not p.current)
    total = sum(p.size for p in picks)
    snaps = sum(1 for p in picks if p.rel.startswith("snapshots/"))
    return (f"objects={len(picks)} noncurrent={noncurrent} snapshots={snaps} "
            f"bytes={total}")


def sane(picks: list[Pick], at: datetime) -> None:
    rels = {p.rel for p in picks}
    if "config" not in rels:
        raise Refused(f"no repository config existed at {at.isoformat()}; choose a later --at, "
                      "or check that the repository and the bucket are right")
    if not any(r.startswith("keys/") for r in rels):
        raise Refused(f"no repository key existed at {at.isoformat()}")


def verify_name(rel: str, digest: str) -> None:
    if rel.startswith(CONTENT_ADDRESSED) and os.path.basename(rel) != digest:
        raise Refused(f"{rel}: the content's SHA-256 is {digest}, not its name; "
                      "this version was written by something other than restic")


def to_dir(s3, repo: Repo, picks: list[Pick], dest: Path, min_free_mb: int) -> None:
    if dest.exists() and any(dest.iterdir()):
        raise Refused(f"{dest} is not empty; give a new or empty directory")
    dest.mkdir(parents=True, exist_ok=True)
    os.chmod(dest, 0o700)
    need = sum(p.size for p in picks)
    free = shutil.disk_usage(dest).free
    if need + min_free_mb * 1048576 > free:
        raise Refused(f"the repository needs {need // 1048576 + 1} MB and {free // 1048576} MB is free, "
                      f"keeping {min_free_mb} MB spare")
    for d in REPO_DIRS:
        (dest / d).mkdir(exist_ok=True)
    root = dest.resolve()
    for p in picks:
        target = dest / p.rel
        if not RESTIC_NAME.match(p.rel) or not target.resolve().is_relative_to(root):
            raise Refused(f"{p.rel!r} would land outside {dest}")
        target.parent.mkdir(parents=True, exist_ok=True)
        body = s3.get_object(Bucket=repo.bucket, Key=repo.key(p.rel), VersionId=p.version_id)["Body"]
        h = hashlib.sha256()
        with open(target, "wb") as f:
            for chunk in iter(lambda: body.read(1 << 20), b""):
                h.update(chunk)
                f.write(chunk)
        verify_name(p.rel, h.hexdigest())


def to_repo(s3, src: Repo, picks: list[Pick], dst: Repo, dst_s3) -> None:
    if src.overlaps(dst):
        raise Refused("the destination overlaps the source repository; give a different bucket or prefix")
    existing = dst_s3.list_objects_v2(Bucket=dst.bucket, Prefix=dst.key(""), MaxKeys=1)
    if existing.get("KeyCount", 0):
        raise Refused(f"s3://{dst.bucket}/{dst.key('')} already holds objects; give an empty prefix")
    for p in picks:
        dst_s3.copy({"Bucket": src.bucket, "Key": src.key(p.rel), "VersionId": p.version_id},
                    dst.bucket, dst.key(p.rel), SourceClient=s3)
    # Check the copies against their names, as to_dir does.
    for p in picks:
        if not p.rel.startswith(CONTENT_ADDRESSED):
            continue
        body = dst_s3.get_object(Bucket=dst.bucket, Key=dst.key(p.rel))["Body"]
        h = hashlib.sha256()
        for chunk in iter(lambda: body.read(1 << 20), b""):
            h.update(chunk)
        verify_name(p.rel, h.hexdigest())


def timeline(events, repo: Repo, out=sys.stdout) -> None:
    by_hour = defaultdict(Counter)
    for key, evs in events.items():
        rel = repo.rel(key)
        if rel.startswith(SKIPPED):
            continue
        ordered = sorted(evs, key=lambda e: (e[1], e[2]))
        seen = False
        for kind, when, _latest, _vid, _size in ordered:
            hour = when.astimezone(timezone.utc).strftime("%Y-%m-%d %H:00Z")
            if kind == "delete":
                by_hour[hour]["deleted"] += 1
                seen = False
            else:
                by_hour[hour]["replaced" if seen else "written"] += 1
                seen = True
    current = sum(1 for k, evs in events.items()
                  if not repo.rel(k).startswith(SKIPPED)
                  and any(e[2] and e[0] == "put" for e in evs))
    print(f"Repository s3://{repo.bucket}/{repo.key('')}  current objects: {current}", file=out)
    print(f"{'hour (UTC)':<18} {'written':>8} {'replaced':>9} {'deleted':>8}", file=out)
    for hour in sorted(by_hour):
        c = by_hour[hour]
        flag = "  <- replaced objects" if c["replaced"] else ""
        print(f"{hour:<18} {c['written']:>8} {c['replaced']:>9} {c['deleted']:>8}{flag}", file=out)


def client(repo: Repo, profile: str | None, region: str | None):
    import boto3
    from botocore.config import Config
    session = boto3.Session(profile_name=profile, region_name=region)
    return session.client("s3", endpoint_url=repo.endpoint,
                          config=Config(retries={"max_attempts": 5, "mode": "standard"},
                                        s3={"addressing_style": "path"} if repo.endpoint else {}))


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Rebuild a restic repository from S3 object versions.")
    sub = p.add_subparsers(dest="command", required=True)
    for name in ("timeline", "materialise", "check-only"):
        s = sub.add_parser(name)
        s.add_argument("--repo", required=True, help="the restic repository, s3:HOST/BUCKET/PREFIX")
        s.add_argument("--profile", default=None, help="AWS profile (default: the environment's credentials)")
        s.add_argument("--region", default=None, help="AWS region")
        if name != "timeline":
            g = s.add_mutually_exclusive_group(required=True)
            g.add_argument("--at", help="rebuild the repository as it stood at this UTC time")
            g.add_argument("--days-ago", type=float, help="the same, as a number of days before now")
        if name == "materialise":
            g = s.add_mutually_exclusive_group(required=True)
            g.add_argument("--to-dir", type=Path, help="an empty local directory for a restic local repository")
            g.add_argument("--to-repo", help="an empty S3 prefix, s3:HOST/BUCKET/PREFIX, for server-side copies")
            s.add_argument("--min-free-mb", type=int, default=1024,
                           help="with --to-dir, refuse unless this much disk stays free (default 1024)")
    return p.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    try:
        repo = parse_repo(args.repo)
        s3 = client(repo, args.profile, args.region)
        events = list_events(s3, repo)
        if not events:
            raise Refused(f"no objects or versions under s3://{repo.bucket}/{repo.key('')}")
        if args.command == "timeline":
            timeline(events, repo)
            return 0
        at = (parse_time(args.at) if args.at
              else datetime.now(timezone.utc) - timedelta(days=args.days_ago))
        picks = choose(events, repo, at)
        sane(picks, at)
        print(f"at={at.strftime('%Y-%m-%dT%H:%M:%SZ')} {summary(picks)}")
        if args.command == "check-only":
            return 0
        if args.to_dir:
            to_dir(s3, repo, picks, args.to_dir, args.min_free_mb)
            print(f"Rebuilt the repository in {args.to_dir}")
        else:
            dst = parse_repo(args.to_repo)
            to_repo(s3, repo, picks, dst, client(dst, args.profile, args.region))
            print(f"Rebuilt the repository at s3://{dst.bucket}/{dst.key('')}")
        return 0
    except Refused as exc:
        print(f"restic-versions: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
