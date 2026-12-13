#!/usr/bin/env python3
"""Tests for restic-versions.py and version-drill.sh.

    python3 ansible/roles/backup/files/test_restic_versions.py

The unit checks need nothing. The recovery checks run real restic against an
in-process moto S3 server with a versioned, Object-Locked bucket, damage the
repository three ways the box's own key could (a forget --prune of every
snapshot, garbage written over every pack, every object deleted), and prove
the repository comes back from its object versions, both into a directory and
by server-side copy, and through version-drill.sh. They need restic and
moto[server]; without them the script says so and fails when
REQUIRE_RECOVERY_TESTS=1 (CI sets it).
"""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("rv", HERE / "restic-versions.py")
rv = importlib.util.module_from_spec(spec)
sys.modules["rv"] = rv
spec.loader.exec_module(rv)

failures = 0


def check(cond, msg):
    global failures
    print(("ok: " if cond else "FAIL: ") + msg)
    if not cond:
        failures += 1


def t(s):
    return datetime(2026, 12, 1, 0, 0, s, tzinfo=timezone.utc)


# --- unit -------------------------------------------------------------------
r = rv.parse_repo("s3:s3.amazonaws.com/bkt/backups/svc")
check(r == rv.Repo(None, "bkt", "backups/svc"), "AWS repository string uses AWS's own endpoint")
r = rv.parse_repo("s3:https://s3.ap-southeast-2.amazonaws.com/bkt/backups/svc/")
check(r.endpoint is None and r.prefix == "backups/svc", "regional AWS host and trailing slash")
r = rv.parse_repo("s3:http://127.0.0.1:9000/bkt/p")
check(r.endpoint == "http://127.0.0.1:9000", "other hosts become the endpoint")
for bad in ("/srv/repo", "s3:host-only", "rest:http://x/y"):
    try:
        rv.parse_repo(bad)
        check(False, f"refuses {bad!r}")
    except rv.Refused:
        check(True, f"refuses {bad!r}")
check(rv.Repo(None, "b", "backups/a").overlaps(rv.Repo(None, "b", "backups")), "a parent prefix overlaps")
check(not rv.Repo(None, "b", "backups/a").overlaps(rv.Repo(None, "b", "backups/ab")), "a sibling prefix does not")
check(not rv.Repo(None, "b", "x").overlaps(rv.Repo(None, "c", "x")), "another bucket does not")

repo = rv.Repo(None, "b", "p")
events = {
    "p/config": [("put", t(1), True, "c1", 10)],
    "p/keys/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa": [("put", t(1), True, "k1", 10)],
    # written at 2, pruned at 5
    "p/data/aa/bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb": [("delete", t(5), True, "m1", 0), ("put", t(2), False, "x1", 100)],
    # written at 2, overwritten at 6
    "p/data/bb/cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc": [("put", t(6), True, "y2", 9), ("put", t(2), False, "y1", 100)],
    # written after the chosen time
    "p/snapshots/dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd": [("put", t(8), True, "z1", 5)],
    "p/locks/eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee": [("put", t(2), False, "l1", 1)],
    # a put and a delete marker in the same second: the latest one wins
    "p/index/ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff": [("delete", t(3), True, "m2", 0), ("put", t(3), False, "i1", 4)],
}
for evs in events.values():
    evs.sort(key=lambda e: (e[1], e[2]), reverse=True)
picks = {p.rel: p for p in rv.choose(events, repo, t(4))}
K, X, Y = "keys/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "data/aa/bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", "data/bb/cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
check(set(picks) == {"config", K, X, Y}, f"view at t4 holds the right keys: {sorted(picks)}")
check(picks[X].version_id == "x1" and not picks[X].current, "a pruned pack comes from its noncurrent version")
check(picks[Y].version_id == "y1", "an overwritten pack comes from the version before the overwrite")
check(not any(r.startswith("locks/") for r in picks), "lock files are never copied")
evil = dict(events)
evil["p/../../etc/cron.d/x"] = [("put", t(1), True, "v1", 1)]
evil["p/data/aa/../../../../tmp/x"] = [("put", t(1), True, "v2", 1)]
evil["p/README"] = [("put", t(1), True, "v3", 1)]
import contextlib
with contextlib.redirect_stderr(io.StringIO()) as err:
    picked = {p.rel for p in rv.choose(evil, repo, t(4))}
check(picked == set(picks) and err.getvalue().count("ignored") == 3,
      "keys that are not restic files, '..' included, are never picked")
check("noncurrent=2" in rv.summary(list(picks.values())), "summary counts the noncurrent versions")
try:
    rv.sane(rv.choose(events, repo, t(0)), t(0))
    check(False, "a time before the repository existed is refused")
except rv.Refused:
    check(True, "a time before the repository existed is refused")
