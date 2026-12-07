# The gateway after a restore

A backup of the sign-in gateway holds whatever had not yet been revoked when
it was taken. Since vps-scaffold-auth 0fb9a4c (#191), the gateway detects a
restore of its database, signs everyone out, cancels every code and open
invitation, and repeats the removals it has recorded since the backup. This
page sets out what the platform does for it, and what a server needs.

The gateway's README ("Backups and restores") describes the detection itself.
In short, the gateway keeps a generation in its database and in a second
volume, the restore guard, which the backups leave out. A database behind the
guard, or one carrying another guard's lineage, is treated as restored. The
guard also holds the ledger, the gateway's record of removals, each line
sealed with `DATA_ENCRYPTION_KEY`.

## The guard volume

The gateway's service sets `RESTORE_GUARD_DIR=/guard` and mounts a named
volume there, in the same change as `read_only: true`:

```yaml
services:
  auth:
    environment:
      - RESTORE_GUARD_DIR=/guard
    volumes:
      - auth_data:/data
      - auth_guard:/guard
    read_only: true

volumes:
  auth_data:
  auth_guard:
```

A second gateway follows the same pattern with its own names, for example
`auth_markbot_guard:/guard` under the service `auth-markbot`.

The renderer refuses a compose file that sets `RESTORE_GUARD_DIR` without
that volume (`docker/check-restore-guard.py`). The volume must be named, must
end in `_guard`, must be writable and must be declared in the same file, and
the service must run with `read_only: true`. A tmpfs, an anonymous volume or
a bind mount at the guard is refused, and so is `RESTORE_GUARD_DIR` set in
the app's secrets. Without these rules, every recreate would empty the guard,
and every deploy would look like a rebuild and sign everyone out. The
gateway's own `-check-config` refuses a guard directory that is not a mount
point, and the pre-deploy check runs it once the server labels the gateway
with `vps-scaffold.deploy.precheck: "-check-config"`.

## Backups

`backup.sh` never backs up a Docker volume named `*_guard`. It leaves it out
whether a service's `BACKUP_PATHS` names the guard, a path inside it, or a
directory above it, and a service whose every path lies inside a guard fails.
`check-backup-coverage.py` lists a guard as "never backed up".

The gateway's data volume is backed up as before. On a server where the
database is restored on its own, the restore must also delete `auth.db-wal`
and `auth.db-shm`, and `restore.sh` does this.

## The ledger leaves with the logs

The log export ships `/var/lib/docker/volumes/deploy_auth_guard/_data/ledger`
every hour (`log_export_extra_paths`). Only `ledger/` leaves the box:
`log-export.sh` never ships a guard's `generation` file, even when a setting
names the whole volume. A second gateway's ledger is added to
`log_export_extra_paths` in the server's inventory, with the four default
entries kept.

## Restoring on the same host

`sudo /opt/backup/restore.sh --service auth` handles the gateway by itself.
When a service's backup paths lie in the data volume of a compose service
that sets `RESTORE_GUARD_DIR`, it holds the deploy lock and then works
through these steps:

1. It stops the gateway, and deletes the database's `-wal`, `-shm` and
   `-journal` files.
2. It restores the files.
3. It runs `docker compose run --rm --no-deps auth -after-restore`.
4. It starts the gateway with `docker compose up -d auth`.
5. Once the gateway is healthy, it runs `-check-revocations`, which must pass.

The gateway then signs everyone out, repeats the removals made since the
backup from the ledger in its guard, and emails the administrators.

The scratch restore never does any of this. `restore-drill.sh` restores into
a scratch directory, or into a database of another name with `--no-files`,
and `restore.sh` runs the gateway's steps only when it restores the live
files.

If `-after-restore` fails, the gateway is left stopped, and `restore.sh`
prints the two commands that finish the job. A gateway image older than
0fb9a4c cannot run `-after-restore`. For one, `restore.sh` says so and starts
it, and an administrator signs everyone out from the admin pages.

## Rebuilding a host

On a rebuilt host the guard starts empty, and the ledger in it is gone. The
newest copy is in the log bucket, which the box's own credentials can only
write to. With credentials that can read the bucket, fetch it on the laptop:

```bash
python3 scaffold/scripts/server/fetch-gateway-ledger.py \
  --s3-uri s3://myorg-vps-logs/prod-host1 --host prod-host1 --out ledger.tar.zst
scripts/restore.sh --real --gateway-ledger ledger.tar.zst <new-ip>
```

`fetch-gateway-ledger.py` keeps the newest archive that holds a ledger.
`restore.sh` reads only the ledger from it, copies it to the box, and passes
it to the data restore. Once the backup is restored, and before
`-after-restore`, the copy replaces `ledger/revocations.jsonl` in the guard.
The copy is installed with owner 65532 and mode 0600, in a directory with
mode 0700. It is never merged with the ledger the fresh gateway wrote, and
the guard's `generation` file is never restored. The gateway then repeats the
removals the copy holds and tells the administrators how far the copy
reached.

A real rebuild of a server whose gateway has a guard stops before the data
restore until `--gateway-ledger` or `--no-gateway-ledger` is given. Without
the ledger, the gateway asks its administrators to repeat every removal made
since the backup.

If `DATA_ENCRYPTION_KEY` was rotated after the copy was sealed, the gateway
cannot open its lines, and `-check-revocations` reports lines that cannot be
read. In that case, set `DATA_ENCRYPTION_KEY_PREVIOUS` to the earlier key in
the gateway's settings, deploy, and run the restore again. The gateway seals
its ledger again under the new key at the first start after a rotation, so
only a copy taken within the hour before a rotation is affected.

## The drill

Stage 9 of the drill programme (`scripts/drillbox/drill-rebuild.sh --stages
provision,revoked-credentials --gateway-image IMAGE`) runs the whole cycle on
a disposable drill box with the real gateway image and the scaffold's own
scripts. It sets up an administrator's authenticator, backs up, and then
removes the authenticator. It runs the scratch restore, which must leave the
gateway alone, then the same-host restore, then the log export, and then a
rebuild with the exported ledger. After each restore, `-check-revocations`
must pass, and the stage's report gives how far the ledger reaches.

## The guard contract (dormant)

The gateway's catalogue, `deploy/auth.caddy`, now declares on its first line
the version of its guard snippets (`# guard-contract: N`). When a server's
`apps/auth/auth.caddy` carries that line, the renderer writes `@contract N`
into each gateway's app-roles manifest, and server CI runs the pinned image's
`-check-guards` on the catalogue (`check-guard-contract.sh`). Neither does
anything until a server copies a catalogue with the marker. A server must not
do so before version 2 of the contract, which adds the ML-DSA strips, is
released with a gateway pin that knows it.
