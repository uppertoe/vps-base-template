#!/usr/bin/env python3
"""fetch-gateway-ledger.py -- fetch the newest log archive that holds a
sign-in gateway's record of removals, for a host rebuild.

The gateway keeps its record of removals (passkeys, cards, authenticators,
roles, list memberships) in the ledger/ of its restore guard, a volume the
backups leave out. The log export copies that directory off the box every
hour with the logs (docs/09, "The gateway after a restore"). After a host
rebuild, restore.sh puts the newest copy back before the gateway starts on
the restored database, so that the removals made since the backup are made
again.

This lists <s3-uri>/<host>/<year>/logs-<host>-<stamp>.tar.zst, newest first,
downloads each in turn, and keeps the first that holds a ledger
(files/var/lib/docker/volumes/<volume>_guard/_data/ledger/revocations.jsonl).
The archive is written unchanged to --out; pass it to restore.sh with
--gateway-ledger. Nothing is printed from inside the archive: each ledger
line is sealed with the gateway's DATA_ENCRYPTION_KEY, and the gateway
refuses a line it did not seal.

The box's own log-export credentials can only write, so this runs on the
laptop with credentials that can read the log bucket (the owner's AWS
profile: AWS_PROFILE, or the usual environment variables).

    python3 scaffold/scripts/server/fetch-gateway-ledger.py \\
        --s3-uri s3://myorg-vps-logs/prod-host1 --host prod-host1 --out ledger.tar.zst

--s3-uri is the inventory's log_export_s3_uri, and --host the old box's
short host name (vps_hostname, or its inventory name). --max-archives limits
how far back it looks (default 96, four days of hourly archives); the
gateway writes a checkpoint to its ledger every hour, so the newest archive
normally holds one.
"""
import argparse
import datetime
import os
import re
import shutil
import subprocess
import sys
import tempfile

LEDGER = re.compile(r"^(\./)?files/var/lib/docker/volumes/[^/]+_guard/_data/ledger/revocations\.jsonl$")


def archive_members(path):
    out = subprocess.run(["tar", "-tf", path], capture_output=True, text=True, check=False)
    if out.returncode != 0:
        raise RuntimeError(f"tar could not list {path}: {out.stderr.strip()}")
    return out.stdout.splitlines()


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--s3-uri", required=True, help="the log bucket and prefix (log_export_s3_uri)")
    ap.add_argument("--host", required=True, help="the old box's short host name")
    ap.add_argument("--out", required=True, help="where to write the archive")
    ap.add_argument("--max-archives", type=int, default=96)
    args = ap.parse_args(argv)

    m = re.fullmatch(r"s3://([^/]+)/?(.*)", args.s3_uri)
    if not m:
        sys.exit("fetch-gateway-ledger: --s3-uri must look like s3://bucket[/prefix]")
    bucket, prefix = m.group(1), m.group(2).strip("/")
    if not re.fullmatch(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?", args.host):
        sys.exit("fetch-gateway-ledger: --host must be a plain host name")
    try:
        import boto3
    except ImportError:
        sys.exit("fetch-gateway-ledger: needs boto3 (python3 -m pip install boto3)")
    s3 = boto3.client("s3")

    base = f"{prefix}/{args.host}/" if prefix else f"{args.host}/"
    year = datetime.datetime.now(datetime.timezone.utc).year
    keys = []
    for y in (year, year - 1):
        pages = s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=f"{base}{y}/logs-{args.host}-")
        for page in pages:
            keys += [o["Key"] for o in page.get("Contents", []) if o["Key"].endswith(".tar.zst")]
    if not keys:
        sys.exit(f"fetch-gateway-ledger: no log archives under s3://{bucket}/{base}; check --s3-uri and --host")
    # logs-<host>-<YYYYmmddTHHMMSSZ>.tar.zst: the name sorts by time.
    keys.sort(key=lambda k: k.rsplit("/", 1)[-1], reverse=True)

    work = tempfile.mkdtemp(prefix="gateway-ledger-")
    try:
        for n, key in enumerate(keys[: args.max_archives], 1):
            local = os.path.join(work, "a.tar.zst")
            s3.download_file(bucket, key, local)
            found = [mm for mm in archive_members(local) if LEDGER.match(mm)]
            if found:
                shutil.copyfile(local, args.out)
                os.chmod(args.out, 0o600)
                vols = sorted({re.search(r"volumes/([^/]+)/_data", f).group(1) for f in found})
                print(f"fetch-gateway-ledger: s3://{bucket}/{key} holds the ledger of {', '.join(vols)}"
                      f" (the newest of {len(keys)} archives with one, after {n} looked at); written to {args.out}")
                return 0
        sys.exit(f"fetch-gateway-ledger: none of the newest {min(len(keys), args.max_archives)} archives holds a gateway ledger."
                 " Check that log_export_extra_paths names the guard's ledger/, or raise --max-archives.")
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
