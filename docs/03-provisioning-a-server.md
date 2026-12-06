# Provisioning a Server

A full walkthrough from creating a VPS to a hardened, Docker-ready server.

## Before you start: `scripts/setup.sh`

Your server repo ships `scripts/setup.sh`, a checklist of everything the
provisioning needs, in order. It changes nothing on its own. Each run reports
the steps that are done and gives the exact next action for the first one
that is not. Steps that need an account, a purchase, a passphrase or a
decision are marked for a person; an assistant working through the list
stops at those and asks.

```bash
bash scripts/setup.sh            # the checklist; exits 0 when everything is in place
bash scripts/setup.sh signing    # SSH commit signing for this repo (you type a passphrase)
```

The order is deliberate. Commit signing comes first, because every commit to
the server repo should be signed and the server can be told to refuse one
that is not. The encryption keys come next, because every secret is
encrypted as it is written. The data class comes before the VPS is bought,
because it decides where the VPS may be hosted (Step 1).

## Fast path — `scripts/provision.sh`

Once the checklist passes, `scripts/provision.sh` chains every step below —
bootstrap → hardening → AWS → secrets to the server's key → deploy key and
clone → backups → deploy → alerting → recovery set → strict verify — into one
idempotent command:

```bash
scripts/provision.sh --dry-run <host>    # preview every stage and list every failed gate
scripts/provision.sh <host>              # <host> = your inventory alias
```

The preflight checks everything at once and lists every gate that fails, and
`--dry-run` carries on past them to preview each stage. A dry run still reads
the box over SSH where it can, so that its plan matches the box.

The run prompts for the root credential on the first bootstrap only, and only
if the provider gave a root password. It stops twice for a person, and a
re-run of the same command carries on from there:

- After bootstrap it puts the server's age key into `.sops.yaml`,
  re-encrypts every file under `secrets/` to it and commits. The server can
  decrypt nothing until that commit is on `main`, so the run stops until you
  have pushed it (or merged it, if `main` is protected).
- It makes a read-only deploy key on the server and stops until the key is
  registered on the GitHub repository. It prints the key and a `gh` command
  that registers it.

No plaintext secret is copied to the server: the box renders its own `.env`
files from `secrets/` at every deploy. Wire the AWS buckets in the same pass
with `--aws-backup-bucket/--aws-backup-user` and
`--aws-logs-bucket/--aws-logs-user` (needs an AWS administrator profile via
`--aws-profile`). DNS must point at the server before the run: the preflight
resolves every site host in `.generated/caddy/route-access.tsv` and refuses
one that answers with any other address. `--skip-dns-check` is for a
migration whose DNS still points at the old server.

`provision.sh` assumes the default access model and a checkout at
`/opt/deploy`: it connects as the inventory's `ansible_user` and runs `sudo`,
`docker` and `./deploy` through that account. Provision a new server in
default mode, and switch to restricted mode as the last step (Step 14), once
the box serves.

The manual step-by-step below is the reference — what `provision.sh` runs in
order, and the fallback when a stage needs hand-holding. Every command is run
from the server repo root, where `ansible.cfg` applies the transport settings
for a slow or lossy link.

## Step 1 — Create a VPS

Decide first what the server will hold, because that decides where it may be
hosted, and neither the region nor the disk can be changed once the VPS
exists. Record the decision in the inventory as `provision_data_class`:

| `provision_data_class` | The server holds | Hosting |
|---|---|---|
| `public` | nothing about identifiable people | any region |
| `personal` | names, email addresses, rosters and the like | any region the organisation's privacy obligations allow; record it in `compliance/hosting-jurisdiction-record.md` |
| `health` | identifiable health information | an Australian region, with the disk encrypted at rest; record both in `compliance/hosting-jurisdiction-record.md` before provisioning |

Under `health`, administrators also sign in with a second factor (TOTP, on by
default in the gateway). `provision.sh` refuses `health` without the hosting
record. The record and the rest of the evidence pack are copied from
[templates/](templates/).

At your hosting provider:

1. Choose **Ubuntu 24.04 LTS**.
2. Choose the region the table above allows. If the data class is `health`,
   choose a provider and plan whose disk is encrypted at rest, and keep the
   provider's statement of it for the hosting record.
