# 17 — Credential rotation

Status (2026-12-06): phase 1 is built. It rotates the secrets the servers make
for themselves (class A): random shared secrets, ntfy passwords and tokens,
restic passwords and Postgres passwords. AWS keys (phase 2) and the gateway's
keys, which wait for its `-check-config` wiring, are not rotated yet. No
server has run a rotation; each server's first run waits for the owner's word.

## The command

Run it from the server repository, on the laptop that holds your age key and
your commit-signing key:

```bash
bash scripts/rotate.sh                     # finish anything left part-way, then rotate what is due
bash scripts/rotate.sh <name>              # rotate one credential now
bash scripts/rotate.sh --suspect <name>    # the same, recorded as a suspected exposure
bash scripts/rotate.sh --all               # rotate every automatic credential
bash scripts/rotate.sh --list              # show the catalogue and what is due
```

For each credential the command generates a new value, brings it into effect
beside the old one where the method allows, writes it into every settings
file that carries it, makes one signed commit, and pushes it with `[skip ci]`
so that no Actions minutes are spent. It then starts the deploy on the server
itself, verifies the new value there, retires the old one, records the date
in `rotation.yaml` and sends one ntfy message for the run.

On a server in restricted mode the command connects as `admin`, which is what
its inventory names. If your SSH alias for the server differs from the
inventory's connection, pass it with `--ssh <alias>`.

The server sends a reminder on the second of each month when anything in the
catalogue is due. Nothing is sent when nothing is due.

## When to rotate

Most credentials rotate only on suspicion, when someone who could read them
leaves, or when a server is handed over (NIST SP 800-63B, docs/13 "Keys"). A
few harmless ones rotate quarterly, so that the command has been exercised
before the night it is needed. If you suspect a key or a laptop has been
exposed, run `--suspect` for the credentials it could reach, or `--all`.

## The catalogue

`rotation.yaml`, at the root of the server repository, lists each credential
by name, place and date. It never holds a value. An entry looks like this:

```yaml
credentials:
  - name: pstonn-proxy-secret
    class: A
    method: shared-secret
    cadence: quarterly
    last_rotated: never
    values:
      - secrets/.env.sops PSTONN_PROXY_SECRET
      - secrets/apps/pstonn/.env.sops PROXY_SECRET
    verify:
      - container caddy PSTONN_PROXY_SECRET
      - container pstonn PROXY_SECRET
```

| Field | Meaning |
|---|---|
| `name` | Lower case, digits and hyphens; the name you pass to the command. |
| `class` | A when the servers can make the value themselves, B when a provider's API can replace it, C when a person must act. Only class A is rotated in phase 1; B and C entries may be listed for the record. |
| `method` | How the value is changed, from the table below. |
| `cadence` | `quarterly`, a number of days such as `90d`, or `suspicion` for never on a schedule. |
| `last_rotated` | A date, or `never`. The command updates it. |
| `values` | Each settings file and key that holds the value. They all change in one commit. |
| `verify` | `container <service> <KEY>`: the running container must hold the new value. |
| `params` | The method's settings, from the table below. |
| `automatic` | `false` keeps an entry out of every run, for a key whose change cannot be undone. |

The settings files may be `secrets/.env.sops`, an app's
`secrets/apps/<app>/.env.sops`, a backup service's
`secrets/backup/services/<service>.env.sops` or
`secrets/backup/config.env.sops`. The site play's host variables are refused,
because they take effect only through a site play.

| Method | Params | Before the commit | After the deploy | Retired |
|---|---|---|---|---|
| `shared-secret` | `bytes` (default 32) | nothing | the `verify` checks | the old value stops working at the deploy |
| `restic-password` | `service`, `retire_after_backup` (default true) | `restic key add`, so both passwords open the repository | the rendered `/etc/restic` file holds the new password, and it opens the repository | `restic key remove` of the old key, once a backup has succeeded with the new password |
| `ntfy-password` | `user`, `service` (default `ntfy`) | nothing | `ntfy user change-pass`, then ntfy signs the user in | the old password stops working at the change |
| `ntfy-token` | `user`, `service` (default `ntfy`) | ntfy mints a second token for the user | the `verify` checks, and ntfy accepts the new token | the old token is revoked |
| `postgres-password` | `app`, `service`, `role`, `database` | nothing | the database accepts the new password over its network address | the deploy hook replaced it |

A restic password protects only the repository's master key, so rotating it
does not lock out anyone who once read that key from a box. After a real
compromise the remedy is a new repository, which is outside this command.

## Before a server's first rotation

1. Bump the scaffold to a commit that carries this command and let the server
   deploy it, because the server's half runs from the deployed scaffold.
2. Write `rotation.yaml` with the credentials you want rotated, commit it
   signed and push it.
