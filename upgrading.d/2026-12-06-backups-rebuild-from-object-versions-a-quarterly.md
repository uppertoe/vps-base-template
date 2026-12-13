## 2026-12-06 — Backups: rebuild from object versions, a quarterly drill, and Object Lock

Auto-apply: yes

`restic-versions.py` rebuilds a restic repository as it stood at a chosen
time from the backup bucket's object versions, for the case where the
repository's current objects were pruned, deleted or overwritten. It copies
inside S3 into a new bucket or prefix, or into a local directory, and never
writes to the source. docs/09 ("Recovering from object versions") gives the
steps, which run from your laptop with an administrator profile.

The backup role installs it, with `python3-boto3`, and adds
`backup-version-drill.timer`. Once a quarter (the 10th of January, April,
July and October) the drill rebuilds each service's repository as it stood
eight days earlier into `/var/lib/backup-drill/scratch`, runs `restic check`
on the copy, restores its latest snapshot, and removes the copy. It only
reads from S3. The timer is off on a drill box, as the other backup timers
are, and `backup_version_drill_enabled: false` turns it off.

`aws-backup-setup.py` now gives the box's key `s3:ListBucketVersions` and
`s3:GetObjectVersion` on `backups/`, which the drill needs, and creates a new
bucket with Object Lock in GOVERNANCE mode for 90 days. CI now refuses a box
policy that could delete a version or change the bucket's versioning,
lifecycle or lock, and a noncurrent expiry other than 90 days.

Before the first drill on 10 January, re-run `aws-backup-setup.py` for each
existing bucket from your laptop, so the box's policy gains the two read
rights; until then the drill fails with AccessDenied and sends one alert.
Add `--lock-existing-bucket` to turn on Object Lock as well, after testing on
a scratch bucket (docs/09, "Object Lock on the backup bucket"); this cannot
be undone. The 90-day lock does not lengthen how long backup copies are kept,
so the fellows privacy policy's worst case is unchanged.
