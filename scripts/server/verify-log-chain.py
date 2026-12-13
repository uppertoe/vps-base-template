#!/usr/bin/env python3
"""verify-log-chain.py -- check a server's exported logs in S3, from your laptop.

Each hour the log-export role uploads an archive of the box's new logs to the
Object-Locked log bucket and appends a line to hash-chain.log:

    <stamp> <archive name> <archive SHA-256> <link SHA-256>

where each link is the SHA-256 of "<previous link> <archive SHA-256>", and the
first link starts from GENESIS. The chain file is uploaded again after every
run, and the bucket keeps every earlier version under the lock.

The chain is only worth something if someone checks it away from the box.
This script does, with an administrator profile (the box's own key can only
write). It reports:

  1. whether every link in the current chain file follows from the one before;
  2. whether every archive the chain names is in the bucket, and every archive
     in the bucket is named in the chain;
  3. whether the archives uploaded in the last --days days (35 by default; --all
     for every one) still hash to what the chain recorded;
  4. whether earlier versions of the chain file (the oldest, the one from
     --days ago, and a sample stepping back 1, 2, 4, 8 … uploads from the
     newest; --every-version for all) are each the start of the current one,
     so nobody has rewritten the history and uploaded the result.

    python3 scaffold/scripts/server/verify-log-chain.py --profile <admin-profile> \\
        --s3-uri s3://<log-bucket>/logs/<server> --host <hostname -s>

The S3 URI is the server's log_export_s3_uri. Exit 0 when everything checks,
1 when something does not, 2 when the script could not run. Archives that the
bucket's lifecycle has expired, archives from before a chain restarted (a
rebuilt box starts a new chain) and the newest archives not yet uploaded are
reported as notes, not failures.
"""
from __future__ import annotations

import argparse
import hashlib
import re
import sys
from datetime import datetime, timedelta, timezone

LINE = re.compile(r"^(\d{8}T\d{6}Z) (logs-\S+\.tar\.zst) ([0-9a-f]{64}) ([0-9a-f]{64})$")


def stamp_time(stamp: str) -> datetime:
    return datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)


def parse_chain(text: str):
    """[(stamp, name, archive_sha, link_sha)], and the numbers of bad lines."""
    entries, bad = [], []
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        m = LINE.match(line)
        if m:
            entries.append(m.groups())
        else:
            bad.append(n)
    return entries, bad


def link(prev: str, archive_sha: str) -> str:
    return hashlib.sha256(f"{prev} {archive_sha}".encode()).hexdigest()


def check_links(entries) -> list[str]:
    problems, prev = [], "GENESIS"
    for n, (stamp, name, archive_sha, link_sha) in enumerate(entries, 1):
        want = link(prev, archive_sha)
        if want != link_sha:
            problems.append(f"chain line {n} ({name}): link {link_sha[:12]}… does not follow from the line "
                            f"before (expected {want[:12]}…)")
        prev = link_sha
    return problems


class Report:
    def __init__(self):
        self.failures, self.notes, self.passes = [], [], []

    def fail(self, msg):
        self.failures.append(msg)

    def note(self, msg):
        self.notes.append(msg)

    def ok(self, msg):
        self.passes.append(msg)