3. Choose the size from the apps the server will run. The scaffold itself
   runs in 1 GB of memory, and markbot serves its apps on 955 MB. A server
   with several database-backed apps needs more: prod-rch-vps runs on 2 GB.
4. **Paste your SSH public key** when prompted — this is how you'll connect:
   ```bash
   cat ~/.ssh/id_ed25519.pub
   # Copy the output and paste into the provider's SSH key field
   ```
5. Note the server's IP address once it's created, and point an A record for
   the domain and each site host at it. Leave the records unproxied (no CDN
   or "orange cloud"), and add no AAAA record unless it holds the server's own
   IPv6 address: Caddy requests a certificate for every site when it starts.

Test that you can connect as root:

```bash
ssh root@YOUR_SERVER_IP

# If you see a shell prompt, you're in. Type `exit` to return.
```

> If you can't connect, check the provider's firewall/security group settings.
> Port 22 must be open.

## Step 2 — Create an inventory file

In your server repo, create the inventory from the example:

```bash
cp ansible/hosts.example ansible/hosts
```

`myserver` is just an example alias. Rename it if you like, but use the same
alias consistently in your inventory file, `~/.ssh/config`, and SSH commands.

Edit it:

```ini
[servers]
myserver ansible_host=YOUR_SERVER_IP provision_data_class=personal

[servers:vars]
ansible_user=deploy
ansible_ssh_private_key_file=~/.ssh/id_ed25519
ansible_python_interpreter=/usr/bin/python3
```

`ansible/hosts` is gitignored. On a server that keeps its secrets in SOPS
([13-secrets.md](13-secrets.md)) the inventory is also stored encrypted in
`secrets/recovery.sops`, which is what a rebuild reads it back from.

## Step 3 — Install Ansible dependencies

If you haven't already:

```bash
ansible-galaxy collection install -r scaffold/ansible/requirements.yml
```

## Step 4 — Run the bootstrap playbook (once, as root)

This creates the `deploy` and `admin` users and installs base packages.
Connects as root.

```bash
ansible-playbook -i ansible/hosts scaffold/ansible/bootstrap.yml
```

Expected output: a series of green `ok` and yellow `changed` lines. No red
`failed` lines.

> **If your provider gave you a root password instead of SSH key access:**
> ```bash
> ansible-playbook -i ansible/hosts scaffold/ansible/bootstrap.yml --ask-pass
> ```
> You'll be prompted for the root password.

**What this does:**
- Updates all packages
- Installs common tools (curl, git, fail2ban, etc.)
- Creates the `deploy` user and the `admin` break-glass user
- Copies your SSH public key into each account's `authorized_keys`
- Grants `deploy` passwordless sudo (default mode) and `admin` full sudo
- Creates the server's age key and prints its public half (also kept in
  `/etc/vps-scaffold/age/key.pub`)

## Step 5 — Verify deploy user access

Before locking down SSH, confirm you can connect as the deploy user:

```bash
ssh deploy@YOUR_SERVER_IP
# or, if you set up ~/.ssh/config:
ssh myserver
```

You should get a shell prompt. Test that sudo works:

```bash
sudo whoami
# should output: root
```

If this works, exit and continue. **Do not proceed to step 6 if this fails**
— you'll lock yourself out.

```bash
exit
```

## Step 6 — Run the first-run site playbook (as deploy user)

This applies SSH hardening, OS hardening, installs Docker, configures the
firewall, and enables the slower first-run/compliance tasks.

```bash
ansible-playbook -i ansible/hosts scaffold/ansible/site-first-run.yml
```

Use the quick path for routine updates later:

```bash
ansible-playbook -i ansible/hosts scaffold/ansible/site-quick.yml
```

**What this does:**
- Hardens SSH (disables root login, password auth, restricts to deploy and admin)
- Applies OS-level kernel hardening (dev-sec.io)
- Installs Docker CE and the compose plugin
- Adds `deploy` to the `docker` group (default mode)
- Configures UFW: allow 22, 80, 443 (TCP); 443 (UDP for HTTP/3)

