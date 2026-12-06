#!/usr/bin/env python3
"""
Provision AWS resources for the backup flow used by this server template.

This script is intended to run on your local machine, not on the VPS.
It creates or updates:
  - one dedicated S3 bucket for backup repositories, versioned, with old
    versions kept 90 days and, by default, Object Lock in GOVERNANCE mode
    holding every version for those same 90 days
  - one dedicated IAM user for backup access
  - one inline IAM policy scoped to that bucket
  - one access key for the IAM user, if the user has no existing keys

The new access key goes straight into the server repo's encrypted restic
settings, secrets/backup/config.env.sops, through set-app-secret.sh: the
secret is never printed and never written to a plaintext file. The repo must
already use SOPS with the owner and recovery keys in .sops.yaml
(secrets/README.md); the script checks that before it mints a key.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path


RESET = "\033[0m"
BOLD = "\033[1m"
GREEN = "\033[32m"
YELLOW = "\033[33m"


def ok(message: str) -> None:
    print(f"  {GREEN}✓{RESET} {message}")


def skip(message: str) -> None:
    print(f"  {YELLOW}-{RESET} {message}")


def warn(message: str) -> None:
    print(f"  {YELLOW}!{RESET} {message}")


def section(title: str) -> None:
    print(f"\n{BOLD}{title}{RESET}")
    print("-" * len(title))


# How long S3 keeps a version after the box's key deletes or replaces it.
# The fellows privacy policy's promise about backup copies rests on this
# figure (with KEEP_MONTHLY and the weekly prune): change them together.
NONCURRENT_DAYS = 90

# Object Lock holds every version this long after it is written. It must not
# exceed NONCURRENT_DAYS: a version is locked from when it was written, and
# becomes noncurrent no earlier than that, so with the lock no longer than the
# expiry the lifecycle rule never meets a version still locked, and nothing is
# kept longer than it was before the lock.
DEFAULT_LOCK_DAYS = 90


def backup_policy(bucket: str) -> dict:
    """The box's own rights. It may add, read and delete current objects (a
    delete only adds a delete marker in a versioned bucket), and list and read
    old versions for the version drill. It may never delete a version or
    change the bucket's versioning, lifecycle, lock or policy;
    docker/tests/test_aws_backup_policy.py holds that in CI."""
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "BackupBucketObjects",
                "Effect": "Allow",
                "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
                "Resource": f"arn:aws:s3:::{bucket}/backups/*",
            },
            {
                "Sid": "BackupBucketList",
                "Effect": "Allow",
                "Action": ["s3:ListBucket", "s3:GetBucketLocation"],
                "Resource": f"arn:aws:s3:::{bucket}",
                "Condition": {"StringLike": {"s3:prefix": "backups/*"}},
            },
            {
                "Sid": "BackupVersionsRead",
                "Effect": "Allow",
                "Action": ["s3:GetObjectVersion"],
                "Resource": f"arn:aws:s3:::{bucket}/backups/*",
            },
            {
                "Sid": "BackupVersionsList",
                "Effect": "Allow",
                "Action": ["s3:ListBucketVersions"],
                "Resource": f"arn:aws:s3:::{bucket}",
                "Condition": {"StringLike": {"s3:prefix": "backups/*"}},
            },
        ],
    }


def versioning_config() -> dict:
    return {"Status": "Enabled"}


def lifecycle_config() -> dict:
    return {
        "Rules": [
            {
                "ID": "expire-incomplete-multipart",
                "Status": "Enabled",
                "Filter": {"Prefix": ""},
                "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 7},
            },
            {
                "ID": "expire-old-noncurrent-versions",
                "Status": "Enabled",
                "Filter": {"Prefix": ""},
                "NoncurrentVersionExpiration": {"NoncurrentDays": NONCURRENT_DAYS},
            },
        ]
    }


def object_lock_config(days: int) -> dict:
    """GOVERNANCE only. COMPLIANCE binds even the account's root user, and a
    retention that can never be shortened could collide with an erasure
    promise, so this script does not offer it."""
    if not 1 <= days <= NONCURRENT_DAYS:
        raise ValueError(f"the lock must be 1 to {NONCURRENT_DAYS} days, not {days}")
    return {
        "ObjectLockEnabled": "Enabled",
        "Rule": {"DefaultRetention": {"Mode": "GOVERNANCE", "Days": days}},
    }


def bucket_has_lock(s3, bucket: str) -> bool:
    try:
        conf = s3.get_object_lock_configuration(Bucket=bucket)
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ObjectLockConfigurationNotFoundError":
            return False
        raise
    return conf.get("ObjectLockConfiguration", {}).get("ObjectLockEnabled") == "Enabled"


def create_bucket(s3, bucket: str, region: str, lock_days: int = DEFAULT_LOCK_DAYS,
                  lock_existing: bool = False) -> None:
    section("S3 bucket")
    created = False
    try:
        kwargs = {"Bucket": bucket}
        if region != "us-east-1":
            kwargs["CreateBucketConfiguration"] = {"LocationConstraint": region}
        if lock_days:
            kwargs["ObjectLockEnabledForBucket"] = True
        s3.create_bucket(**kwargs)
        ok(f"Created bucket: {bucket}" + (" (Object Lock enabled)" if lock_days else ""))
        created = True
    except ClientError as exc:
        code = exc.response["Error"]["Code"]
        if code in ("BucketAlreadyOwnedByYou", "BucketAlreadyExists"):
            skip(f"Bucket already exists: {bucket}")
        else:
            raise

    s3.put_public_access_block(
        Bucket=bucket,
        PublicAccessBlockConfiguration={
            "BlockPublicAcls": True,
            "IgnorePublicAcls": True,
            "BlockPublicPolicy": True,
            "RestrictPublicBuckets": True,
        },
    )
    ok("Enabled block public access")

    s3.put_bucket_versioning(Bucket=bucket, VersioningConfiguration=versioning_config())
    ok("Enabled bucket versioning")

    # Object Lock, after versioning: S3 enables it on an existing bucket only
    # once versioning is on. Enabling it cannot be undone, and versioning can
    # then never be suspended, so an existing bucket is changed only when the
    # operator asks (--lock-existing-bucket).
    if lock_days:
        locked = created or bucket_has_lock(s3, bucket)
        if locked or lock_existing:
            s3.put_object_lock_configuration(Bucket=bucket,
                                             ObjectLockConfiguration=object_lock_config(lock_days))
            ok(f"Object Lock: every new version held {lock_days} days (GOVERNANCE)")
        else:
            warn(f"{bucket} has no Object Lock. Re-run with --lock-existing-bucket to enable it; "
                 "that cannot be undone (docs/09, \"Object Lock on the backup bucket\").")
    elif not created and bucket_has_lock(s3, bucket):
        warn("--object-lock-days 0 leaves the bucket's existing Object Lock as it is")

    s3.put_bucket_encryption(
        Bucket=bucket,
        ServerSideEncryptionConfiguration={
            "Rules": [
                {
                    "ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"},
                    "BucketKeyEnabled": True,
                }
            ]
        },
    )
    ok("Enabled default SSE-S3 encryption")

    s3.put_bucket_lifecycle_configuration(Bucket=bucket, LifecycleConfiguration=lifecycle_config())
    ok(f"Applied lifecycle rules: incomplete uploads after 7 days, old versions after {NONCURRENT_DAYS} days")


def create_iam_user(iam, username: str, policy_name: str, policy_doc: dict):
    section("IAM user")
    created = False

    try:
        iam.create_user(UserName=username)
        ok(f"Created IAM user: {username}")
        created = True
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "EntityAlreadyExists":
            skip(f"IAM user already exists: {username}")
        else:
            raise

    iam.put_user_policy(
        UserName=username,
        PolicyName=policy_name,
        PolicyDocument=json.dumps(policy_doc),
    )
    ok(f"Applied inline policy: {policy_name}")

    if not created:
        keys = iam.list_access_keys(UserName=username)["AccessKeyMetadata"]
        if keys:
            warn(
                f"User already has {len(keys)} access key(s); skipping key creation. "
                "Delete old keys in AWS first if you want a replacement."
            )
            return None

    access_key = iam.create_access_key(UserName=username)["AccessKey"]
    ok(f"Created access key: {access_key['AccessKeyId']}")
    return access_key["AccessKeyId"], access_key["SecretAccessKey"]


def server_root() -> Path:
    env = os.environ.get("SERVER_ROOT")
    return Path(env) if env else Path(__file__).resolve().parents[3]


def sops_ready(root: Path) -> str | None:
    """Return why the repo cannot take an encrypted setting yet, or None."""
    sops_yaml = root / ".sops.yaml"
    if not sops_yaml.is_file():
        return (f"{root} has no .sops.yaml. This script writes the key into "
                "secrets/backup/config.env.sops; set up SOPS first (secrets/README.md).")
    live = "\n".join(l for l in sops_yaml.read_text().splitlines() if not l.lstrip().startswith("#"))
    holders = sorted(set(re.findall(r"<[a-z ]*public key>", live)))
    if holders:
        return (".sops.yaml still holds placeholder recipients (" + ", ".join(holders) + "). "
                "Put the owner and recovery public keys in it first (secrets/README.md).")
    return None


def sops_set(root: Path, target: list[str], key: str, value: str) -> None:
    """Write KEY=value into a SOPS file through set-app-secret.sh (value on stdin)."""
    helper = Path(__file__).resolve().parent / "set-app-secret.sh"
    env = dict(os.environ, SERVER_ROOT=str(root))
    proc = subprocess.run(["bash", str(helper), *target, key], input=value, text=True,
                          env=env, capture_output=True)
    if proc.returncode != 0:
        raise RuntimeError(f"set-app-secret.sh {' '.join(target)} {key} failed: {proc.stderr.strip()}")


def print_next_steps(bucket: str, region: str, creds) -> None:
    section("Settings")
    if creds is None:
        print("  No new access key was made, so secrets/backup/config.env.sops was not changed.")
    else:
        print(f"  AWS_ACCESS_KEY_ID={creds[0]}  (the secret key is in secrets/backup/config.env.sops, not shown)")
    print(f"  AWS_DEFAULT_REGION={region}")

    section("Each database's backup settings")
    print("  One file per database, secrets/backup/services/<service>.env.sops, holding:")
    print(f"    RESTIC_REPOSITORY=s3:s3.amazonaws.com/{bucket}/backups/<service>")
    print("    CONTAINER_NAME=<exact container name or compose service/container stem>")
    print("  Generate each repository password without seeing it:")
    print("    openssl rand -base64 33 | bash scripts/set-app-secret.sh --backup <service> RESTIC_PASSWORD")

    section("Important note")
    print("  This helper scopes backup IAM access to the bucket's backups/ prefix only.")
    print("  KEEP_DAILY / KEEP_WEEKLY / KEEP_MONTHLY control snapshot retention only.")
    print("  The backup run schedule is configured separately in Ansible via backup_schedule (default: hourly).")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Provision AWS bucket and IAM user for server backups."
    )
    parser.add_argument("--bucket", required=True, help="S3 bucket for Restic repositories")
    parser.add_argument("--iam-user", required=True, help="Dedicated IAM username for backups")
    parser.add_argument("--region", default="ap-southeast-2", help="AWS region")
    parser.add_argument("--profile", default=None, help="AWS profile from ~/.aws/config")
    parser.add_argument(
        "--policy-name",
        default=None,
        help="Inline IAM policy name (defaults to <iam-user>-policy)",
    )
    parser.add_argument(
        "--object-lock-days",
        type=int,
        default=DEFAULT_LOCK_DAYS,
        help=f"Hold every new version this many days in GOVERNANCE mode, 1 to {NONCURRENT_DAYS} "
             f"(default {DEFAULT_LOCK_DAYS}); 0 creates a new bucket without Object Lock",
    )
    parser.add_argument(
        "--lock-existing-bucket",
        action="store_true",
        help="Enable Object Lock on a bucket that already exists without it (cannot be undone)",
    )
    parser.add_argument(
        "--write-config",
        action="store_true",
        help="Accepted for older commands; the key is always written into secrets/backup/config.env.sops",
    )
    args = parser.parse_args(argv)
    if not 0 <= args.object_lock_days <= NONCURRENT_DAYS:
        parser.error(f"--object-lock-days must be 0 to {NONCURRENT_DAYS}: a longer lock would keep "
                     "backup copies past the noncurrent expiry, and the fellows privacy policy "
                     "promises otherwise")
    return args


def main(argv=None) -> int:
    args = parse_args(argv)
    policy_name = args.policy_name or f"{args.iam_user}-policy"
    root = server_root()
    not_ready = sops_ready(root)
    if not_ready:
        sys.exit(f"Not changed anything in AWS: {not_ready}")

    try:
        global boto3, ClientError
        import boto3
        from botocore.exceptions import ClientError
    except ImportError:
        sys.exit("boto3 is not installed. Run: pip install boto3")

    print(f"\n{BOLD}AWS backup setup{RESET}")
    print(f"  Bucket:    {args.bucket}")
    print(f"  IAM user:  {args.iam_user}")
    print(f"  Region:    {args.region}")
    if args.profile:
        print(f"  Profile:   {args.profile}")

    try:
        session = boto3.Session(profile_name=args.profile, region_name=args.region)
        sts = session.client("sts")
        account_id = sts.get_caller_identity()["Account"]
        print(f"  Account:   {account_id}")
        s3 = session.client("s3")
        iam = session.client("iam")
    except ClientError as exc:
        sys.exit(f"AWS authentication failed: {exc}")

    try:
        create_bucket(s3, args.bucket, args.region, args.object_lock_days, args.lock_existing_bucket)
        creds = create_iam_user(iam, args.iam_user, policy_name, backup_policy(args.bucket))
    except ClientError as exc:
        sys.exit(f"AWS error: {exc}")

    if creds is None:
        warn("No new secret access key was created, so the encrypted settings are unchanged.")
    else:
        try:
            for key, value in (("AWS_ACCESS_KEY_ID", creds[0]),
                               ("AWS_SECRET_ACCESS_KEY", creds[1]),
                               ("AWS_DEFAULT_REGION", args.region)):
                sops_set(root, ["--backup-config"], key, value)
        except RuntimeError as exc:
            sys.exit(f"{exc}\nThe new access key {creds[0]} could not be saved and its secret is not "
                     "shown. Delete that key on the IAM user in AWS, fix the cause above, and re-run.")
        ok("Wrote the key into secrets/backup/config.env.sops (encrypted)")

    print_next_steps(args.bucket, args.region, creds)

    section("Manual next steps")
    print("  1. Commit secrets/backup/ signed and push; the deploy installs it into /etc/restic.")
    print("  2. Add a secrets/backup/services/<service>.env.sops for each database (above).")
    print("  3. Run: ansible-playbook -i ansible/hosts ansible/backup.yml (provision.sh does this)")

    print(f"\n{GREEN}Done.{RESET}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
