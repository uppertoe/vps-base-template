## 2026-12-06 — Credential rotation: scripts/rotate.sh and a monthly reminder

Auto-apply: no — this change touches vps-deploy, one of the files that always ask a person before a server applies a change; run `sudo vps-host-apply --notes-done` once the scaffold bump has deployed

`bash scripts/rotate.sh` rotates the secrets a server makes for itself
(docs/credential-rotation.md): shared secrets, ntfy passwords and tokens, restic passwords and
Postgres passwords. It reads `rotation.yaml` at the root of the server
repository, which lists each credential by name, place and date and never a
value. A server without the file is unaffected. Run
`bash scripts/check-server-files.sh --fix` after bumping the pointer, which
writes the `scripts/rotate.sh` shim.

The site play adds `vps-rotation-due.timer` (notify role), which sends one
ntfy reminder on the second of each month when anything in the deployed
catalogue is due, and installs `python3-yaml` for it. Set
`notify_rotation_reminder_enabled: false` to leave it off.

`vps-deploy` now runs the previous release's deploy hooks during an automatic
rollback, as `--rollback` already did, so a hook that brings state into line
with the settings (the new `docker/pg-password-sync.sh`) puts the old state
back. The hooks of the two releases are always identical in that case, and
hooks are idempotent, so a server whose hooks follow that rule needs no
action.

An app with a Postgres database opts in to password rotation by adding
`bash scaffold/docker/pg-password-sync.sh <db-service> <role> <database>` to
its `deploy.sh`, in a commit of its own.

**Operator actions.** Once the scaffold bump has deployed, sign in as the administrator (on a restricted-mode server, the `-admin` SSH alias) and run `sudo vps-host-apply --notes-done`.