## Step 7 — Verify the result

```bash
# SSH still works
ssh myserver

# Root login is now blocked:
ssh root@YOUR_SERVER_IP  # should be refused

# Docker is installed
docker --version
docker compose version

# Firewall is active
sudo ufw status
```

## Re-running and updating

The quick site playbook is safe to re-run at any time. Changes to roles or
variables will be applied on the next run:

```bash
ansible-playbook -i ansible/hosts scaffold/ansible/site-quick.yml
```

To re-run the heavier first-run/compliance pass:

```bash
ansible-playbook -i ansible/hosts scaffold/ansible/site-first-run.yml
```

To apply only specific roles:

```bash
# Only Docker-related tasks
ansible-playbook -i ansible/hosts scaffold/ansible/site-quick.yml --tags docker

# Only hardening tasks
ansible-playbook -i ansible/hosts scaffold/ansible/site-quick.yml --tags hardening
```

## Step 8 — Encrypt the secrets to the server, then clone

The server keeps its secrets in SOPS ([13-secrets.md](13-secrets.md)): the
box renders its own `.env` files from `secrets/` at every deploy, so nothing
is copied to it. Bootstrap (Step 4) created the server's age key. Put its
public half on the secrets rule in `.sops.yaml`, beside the owner and
recovery keys, then re-encrypt every file under `secrets/` except
`recovery.sops` and commit signed:

```bash
ssh myserver 'sudo cat /etc/vps-scaffold/age/key.pub'
$EDITOR .sops.yaml
find secrets -name '*.sops' ! -name recovery.sops -exec sops updatekeys -y {} \;
git add .sops.yaml secrets && git commit -m "secrets: encrypt to the server's key"
git push origin HEAD:main
```

The first deploy needs at least `secrets/.env.sops` with `DOMAIN`
(`printf '%s' example.org | bash scripts/set-app-secret.sh --root DOMAIN`).
Do not edit `.env` on the box: the next deploy overwrites it.

The site play creates `/opt/deploy` but does not clone into it. The box
clones the private server repo with a read-only deploy key, made on the box
at `/home/deploy/.ssh/github-deploy` (the path the release tree later copies,
`deploy_release_key_source`):

```bash
ssh myserver 'ssh-keygen -t ed25519 -N "" -C "myserver read-only" -f ~/.ssh/github-deploy'
ssh myserver 'printf "Host github.com\n  IdentityFile ~/.ssh/github-deploy\n  IdentitiesOnly yes\n" >> ~/.ssh/config'
ssh myserver 'cat ~/.ssh/github-deploy.pub' | gh repo deploy-key add - --repo yourorg/server-myserver --title "myserver read-only"
ssh myserver 'git clone --recurse-submodules git@github.com:yourorg/server-myserver.git /opt/deploy'
```

Without `gh`, add the key under the repository's **Settings, Deploy keys**
and leave "Allow write access" unticked. GitHub's host key is pinned in the
scaffold at `ansible/roles/deploy-user/files/github_known_hosts`; add its line
to the box's `~/.ssh/known_hosts` rather than accepting the key on first use.

## Step 9 — Backups and off-host logs

Both need an AWS account with an administrator profile on the laptop
(`aws configure --profile <name>`). For Australian data, use the Sydney
region, `ap-southeast-2`, which is the scripts' default. The AWS resources
are created from your laptop:

```bash
pip install boto3
# Backup bucket + scoped IAM user; the key goes into secrets/backup/config.env.sops
python3 scripts/aws-backup-setup.py --profile my-aws-admin --bucket myserver-backups --iam-user myserver-backup
# Object-locked log bucket + WRITE-ONLY IAM user; the key goes into ansible/hosts
python3 scripts/aws-logs-setup.py --profile my-aws-admin --bucket myserver-logs --iam-user myserver-log-writer
```

Neither script prints a secret. The backup key is written straight into the
encrypted restic settings, and the log-export key into the inventory, which
is then sealed into `secrets/recovery.sops`. Each database has its own
restic repository and password in `secrets/backup/services/<name>.env.sops`;
generate the password without seeing it:

```bash
openssl rand -base64 33 | bash scripts/set-app-secret.sh --backup <name> RESTIC_PASSWORD
```

Commit `secrets/` signed and push; the deploy installs the set into
`/etc/restic`. The site play installs restic, the backup scripts and the
units on any server whose repo carries `secrets/backup/config.env.sops`, so
run it and then deploy:

```bash
ansible-playbook -i ansible/hosts scaffold/ansible/site-quick.yml
ssh myserver ./deploy
```

A server without off-host logs sets `log_export_accept_none=true`. The
compliance pack must then record the gap, because the logs on the box are the
only record of what happened on it.

## Step 10 — Alerting and availability

The bundled ntfy server receives the box's alerts. `provision.sh` mints its
publish token in the container and writes it into the inventory as
`notify_ntfy_token`, beside `notify_ntfy_url=http://127.0.0.1:8080/alerts`,
without showing it. By hand, mint it with
`ssh myserver 'sudo docker exec deploy-ntfy-1 ntfy token add admin'` and put
it on the host line.

Every other alert comes from the box, so a dead box is silent without a
dead-man's switch: a heartbeat the box sends every few minutes to a monitor
elsewhere, which alarms when the heartbeats stop. Use a hosted monitor: a
check at healthchecks.io (the free tier is enough) with a period of 5 minutes
and a grace of 15, alerting by email or phone, never through this server's
ntfy. Put its ping URL in the inventory as `notify_deadman_url`. A monitor
on a home or office line pages a false outage whenever that line drops, and
the smoke test warns when the URL is an IP address. Then apply:

```bash
ansible-playbook -i ansible/hosts scaffold/ansible/site-quick.yml
```

## Step 11 — Auth tier (if any app needs a login wall)

Uncomment the `apps/auth` include, write the gateway's settings into
`secrets/apps/auth/.env.sops` with `set-app-secret.sh` (keep
`TOTP_ENABLED=true` — admins get email-OTP **plus** TOTP), and guard routes
by app role with `import role "<app>" "<role>" <upstream>`. See
[07-auth.md](07-auth.md).

The gateway sends sign-in codes by email, and nobody, the first
administrator included, can sign in without it. With Amazon SES,
`scripts/aws-ses-setup.py` verifies the domain, makes SMTP credentials and
writes the email settings into the gateway's encrypted settings without
showing them. It reads the ntfy token for bounce alerts from stdin, never
from the command line:

```bash
ssh myserver 'sudo docker exec deploy-ntfy-1 ntfy token add admin' | grep -o 'tk_[A-Za-z0-9]*' \
  | python3 scripts/aws-ses-setup.py --profile my-aws-admin --domain example.org \
      --ntfy-url https://ntfy.example.org/alerts --ntfy-token-stdin
```

The bounce alerts are posted from AWS, so `--ntfy-url` must be reachable from
the internet (ntfy with `ntfy.caddy` enabled, or a hosted ntfy topic). Add
the DNS records the script prints. A new SES account sends only to verified
addresses (the "sandbox"); the script reports whether the account has
production access, and if it has not, request it in the SES console under
**Account dashboard, Request production access** before anyone else needs to
sign in.

## Step 12 — Recovery set (after any secret change)

The box is not "set-and-forget" until a total loss is survivable. Everything
NOT in git in plain form — `ansible/hosts`, the server `.env`, every
`apps/*/.env`, and the restic **repository password** (without which the
offsite backups are undecryptable) — must survive the box.

On a server that keeps its secrets in SOPS ([13-secrets.md](13-secrets.md))
this step is a check, not a task: the env files are under `secrets/`, the
restic configuration under `secrets/backup/`, and the inventory in
`secrets/recovery.sops`, so the repository and the recovery key in the
password manager are the recovery set. Keep the inventory's copy current
with `bash scripts/setup.sh seal-inventory` after any change to
`ansible/hosts` (`provision.sh` does it at the end of a run), confirm the
recovery key is stored where it should be, and check that
`scripts/post-provision-smoke-test.sh` reports the set as held in SOPS; there
is no bundle to make, and the bundle script says so if run.

On a server that has not adopted SOPS, package the set into one encrypted
archive:

```bash
# Run ON the server, with sudo — the restic secrets in /etc/restic are
# root-only and a laptop/non-sudo bundle silently omits them. Preview first:
ssh myserver 'cd /opt/deploy && sudo DRY_RUN=1 scripts/make-recovery-bundle.sh'
ssh -t myserver 'cd /opt/deploy && sudo scripts/make-recovery-bundle.sh'  # -t: openssl needs a TTY to read your passphrase
scp myserver:'~/recovery-bundle-*.tar.gz.enc' .                          # pull it off the box
```

Then store the **bundle** and its **passphrase** in your password manager as
two separate entries (split across two places — losing either loses
everything), and keep the bundle somewhere that survives your laptop. A
success drops a `/opt/deploy/.recovery-bundle-last` marker; the `--strict`
smoke test (Step 13) reports the bundle **stale** whenever a captured secret is
newer than it — so **re-run this after any credential rotation.** Once the
server is in restricted mode (Step 14), run the bundle commands through the
admin alias instead, and copy the file from admin's home. The full rebuild
drill and RTO log are in [09-recovery.md](09-recovery.md).

## Step 13 — Evidence baseline

```bash
# Mode-aware end-to-end smoke test. --strict also fails on a missing/stale
# recovery set (Step 12) or an unconfigured alerting/log-export layer:
bash scripts/post-provision-smoke-test.sh myserver --require-backup --strict
# Full audit bundle (OpenSCAP L1+L2, docker-bench, compose audit, Trivy,
# Lynis, host captures with a control-tagged INDEX):
ansible-playbook -i ansible/hosts scaffold/ansible/audit-all.yml
# Fire the timers once, eyeball their output:
ssh myserver 'sudo systemctl start vuln-scan.service restore-drill.service log-export.service'
```

The smoke test reads the box, not the repository. Its "Auth" section applies
when `docker-compose.yml` includes `apps/auth/docker-compose.yml`: it finds
the running gateway container and reads `TOTP_ENABLED` from that container's
environment through `docker inspect`, so a second step for administrators
that is set in the repo but not deployed is reported as a failure
([07-auth.md](07-auth.md), "Admin two-factor"). No other value from the
container's environment is printed. On a server without the gateway the
section is a warning that the check does not apply.

Copy [templates/](templates/) into the server repo's `compliance/` directory
and fill them in — that pack plus the `reports/` bundle is what you hand a
reviewer (see [compliance-plan-vic-health.md](compliance-plan-vic-health.md)).

## Step 14 — Restricted access mode (last)

The `admin` break-glass account exists from bootstrap. Once the box serves and
you have verified `ssh admin@host 'sudo -n true && docker ps'`, follow the
runbook in [05-access-model.md](05-access-model.md): set
`deploy_restricted_mode=true` with `deploy_release_tree=true` and
`deploy_verify_signature=true` (the play refuses restricted mode without
them; read [15-release-tree.md](15-release-tree.md) first) and switch
`ansible_user=admin`. The release tree copies the deploy key from
`/home/deploy/.ssh/github-deploy` (Step 8) to root's configuration, so that
file must exist before the play runs. Restricted mode retires the register's
biggest exception.

From then on the deploy account can run only `./deploy`. Everything above
that used `sudo` or `docker compose` through the deploy alias is run through
the admin alias instead: the smoke test (pass the admin alias, so it detects
the mode from the account it connects as), the timers, the ntfy token, and
the recovery bundle on a server without SOPS. The site plays run as `admin`
from the inventory.

## Upgrading an existing instance

Renovate bumps the `scaffold` pointer in the server repo and the automatic
deploy ships the compose and Caddy parts; the host layer (roles, timers,
scripts) changes on a site play, which a release-tree server runs itself
each night unless an upgrade note needs a person; the "Host play due" alert
says when a person is needed. The runbook is
[12-applying-scaffold-updates.md](12-applying-scaffold-updates.md); the
**per-change operator actions** live in [../UPGRADING.md](../UPGRADING.md) —
read every entry newer than your current pointer before re-running the site
play.

---

Next: [04-server-repo.md](04-server-repo.md)