buf = io.StringIO()
rv.timeline(events, repo, out=buf)
check("<- replaced objects" in buf.getvalue() and "current objects: 4" in buf.getvalue(),
      "timeline flags the hour with replaced objects and counts current objects")
try:
    rv.verify_name("data/ab/" + "0" * 64, hashlib.sha256(b"x").hexdigest())
    check(False, "a pack whose content does not match its name is refused")
except rv.Refused:
    check(True, "a pack whose content does not match its name is refused")
rv.verify_name("config", "anything")
check(True, "config is not content-addressed and is not checked against its name")


# --- recovery against moto -------------------------------------------------
def recovery_tests():
    try:
        import boto3
        from moto.server import ThreadedMotoServer
    except ImportError:
        return "moto[server] and boto3 are not installed"
    if not shutil.which("restic"):
        return "restic is not installed"

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    server = ThreadedMotoServer(ip_address="127.0.0.1", port=port, verbose=False)
    server.start()
    endpoint = f"http://127.0.0.1:{port}"
    env = dict(os.environ, AWS_ACCESS_KEY_ID="testing", AWS_SECRET_ACCESS_KEY="testing",
               AWS_DEFAULT_REGION="ap-southeast-2", RESTIC_PASSWORD="drill-password")
    for k in ("RESTIC_REPOSITORY", "RESTIC_PASSWORD_FILE", "AWS_PROFILE"):
        env.pop(k, None)
    os.environ.update({k: env[k] for k in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_DEFAULT_REGION")})
    s3 = boto3.client("s3", endpoint_url=endpoint, region_name="ap-southeast-2")
    loc = {"LocationConstraint": "ap-southeast-2"}
    s3.create_bucket(Bucket="backups-locked", CreateBucketConfiguration=loc, ObjectLockEnabledForBucket=True)
    s3.put_bucket_versioning(Bucket="backups-locked", VersioningConfiguration={"Status": "Enabled"})
    s3.put_object_lock_configuration(Bucket="backups-locked", ObjectLockConfiguration={
        "ObjectLockEnabled": "Enabled", "Rule": {"DefaultRetention": {"Mode": "GOVERNANCE", "Days": 90}}})
    s3.create_bucket(Bucket="recovery-scratch", CreateBucketConfiguration=loc)

    work = Path(tempfile.mkdtemp(prefix="rv-test-"))
    src = work / "src"
    src.mkdir()

    def restic(repo, *args, ok=True):
        p = subprocess.run(["restic", "-r", repo, "--no-cache", *args], env=env, text=True, capture_output=True)
        if ok and p.returncode != 0:
            raise RuntimeError(f"restic {' '.join(args)}: {p.stderr}")
        return p

    def run_tool(*args):
        return subprocess.run([sys.executable, str(HERE / "restic-versions.py"), *args],
                              env=env, text=True, capture_output=True)

    def stamp():
        time.sleep(1.2)
        at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        time.sleep(1.2)
        return at

    try:
        repos = {}
        for name in ("prune", "overwrite", "delete"):
            repo = f"s3:{endpoint}/backups-locked/backups/{name}-backup"
            restic(repo, "init")
            (src / "note.txt").write_text("first\n")
            restic(repo, "backup", str(src))
            (src / "note.txt").write_text("second\n")
            (src / "blob.bin").write_bytes(os.urandom(200_000))
            restic(repo, "backup", str(src))
            repos[name] = repo
        at = stamp()

        # The damage, each done with nothing more than the box's own rights.
        ids = [x["id"] for x in json.loads(restic(repos["prune"], "snapshots", "--json").stdout)]
        restic(repos["prune"], "forget", "--prune", *ids)
        check(restic(repos["prune"], "snapshots", "--json").stdout.strip() in ("[]", "null"),
              "attack 1: forget --prune left the live repository with no snapshots")
        pages = s3.get_paginator("list_objects_v2").paginate(Bucket="backups-locked", Prefix="backups/overwrite-backup/data/")
        for page in pages:
            for o in page.get("Contents", []):
                s3.put_object(Bucket="backups-locked", Key=o["Key"], Body=b"encrypted by someone else")
        check(restic(repos["overwrite"], "check", ok=False).returncode != 0,
              "attack 2: packs overwritten with garbage fail restic check")
        pages = s3.get_paginator("list_objects_v2").paginate(Bucket="backups-locked", Prefix="backups/delete-backup/")
        for page in pages:
            for o in page.get("Contents", []):
                s3.delete_object(Bucket="backups-locked", Key=o["Key"])
        check(restic(repos["delete"], "snapshots", ok=False).returncode != 0,
              "attack 3: every object deleted leaves no repository")

        # Object Lock: the versions the attacks left behind cannot be removed.
        v = s3.list_object_versions(Bucket="backups-locked", Prefix="backups/delete-backup/config")["Versions"][0]
        try:
            s3.delete_object(Bucket="backups-locked", Key=v["Key"], VersionId=v["VersionId"])
            check(False, "GOVERNANCE lock refuses deleting a version without a bypass")
        except s3.exceptions.ClientError:
            check(True, "GOVERNANCE lock refuses deleting a version without a bypass")

        tl = run_tool("timeline", "--repo", repos["prune"])
        check(tl.returncode == 0 and "deleted" in tl.stdout, "timeline lists the prune's deletions")

        for name, repo in repos.items():
            dest = work / f"rebuilt-{name}"
            out = run_tool("materialise", "--repo", repo, "--at", at, "--to-dir", str(dest), "--min-free-mb", "1")
            check(out.returncode == 0 and "noncurrent=0" not in out.stdout,
                  f"{name}: rebuilt into a directory from noncurrent versions ({out.stdout.strip() or out.stderr.strip()})")
            check(restic(str(dest), "check", ok=False).returncode == 0, f"{name}: restic check passes on the rebuilt repository")
            restic(str(dest), "restore", "latest", "--target", str(work / f"out-{name}"))
            got = next((work / f"out-{name}").rglob("note.txt")).read_text()
            check(got == "second\n", f"{name}: the latest snapshot before the damage restores")

        dst = "s3:" + endpoint + "/recovery-scratch/recovered/prune"
        out = run_tool("materialise", "--repo", repos["prune"], "--at", at, "--to-repo", dst)
        check(out.returncode == 0, f"server-side copy into a scratch bucket ({out.stderr.strip()})")
        check(restic(dst, "check", ok=False).returncode == 0, "restic check passes on the server-side copy")

        out = run_tool("materialise", "--repo", repos["prune"], "--at", at, "--to-repo", dst)
        check(out.returncode == 2 and "already holds" in out.stderr, "refuses a destination prefix that is not empty")
        out = run_tool("materialise", "--repo", repos["prune"], "--at", at, "--to-repo",
                       f"s3:{endpoint}/backups-locked/backups")
        check(out.returncode == 2 and "overlaps" in out.stderr, "refuses a destination that overlaps the source")
        out = run_tool("materialise", "--repo", repos["overwrite"], "--days-ago", "0", "--to-dir",
                       str(work / "after-damage"), "--min-free-mb", "1")
        check(out.returncode == 2 and "SHA-256" in out.stderr, "refuses to rebuild from overwritten packs")
        out = run_tool("materialise", "--repo", repos["prune"], "--at", "2020-01-01T00:00:00Z",
                       "--to-dir", str(work / "too-early"), "--min-free-mb", "1")
        check(out.returncode == 2 and "no repository config" in out.stderr, "refuses a time before the repository existed")
        check(not (work / "too-early").exists(), "a refused rebuild writes nothing")

        # The drill script, end to end, against the pruned repository.
        conf = work / "etc-restic"
        (conf / "services").mkdir(parents=True)
        (conf / "config.env").write_text("AWS_ACCESS_KEY_ID=testing\nAWS_SECRET_ACCESS_KEY=testing\n"
                                         "AWS_DEFAULT_REGION=ap-southeast-2\n")
        (conf / "services" / "prune.env").write_text(
            f"SERVICE_NAME=prune\nRESTIC_REPOSITORY={repos['prune']}\nRESTIC_PASSWORD=drill-password\n")
        denv = dict(env, BACKUP_CONFIG_DIR=str(conf), DRILL_STATE_DIR=str(work / "state"),
                    DRILL_MIN_FREE_MB="1", VERSION_DRILL_PYTHON=sys.executable)
        denv.pop("RESTIC_PASSWORD")
        d = subprocess.run(["bash", str(HERE / "version-drill.sh"), "--at", at], env=denv, text=True, capture_output=True)
        report = (work / "state" / "versions-latest.txt").read_text() if (work / "state" / "versions-latest.txt").exists() else ""
        check(d.returncode == 0 and "RESULT: PASS" in report and "noncurrent=0" not in report,
              "version-drill.sh passes against the pruned repository")
        check(not list((work / "state" / "scratch").iterdir()), "the drill leaves no scratch copy behind")
        d = subprocess.run(["bash", str(HERE / "version-drill.sh"), "--at", "2020-01-01T00:00:00Z"],
                           env=denv, text=True, capture_output=True)
        report = (work / "state" / "versions-latest.txt").read_text()
        check(d.returncode != 0 and "FAIL" in report, "version-drill.sh fails, and says so, when no rebuild is possible")
    finally:
        server.stop()
        shutil.rmtree(work, ignore_errors=True)
    return None


skipped = recovery_tests()
if skipped:
    print(f"SKIP: recovery tests: {skipped}")
    if os.environ.get("REQUIRE_RECOVERY_TESTS") == "1":
        failures += 1
print(f"\n{failures} failure(s)")
sys.exit(1 if failures else 0)