3. For a Postgres password, add one line to the app's `deploy.sh`, after its
   database is up:

   ```bash
   bash scaffold/docker/pg-password-sync.sh planka-db planka planka
   ```

   The hook reads the password that compose will give the database service
   and, when the role does not already accept it, sets it with `ALTER ROLE`
   over the container's local socket. The statement carries a SCRAM-SHA-256
   verifier, never the password. The command refuses a Postgres rotation
   until the hook is in place. A change to a hook turns off the automatic
   rollback for that one deploy, so add the hook in a commit of its own.

4. Run `bash scripts/rotate.sh --list` and check that what is due is what you
   expect.

## If the command stops

Each stop says what is and is not in effect, and the same message reaches
ntfy. Running the command again carries on from where it stopped, because
every step is decided by what it can see: the settings files, git and the
server. The new and old values are kept meanwhile, encrypted to your key and
the recovery key, under `.git/rotation-pending/`.

- If the connection dropped or the push failed, run the command again.
- If the restic old key is waiting for a backup, run the command again after
  the next hourly backup.
- If the server rolled the deploy back, the old value is in use again and the
  new one is held in main. Find out why the probes failed. To give up the
  rotation, revert the commit signed, push it, let the server deploy it, then
  run `bash scripts/rotate.sh --abandon <name>`. For restic and ntfy tokens,
  `--abandon` also removes the new key or token that was never used.
- If the command says a value was changed outside the rotation, someone has
  edited the settings file since the rotation began. Check the change, then
  run `--abandon` if it was deliberate.
- If the server has not deployed main, the command will not start. Let the
  deploy finish, or find out why it failed, first.

## What the command will not do

- It never rotates the site play's host variables, the recovery set, the
  gateway's keys, AWS keys, provider tokens or anything marked
  `automatic: false`. p.stonn's `DATA_ENCRYPTION_KEY` belongs in that last
  group.
- It never removes the last valid credential. An old value is retired only
  after the new one has been seen working on the server, restic refuses to
  remove the key in use or the only key, and an ntfy token is revoked only
  once the new token signs in.
- It never prints a value, writes one to disk in plaintext or puts one in an
  argument list, where the server's audit log would record it (docs/16). Values
  reach sops (`sops set --value-stdin`), ssh and the server on stdin, and the
  server reports back a salted digest, never the value. One exception is
  inherent: `sops` itself, like any editor of an encrypted file, holds the
  plaintext in its own memory.
- It never runs a site play, and never deploys anything but main.

## How the deploy and the rollback treat a rotation

The command starts the deploy with `systemctl start --no-block
auto-deploy.service`, so a dropped connection cannot stop it part-way, and
then watches the live commit. A commit that changes only settings is rolled
back automatically when its probes fail (docs/15 §4). The automatic rollback
runs the previous release's deploy hooks before its containers return, as
`--rollback` always has, so the Postgres hook puts the old password back with
the old settings.

## Worked example: a canary server

The canary server deploys from the release tree in the default access mode. Its
catalogue for the first runs:

```yaml
credentials:
  - name: ntfy-deploy-password
    class: A
    method: ntfy-password
    cadence: quarterly
    last_rotated: never
    params: {user: deploy-trigger}
    values:
      - secrets/apps/ntfy/.env.sops NTFY_DEPLOY_PASSWORD
  - name: ntfy-admin-password
    class: A
    method: ntfy-password
    cadence: quarterly
    last_rotated: never
    params: {user: admin}
    values:
      - secrets/apps/ntfy/.env.sops NTFY_ADMIN_PASSWORD
  - name: restic-env-files
    class: A
    method: restic-password
    cadence: suspicion
    last_rotated: never
    params: {service: env-files}
    values:
      - secrets/backup/services/env-files.env.sops RESTIC_PASSWORD
  - name: pstonn-proxy-secret
    class: A
    method: shared-secret
    cadence: suspicion
    last_rotated: never
    values:
      - secrets/.env.sops PSTONN_PROXY_SECRET
      - secrets/apps/pstonn/.env.sops PROXY_SECRET
    verify:
      - container caddy PSTONN_PROXY_SECRET
      - container pstonn PROXY_SECRET
  - name: pstonn-data-key
    class: A
    method: shared-secret
    cadence: suspicion
    last_rotated: never
    automatic: false
    note: Stored council sessions are sealed with it; a change cannot be undone.
    values:
      - secrets/apps/pstonn/.env.sops DATA_ENCRYPTION_KEY
```

The proxy secret gives p.stonn a few seconds of refused requests while Caddy
and p.stonn recreate, so run it at a quiet hour.

## Files

| File | Role |
|---|---|
| `scripts/server/rotate.sh`, `rotate.py` | The command; the server repo's `scripts/rotate.sh` is its shim. |
| `scripts/host/rotate-box.sh` | The server's half, run as root from the deployed release over SSH. |
| `docker/pg-password-sync.sh` | The Postgres deploy hook. |
| `ansible/roles/notify/files/vps-rotation-due` | The monthly reminder. |
| `docker/tests/test-rotate.sh` | Tests against a fake server, with stand-in and real sops. |
