#!/usr/bin/env python3
"""Tests for scripts/server/verify-log-chain.py against moto's S3.

    python3 docker/tests/test_verify_log_chain.py

Builds archives and a hash chain the way log-export.sh does, uploads them to
a versioned bucket run by run, then tampers with them in the ways a root
intruder on the box could, and checks that each is caught. Needs moto and
boto3; without them it says so and fails when REQUIRE_MOTO=1 (CI sets it).
"""
from __future__ import annotations

import hashlib
import importlib.util
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("vlc", ROOT / "scripts/server/verify-log-chain.py")
vlc = importlib.util.module_from_spec(spec)
sys.modules["vlc"] = vlc
spec.loader.exec_module(vlc)
failures = 0


def check(cond, msg):
    global failures
    print(("ok: " if cond else "FAIL: ") + msg)
    if not cond:
        failures += 1


# The link formula must be the one log-export.sh uses.
export = (ROOT / "ansible/roles/log-export/files/log-export.sh").read_text()
check("""link_sha="$(printf '%s %s' "$prev" "$archive_sha" | sha256sum | awk '{print $1}')\"""" in export
      and 'prev="GENESIS"' in export,
      "log-export.sh still links each archive as sha256(\"<previous link> <archive sha>\") from GENESIS")

try:
    import boto3
    from moto import mock_aws
except ImportError:
    print("SKIP: moto and boto3 are not installed")
    sys.exit(1 if os.environ.get("REQUIRE_MOTO") == "1" else 0)

BUCKET, PREFIX, HOST = "logs-bucket", "logs/prod", "box"
BASE = f"{PREFIX}/{HOST}"


def run_export(s3, chain: list[str], when: datetime, payload: bytes, upload_archive=True, prev=None):
    stamp = when.strftime("%Y%m%dT%H%M%SZ")
    name = f"logs-{HOST}-{stamp}.tar.zst"
    sha = hashlib.sha256(payload).hexdigest()
    p = prev if prev is not None else (chain[-1].split()[-1] if chain else "GENESIS")
    chain.append(f"{stamp} {name} {sha} {vlc.link(p, sha)}")
    if upload_archive:
        s3.put_object(Bucket=BUCKET, Key=f"{BASE}/{when.year}/{name}", Body=payload)
    s3.put_object(Bucket=BUCKET, Key=f"{BASE}/hash-chain.log", Body=("\n".join(chain) + "\n").encode())
    return name


def fresh(s3, n=6, start=None):
    start = start or datetime.now(timezone.utc) - timedelta(days=3)
    chain = []
    names = [run_export(s3, chain, start + timedelta(hours=i), f"archive {i}".encode()) for i in range(n)]
    return chain, names


def verify(s3, **kw):
    kw.setdefault("now", datetime.now(timezone.utc) + timedelta(days=40))
    return vlc.verify(s3, BUCKET, PREFIX, HOST, kw.pop("days", 60), kw.pop("all_archives", True), 396, **kw)