def verify(s3, bucket: str, prefix: str, host: str, days: float, all_archives: bool,
           expire_days: int, now: datetime | None = None, every_version: bool = False) -> Report:
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(days=days)
    base = f"{prefix}/{host}" if prefix else host
    chain_key = f"{base}/hash-chain.log"
    r = Report()

    versions = []
    for page in s3.get_paginator("list_object_versions").paginate(Bucket=bucket, Prefix=chain_key):
        versions += [v for v in page.get("Versions", []) if v["Key"] == chain_key]
    if not versions:
        r.fail(f"no hash-chain.log at s3://{bucket}/{chain_key}")
        return r
    # S3 lists a key's versions newest first; uploads within one second share
    # a LastModified, so the listing order, not the time, decides.
    versions.reverse()
    latest = next((v for v in versions if v.get("IsLatest")), versions[-1])

    def read(version):
        return s3.get_object(Bucket=bucket, Key=chain_key, VersionId=version["VersionId"])["Body"].read().decode()

    current_text = read(latest)
    entries, bad = parse_chain(current_text)
    for n in bad:
        r.fail(f"chain line {n} is not in the expected form")
    if not entries:
        r.fail("the chain file holds no entries")
        return r

    # 1. The links.
    link_problems = check_links(entries)
    for p in link_problems:
        r.fail(p)
    if not link_problems:
        r.ok(f"all {len(entries)} links follow from GENESIS")

    # 4. Older versions of the chain file are the start of the current one.
    # A rewrite of an entry shows against any version uploaded after that
    # entry and before the rewrite. The oldest version, the version from
    # --days ago, and versions 1, 2, 4, 8 … uploads back from the newest
    # catch it without reading every version; --every-version reads them all.
    idx = {len(versions) - 1 - step for step in (2 ** k for k in range(32)) if step < len(versions)}
    idx.add(0)
    before = [i for i, v in enumerate(versions) if v["LastModified"] <= since]
    if before:
        idx.add(before[-1])
    if every_version:
        idx = set(range(len(versions)))
    older = [versions[i] for i in sorted(idx)]
    for v in older:
        if v is latest:
            continue
        text = read(v)
        when = v["LastModified"].strftime("%Y-%m-%d %H:%MZ")
        if current_text.startswith(text):
            r.ok(f"the chain file as uploaded {when} is the start of the current one")
        else:
            old_entries, _ = parse_chain(text)
            if old_entries and entries and old_entries[0][3] != entries[0][3]:
                r.note(f"the chain file as uploaded {when} begins a different chain; the chain restarted "
                       "since (a rebuilt box starts a new one)")
            else:
                r.fail(f"the chain file as uploaded {when} is not the start of the current one: "
                       "the history has been rewritten")

    # 2. Archives named in the chain, against archives in the bucket.
    in_bucket = {}
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=f"{base}/"):
        for o in page.get("Contents", []):
            name = o["Key"].rsplit("/", 1)[-1]
            if name.startswith("logs-") and name.endswith(".tar.zst"):
                in_bucket[name] = o["Key"]
    named = {e[1]: e for e in entries}
    first = stamp_time(entries[0][0])
    expired, pending = 0, 0
    for name, (stamp, *_rest) in named.items():
        if name in in_bucket:
            continue
        t = stamp_time(stamp)
        if t < now - timedelta(days=expire_days):
            expired += 1
        elif t > now - timedelta(hours=24):
            pending += 1
        else:
            r.fail(f"{name} is named in the chain but missing from the bucket")
    if expired:
        r.note(f"{expired} archive(s) named in the chain have passed the bucket's {expire_days}-day expiry")
    if pending:
        r.note(f"{pending} archive(s) from the last day are named in the chain but not uploaded yet")
    stray_old = 0
    for name in sorted(set(in_bucket) - set(named)):
        m = re.search(r"-(\d{8}T\d{6}Z)\.tar\.zst$", name)
        if m and stamp_time(m.group(1)) < first:
            stray_old += 1
        else:
            r.fail(f"{name} is in the bucket but not named in the chain")
    if stray_old:
        r.note(f"{stray_old} archive(s) in the bucket are from before this chain began")
    if not any("missing from the bucket" in f or "not named in the chain" in f for f in r.failures):
        r.ok(f"the chain and the bucket name the same {len(named) - expired - pending} archive(s)")

    # 3. Archive contents against the chain.
    checked, mismatched = 0, 0
    for name, (stamp, _n, archive_sha, _l) in named.items():
        if name not in in_bucket or (not all_archives and stamp_time(stamp) < since):
            continue
        h = hashlib.sha256()
        body = s3.get_object(Bucket=bucket, Key=in_bucket[name])["Body"]
        for chunk in iter(lambda: body.read(1 << 20), b""):
            h.update(chunk)
        checked += 1
        if h.hexdigest() != archive_sha:
            mismatched += 1
            r.fail(f"{name} no longer hashes to the SHA-256 the chain recorded")
    if checked and not mismatched:
        scope = "every archive" if all_archives else f"the archives from the last {days:g} days"
        r.ok(f"{scope} ({checked}) hash to what the chain recorded")
    return r


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Check a server's exported log chain in S3.")
    p.add_argument("--s3-uri", required=True, help="the server's log_export_s3_uri, s3://bucket/prefix")
    p.add_argument("--host", required=True, help="the server's short hostname (hostname -s)")
    p.add_argument("--profile", default=None, help="AWS profile with read access to the log bucket")
    p.add_argument("--region", default=None)
    p.add_argument("--days", type=float, default=35, help="hash the archives from this many days (default 35)")
    p.add_argument("--all", action="store_true", help="hash every archive in the bucket")
    p.add_argument("--every-version", action="store_true",
                   help="compare every kept version of the chain file, not a sample")
    p.add_argument("--expire-days", type=int, default=396,
                   help="the bucket's archive expiry, lock plus 30 days (default 396)")
    p.add_argument("--endpoint-url", default=None, help=argparse.SUPPRESS)
    args = p.parse_args(argv)

    m = re.match(r"^s3://([^/]+)/?(.*)$", args.s3_uri)
    if not m:
        print("verify-log-chain: --s3-uri should look like s3://bucket/prefix", file=sys.stderr)
        return 2
    bucket, prefix = m.group(1), m.group(2).strip("/")
    try:
        import boto3
    except ImportError:
        print("verify-log-chain: boto3 is not installed (pip install boto3)", file=sys.stderr)
        return 2
    s3 = boto3.Session(profile_name=args.profile, region_name=args.region).client(
        "s3", endpoint_url=args.endpoint_url)
    r = verify(s3, bucket, prefix, args.host, args.days, args.all, args.expire_days,
               every_version=args.every_version)
    for msg in r.passes:
        print(f"  ok    {msg}")
    for msg in r.notes:
        print(f"  note  {msg}")
    for msg in r.failures:
        print(f"  FAIL  {msg}")
    print("The log chain checks out." if not r.failures else
          f"The log chain does not check out: {len(r.failures)} problem(s) above.")
    return 1 if r.failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
