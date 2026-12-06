#!/usr/bin/env python3
"""The backup bucket's protections, held by CI's lint job:

    python3 docker/tests/test_aws_backup_policy.py

aws-backup-setup.py is what makes a server's backups survive the server's own
key. That rests on four things this test holds:

  - the box's IAM policy can add, read and delete current objects, and list
    and read old versions, and nothing else: never s3:DeleteObjectVersion,
    never a change to versioning, lifecycle, Object Lock, retention, legal
    holds or the bucket policy, never a governance bypass, and no wildcard;
  - the bucket is versioned;
  - old versions expire after 90 days, the figure the fellows privacy
    policy's promise about backup copies depends on;
  - Object Lock is GOVERNANCE, no longer than the noncurrent expiry, and is
    switched on only after versioning.

The bucket calls run against a recording fake, and also against moto when it
is installed.
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("backup_setup", ROOT / "scripts/server/aws-backup-setup.py")
setup = importlib.util.module_from_spec(spec)
sys.modules["backup_setup"] = setup
spec.loader.exec_module(setup)

failures = 0


def check(cond, msg):
    global failures
    print(("ok: " if cond else "FAIL: ") + msg)
    if not cond:
        failures += 1


ALLOWED = {"s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:ListBucket",
           "s3:GetBucketLocation", "s3:GetObjectVersion", "s3:ListBucketVersions"}
FORBIDDEN = {"s3:DeleteObjectVersion", "s3:PutBucketVersioning", "s3:PutLifecycleConfiguration",
             "s3:PutBucketObjectLockConfiguration", "s3:PutObjectRetention", "s3:PutObjectLegalHold",
             "s3:BypassGovernanceRetention", "s3:PutBucketPolicy", "s3:DeleteBucketPolicy",
             "s3:DeleteBucket", "s3:PutEncryptionConfiguration", "s3:PutBucketPublicAccessBlock"}

policy = setup.backup_policy("example-backups")
actions = set()
for st in policy["Statement"]:
    acts = st["Action"] if isinstance(st["Action"], list) else [st["Action"]]
    actions.update(acts)
    check(st["Effect"] == "Allow" and "NotAction" not in st and "NotResource" not in st,
          f"{st['Sid']}: a plain Allow, no NotAction or NotResource")
    res = st["Resource"] if isinstance(st["Resource"], list) else [st["Resource"]]
    check(all(r in ("arn:aws:s3:::example-backups", "arn:aws:s3:::example-backups/backups/*") for r in res),
          f"{st['Sid']}: scoped to the backup bucket and its backups/ prefix")
    if "s3:ListBucket" in acts or "s3:ListBucketVersions" in acts:
        check(st.get("Condition", {}).get("StringLike", {}).get("s3:prefix") == "backups/*",
              f"{st['Sid']}: listing limited to backups/")
check(not any("*" in a for a in actions), "no wildcard action")
check(actions <= ALLOWED, f"only the expected actions (extra: {sorted(actions - ALLOWED)})")
check(not actions & FORBIDDEN, f"no action that destroys versions or changes the bucket (found: {sorted(actions & FORBIDDEN)})")

check(setup.versioning_config() == {"Status": "Enabled"}, "versioning is Enabled")
rules = {r["ID"]: r for r in setup.lifecycle_config()["Rules"]}
nc = rules.get("expire-old-noncurrent-versions", {})
check(nc.get("Status") == "Enabled" and nc.get("Filter") == {"Prefix": ""}
      and nc.get("NoncurrentVersionExpiration") == {"NoncurrentDays": 90},
      "old versions expire after 90 days, bucket-wide")
check(setup.NONCURRENT_DAYS == 90, "NONCURRENT_DAYS is 90 (the fellows policy depends on it; change both together)")
check(setup.DEFAULT_LOCK_DAYS <= setup.NONCURRENT_DAYS, "the default lock is no longer than the noncurrent expiry")
lock = setup.object_lock_config(setup.DEFAULT_LOCK_DAYS)
check(lock == {"ObjectLockEnabled": "Enabled",
               "Rule": {"DefaultRetention": {"Mode": "GOVERNANCE", "Days": 90}}}, "Object Lock is GOVERNANCE for 90 days")
for bad in (0, 91, 365):
    try:
        setup.object_lock_config(bad)
        check(False, f"a {bad}-day lock is refused")
    except ValueError:
        check(True, f"a {bad}-day lock is refused")
for argv, good in ((["--object-lock-days", "91"], False), (["--object-lock-days", "-1"], False),
                   (["--object-lock-days", "30"], True), ([], True)):
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            a = setup.parse_args(["--bucket", "b", "--iam-user", "u", *argv])
        check(good, f"parse_args {argv} accepted (lock {a.object_lock_days})")
    except SystemExit:
        check(not good, f"parse_args {argv} refused")


class ClientError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.response = {"Error": {"Code": code}}


setup.ClientError = ClientError


class FakeS3:
    def __init__(self, exists=False, locked=False):
        self.exists, self.locked, self.calls = exists, locked, []

    def __getattr__(self, name):
        def call(**kw):
            self.calls.append((name, kw))
            if name == "create_bucket" and self.exists:
                raise ClientError("BucketAlreadyOwnedByYou")
            if name == "get_object_lock_configuration":
                if not self.locked:
                    raise ClientError("ObjectLockConfigurationNotFoundError")
                return {"ObjectLockConfiguration": {"ObjectLockEnabled": "Enabled"}}
            return {}
        return call

    def names(self):
        return [n for n, _ in self.calls]

    def args(self, name):
        return next(kw for n, kw in self.calls if n == name)


def quiet(fn, *a, **kw):
    with contextlib.redirect_stdout(io.StringIO()) as out:
        fn(*a, **kw)
    return out.getvalue()


s3 = FakeS3()
quiet(setup.create_bucket, s3, "b", "ap-southeast-2")
n = s3.names()
check(s3.args("create_bucket").get("ObjectLockEnabledForBucket") is True, "a new bucket is created with Object Lock")
check(s3.args("put_bucket_versioning")["VersioningConfiguration"] == {"Status": "Enabled"}, "a new bucket is versioned")
check(s3.args("put_bucket_lifecycle_configuration")["LifecycleConfiguration"] == setup.lifecycle_config(),
      "a new bucket gets the lifecycle rules")
check(n.index("put_bucket_versioning") < n.index("put_object_lock_configuration"), "versioning is set before the lock")

s3 = FakeS3(exists=True)
out = quiet(setup.create_bucket, s3, "b", "ap-southeast-2")
check("put_object_lock_configuration" not in s3.names() and "--lock-existing-bucket" in out,
      "an existing unlocked bucket is not locked unless asked, and the operator is told how")
check("put_bucket_versioning" in s3.names() and "put_bucket_lifecycle_configuration" in s3.names(),
      "an existing bucket still gets versioning and the lifecycle rules")

s3 = FakeS3(exists=True)
quiet(setup.create_bucket, s3, "b", "ap-southeast-2", 90, True)
n = s3.names()
check("put_object_lock_configuration" in n and n.index("put_bucket_versioning") < n.index("put_object_lock_configuration"),
      "--lock-existing-bucket locks an existing bucket, after versioning")

s3 = FakeS3(exists=True, locked=True)
quiet(setup.create_bucket, s3, "b", "ap-southeast-2", 30)
check(s3.args("put_object_lock_configuration")["ObjectLockConfiguration"]["Rule"]["DefaultRetention"]["Days"] == 30,
      "an already-locked bucket has its default retention updated")

s3 = FakeS3()
quiet(setup.create_bucket, s3, "b", "ap-southeast-2", 0)
check("ObjectLockEnabledForBucket" not in s3.args("create_bucket") and "put_object_lock_configuration" not in s3.names(),
      "--object-lock-days 0 makes a bucket without Object Lock")

# The same against moto's S3, when it is installed.
try:
    import boto3
    from botocore.exceptions import ClientError as BotoClientError
    from moto import mock_aws
except ImportError:
    print("skip: moto is not installed; the fake above stands in")
else:
    setup.ClientError = BotoClientError
    with mock_aws():
        real = boto3.client("s3", region_name="ap-southeast-2")
        quiet(setup.create_bucket, real, "moto-new", "ap-southeast-2")
        check(real.get_bucket_versioning(Bucket="moto-new")["Status"] == "Enabled", "moto: new bucket versioned")
        conf = real.get_object_lock_configuration(Bucket="moto-new")["ObjectLockConfiguration"]
        ret = conf["Rule"]["DefaultRetention"]
        check(ret["Mode"] == "GOVERNANCE" and ret["Days"] == 90 and not ret.get("Years"),
              "moto: new bucket locked 90 days")
        lc = real.get_bucket_lifecycle_configuration(Bucket="moto-new")["Rules"]
        check(any(r.get("NoncurrentVersionExpiration", {}).get("NoncurrentDays") == 90 for r in lc),
              "moto: noncurrent versions expire after 90 days")

print(f"\n{failures} failure(s)")
sys.exit(1 if failures else 0)
