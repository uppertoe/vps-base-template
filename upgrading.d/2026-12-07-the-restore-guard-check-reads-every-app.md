## 2026-12-07 — The restore guard check reads every app, and a restore of / stops the gateway

Auto-apply: yes

This follows the gateway's restore guard and closes the three gaps the final
review of that change named.

- With Docker present, `check-restore-guard.py` reads every enabled app's
  configuration from Docker Compose, so a `RESTORE_GUARD_DIR` set through an
  `extends` file or an `env_file` outside the app's directory is still
  checked. Without Docker, a mention in any file the app names, to any
  depth, needs Docker to check.
- The check refuses a guard mounted through `volume.subpath`, and a second
  service that mounts the guard volume writable.
- `/opt/backup/restore.sh` treats a `BACKUP_PATHS` of `/` as holding every
  volume, so a restore of it stops and marks the gateway as a restore of the
  gateway's own volume does.

**Operator actions.** None. A server whose render now needs Docker is one
that already uses the guard.