with mock_aws():
    s3 = boto3.client("s3", region_name="ap-southeast-2")

    counter = [0]

    def bucket():
        """A new versioned bucket for each case."""
        global BUCKET
        counter[0] += 1
        BUCKET = f"logs-bucket-{counter[0]}"
        s3.create_bucket(Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": "ap-southeast-2"})
        s3.put_bucket_versioning(Bucket=BUCKET, VersioningConfiguration={"Status": "Enabled"})

    bucket()
    chain, names = fresh(s3)
    r = verify(s3)
    check(not r.failures, f"a clean chain checks out ({r.failures})")
    check(any("links follow from GENESIS" in p for p in r.passes)
          and any("is the start of the current one" in p for p in r.passes)
          and any("hash to what the chain recorded" in p for p in r.passes), "every check reports a pass")

    key = next(k["Key"] for k in s3.list_objects_v2(Bucket=BUCKET, Prefix=BASE)["Contents"] if k["Key"].endswith(names[2]))
    s3.put_object(Bucket=BUCKET, Key=key, Body=b"edited")
    r = verify(s3)
    check(any(names[2] in f and "no longer hashes" in f for f in r.failures), "an archive replaced after upload is caught")

    bucket()
    chain, names = fresh(s3)
    key = next(k["Key"] for k in s3.list_objects_v2(Bucket=BUCKET, Prefix=BASE)["Contents"] if k["Key"].endswith(names[1]))
    s3.delete_object(Bucket=BUCKET, Key=key)
    r = verify(s3)
    check(any(names[1] in f and "missing from the bucket" in f for f in r.failures), "a deleted archive is caught")

    bucket()
    chain, names = fresh(s3)
    s3.put_object(Bucket=BUCKET, Key=f"{BASE}/2026/logs-{HOST}-20991231T000000Z.tar.zst", Body=b"x")
    r = verify(s3)
    check(any("not named in the chain" in f for f in r.failures), "an archive the chain does not name is caught")

    # A line edited without recomputing the links that follow.
    bucket()
    chain, names = fresh(s3)
    parts = chain[2].split()
    parts[2] = hashlib.sha256(b"other").hexdigest()
    edited = chain[:2] + [" ".join(parts)] + chain[3:]
    s3.put_object(Bucket=BUCKET, Key=f"{BASE}/hash-chain.log", Body=("\n".join(edited) + "\n").encode())
    r = verify(s3)
    check(any("chain line 3" in f and "does not follow" in f for f in r.failures), "an edited line breaks the links")

    # The whole chain rewritten consistently, as root on the box could, and uploaded.
    bucket()
    chain, names = fresh(s3)
    rewritten, prev = [], "GENESIS"
    for i, line in enumerate(chain):
        stamp, name, sha, _ = line.split()
        if i == 1:
            sha = hashlib.sha256(b"history as the intruder tells it").hexdigest()
        prev = vlc.link(prev, sha)
        rewritten.append(f"{stamp} {name} {sha} {prev}")
    s3.put_object(Bucket=BUCKET, Key=f"{BASE}/hash-chain.log", Body=("\n".join(rewritten) + "\n").encode())
    r = verify(s3)
    check(any("history has been rewritten" in f for f in r.failures),
          "a consistently rewritten chain is caught against its older locked versions")
    check(not any("does not follow" in f for f in r.failures), "the rewritten chain's own links are consistent")
    r = verify(s3, every_version=True)
    check(sum("history has been rewritten" in f for f in r.failures) >= 4,
          "--every-version compares every earlier version")

    # The newest archive not yet uploaded is a note; a garbled line is a failure.
    bucket()
    chain, names = fresh(s3)
    run_export(s3, chain, datetime.now(timezone.utc), b"newest", upload_archive=False)
    r = verify(s3, now=datetime.now(timezone.utc) + timedelta(hours=1))
    check(not r.failures and any("not uploaded yet" in n for n in r.notes), f"a pending archive is a note ({r.failures})")
    s3.put_object(Bucket=BUCKET, Key=f"{BASE}/hash-chain.log", Body=("\n".join(chain) + "\nrubbish\n").encode())
    r = verify(s3, now=datetime.now(timezone.utc) + timedelta(hours=1))
    check(any("not in the expected form" in f for f in r.failures), "a garbled line is caught")

    # A rebuilt box starts a new chain: the old archives are a note.
    bucket()
    chain, names = fresh(s3, start=datetime.now(timezone.utc) - timedelta(days=5))
    new_chain = []
    for i in range(3):
        run_export(s3, new_chain, datetime.now(timezone.utc) - timedelta(days=1) + timedelta(hours=i), f"new {i}".encode())
    r = verify(s3)
    check(not r.failures, f"a restarted chain checks out ({r.failures})")
    check(any("before this chain began" in n for n in r.notes) and any("different chain" in n for n in r.notes),
          "the restart and the older archives are reported as notes")

    r = verify(s3, all_archives=False, days=1.5, now=datetime.now(timezone.utc))
    check(any("last 1.5 days (3)" in p for p in r.passes), f"--days limits which archives are hashed ({r.passes})")

    bucket()
    r = verify(s3)
    check(any("no hash-chain.log" in f for f in r.failures), "a bucket with no chain is a failure")

print(f"\n{failures} failure(s)")
sys.exit(1 if failures else 0)
