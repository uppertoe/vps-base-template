# Upgrading an existing instance

Server repos pin this scaffold as a git submodule. Renovate bumps the pointer
and the automatic deploy ships the compose and Caddy parts of a change; the
host layer (roles, timers, scripts) changes only when an operator re-runs the
site play. The mechanics are always the same (docs/12); what varies is the
*operator actions* that accompany a given range of scaffold changes — that's
what this file records.

## How to upgrade

1. Note your current pointer date: `git -C scaffold log -1 --format=%cs`
2. Bump the pointer, unless Renovate already has. By hand:
   `git -C scaffold fetch && git -C scaffold checkout <commit>`, then
   `bash scaffold/scripts/server/check-server-files.sh --fix` and
   `bash scaffold/docker/render-caddy-routes.sh`, review `git status`, and
   commit `scaffold`, `scripts`, `.github`, `.gitignore`, `.generated` and
   any other file the check wrote (`git add -A`). CI fails on drift if the
   workflow callers or the rendered routes do not match the new commit
   (docs/14 "Bumping the pointer").
3. **Read every entry below dated after your old pointer** and collect the
   operator actions.
4. Re-run the site play (`site-quick.yml`, or `site-first-run.yml` when an
   entry says so), then the entry-specific actions. On a restricted-mode
   server the inventory connects as `admin`; the deploy account cannot run a
   site play.
5. Re-baseline evidence: `ansible-playbook -i ansible/hosts
   scaffold/ansible/audit-all.yml`, and acknowledge the expected AIDE delta
   (`sudo aide-rebaseline` records the diff to the journal first).

Entries are newest-first. Skipping several versions is fine — apply the union
of the actions, once.

Every entry carries one classification line under its heading.
`Auto-apply: yes` means a server may apply the entry's host changes by itself.
`Auto-apply: no — <the operator action>` means a person must act first, and
the text after the dash names the action. A server that applies its own host
layer (`vps-host-apply`, docs/12) reads these lines for every entry newer than
the scaffold it last applied, and stops with one alert when any says `no`.
CI refuses an entry without the line, and a pull request that changes the host
layer (`ansible/`) without adding an entry.

---
## 2026-12-07 — SSH key exchange pinned with a post-quantum hybrid first

Auto-apply: yes

`ssh_kex` is now set in `group_vars/all.yml` to the list devsec.hardening
11.0.0 already chooses for OpenSSH 8.5 and later, with
`sntrup761x25519-sha512@openssh.com` first, so the rendered `sshd_config` on
Ubuntu 24.04 is unchanged and sshd does not restart. Pinning it means a devsec
or CIS change can no longer drop or reorder the hybrid unnoticed. Where sshd
is OpenSSH 9.9 or later, the ssh-hardening role puts `mlkem768x25519-sha256`
in front. The live-state sshd check in the smoke test now fails unless the
running sshd offers a hybrid first, and the smoke test probes the public
HTTPS endpoint for X25519MLKEM768 from the laptop (docs/23). The probe needs
OpenSSL 3.5 or later (`brew install openssl@3`) or Go 1.25 or later on the
laptop; without either, it reports that nothing was checked.

## 2026-12-07 — zram swap on a cloud image without the extra kernel modules

Auto-apply: yes

The zram module is in `linux-modules-extra`, which Ubuntu's minimal cloud
images leave out. On a fresh Hetzner server on 2026-12-07 the zram swap unit
failed on a dependency, and the bootstrap stopped. The common role now checks
whether the kernel can load zram, installs `linux-image-extra-virtual` when it
cannot (which brings the extra modules for the current kernel and keeps them
for later ones), and starts the zram device only when the module loads. If it
still cannot load, the play says so and the device starts after the next
reboot, while the encrypted swap file carries swap. A server that already
runs zram is unchanged.

---
## 2026-12-07 — Each container logs to files of its own

Auto-apply: no — run the site play by hand, because the Docker role changes the daemon's configuration and restarts dockerd (docs/12)

Docker's default log driver changes from journald to `local`: each container
writes at most three files of 5 MB, compressed when rotated, so one app's
flood can rotate out only its own lines (docs/08, "Container logs"). The log
export ships each container's lines in a folder of its own, saved by the new
`vps-container-logs`, which the deploy wrapper also runs before it recreates
containers. The site play restarts dockerd; live-restore keeps the containers
running through it.

A container keeps the driver it was created with, so each container moves to
the new driver the next time it is recreated, by an image update or a deploy
that changes it. Until then its lines reach the export through the journal,
as before. To move every container at once, arrange a quiet moment with the
person responsible for the server, because it restarts every app. Afterwards,
`sudo docker inspect -f '{{.HostConfig.LogConfig.Type}}' <container>` shows
`local`, `sudo docker logs <container>` shows the app's lines, and
`journalctl` no longer shows container output; read container logs with
`docker logs` from then on.

---
## 2026-12-07 — A fresh server's bootstrap no longer bans its operator

Auto-apply: yes

The common role installed fail2ban before it wrote the SSH jail. apt starts
fail2ban as it installs it, and the stock jail reads the last ten minutes of
the journal when it starts, so the failed sign-ins from before the server had
its keys, which come from the operator's own address, banned the operator in
the middle of the bootstrap. Port 22 then refused the play. This stopped the
markbot rebuild drill on 2026-12-06 and a fresh build of the test server on
2026-12-07.

The role now writes the SSH jail before it installs any package. The jail
ignores loopback, the address the play connects from (read from
`SSH_CLIENT`; empty when the play runs on the box itself) and the new
`common_fail2ban_ignoreip` list. fail2ban 1.0.2 cannot be told to skip the
journal it reads at start, so ignoring the operator's address is what keeps
those earlier failures from banning them. The address is the play's own, so
a later play from another address replaces it. CI checks that the jail comes
before the package install (`scripts/check-scaffold-invariants.py`), and
Molecule reads the ignore list back.

---
## 2026-12-07 — The site play's dry run checks what is on the box

Auto-apply: yes

`vps-host-apply` runs `site-quick.yml` with `--check` before every real run.
In a dry run Ansible skips `command` and `shell` tasks, so a check that read
one of their results saw empty output: on markbot the web-flow key check
refused a correct key file, and the dry run stopped the apply. The read-only
probes behind such checks (the web-flow fingerprints, the crash record's
choice of region, the age public key, the swap devices, the PAM stack's shape
and a few others) now carry `check_mode: false`, so a dry run reads the real
host. The checks that read back what the play has just written (the crash
record's module options and `grub.cfg`, the trim manifest's checksum) are
skipped in a dry run, which writes nothing. A real run behaves exactly as
before. CI's Lint job now runs `scripts/check-dry-run-traps.py`, which refuses
an assert or fail that reads a result `--check` skips. No operator action.

---
## 2026-12-07 — Renovate comments instead of merging, so only the named-check gate merges

Auto-apply: no — set "automergeType": "pr-comment" at the top of the server's renovate.json5 (docs/04, "Push to deploy for a first-party app")

Renovate's own run merged a pull request marked for automerge once every
check it could see had passed. That path never read Renovate Automerge's
`REQUIRED_CHECKS`, so a pull request the gate held because a required check
had never run would still be merged by Renovate's next run. With
`"automergeType": "pr-comment"`, Renovate comments on the green pull request
instead of merging it, and its description still says
"🚦 **Automerge**: Enabled.", so the gate merges it. Both were shown on a
throwaway repository with Renovate 41.173.1: Renovate commented
`automergeComment` and left the pull request open, and the gate merged it
once its named check had passed. The scaffold's own `renovate.json5` now sets
it, and `check-renovate-config.py` warns while a server's config lets
Renovate merge by itself.

**Operator actions.** Add `"automergeType": "pr-comment",` at the top level
of the server repository's `renovate.json5`, beside `"labels"`. Then
`bash scripts/check-server-files.sh` should print no warning that Renovate
may merge by itself. Do this only on a server whose Renovate Automerge
workflow is in place, which every server made from the instance template
has.

---
## 2026-12-07 — A moved Actions tag gets a comparison and, after 7 days, an alert

Auto-apply: yes

A moved GitHub Actions tag stays escalated (level 4), never automated. In the
scaffold repository, Renovate now opens such a pull request with the
`moved-tag` label, and the new Moved Tag Review workflow comments on it: the
old and new commit and the comparison between them, whether the new commit
is in the history of the action's default branch, whether the tag points at
it now, and whether a release points at it or its notes mention it. The
workflow reads the pull request through the API and checks out only the base
commit. Each day it sends an ntfy alert for any moved-tag pull request open
longer than 7 days.

**Operator actions.** None on a server. For the scaffold repository's alert,
the owner sets the repository secret `NTFY_URL` (and `NTFY_TOKEN` for a
protected topic); without it the alert is a workflow warning.

---
## 2026-12-07 — Workflow image digests are staged by the age of their pull request

Auto-apply: yes

A digest update of an image that a workflow runs (the Trivy scanner), which
is a rebuild of the same tag, cannot be staged by release age, because
Renovate gives a Docker digest no release timestamp. Such an update no longer
waits for a person. Renovate labels its pull request `staged-by-pr-age`, and
Renovate Automerge merges it once the pull request has been open 14 days
(`STAGE_DAYS`) and every named check has passed. A daily run of the gate
merges a staged pull request that has had no new CI run. Renovate updates
the same pull request for a newer digest, so the clock restarts only when
the pull request is recreated. A moved GitHub Actions tag stays escalated to
a person.

**Operator actions.** None. The scaffold bump writes the servers' Renovate
Automerge through `check-server-files.sh --fix`. A server's own
`renovate.json5` may add the label to any rule it wants staged this way.

---
## 2026-12-07 — Alerts when one Docker volume grows too large

Auto-apply: yes

`vps-disk-watch` now runs every 15 minutes instead of hourly, and once an hour
it also measures each Docker volume. It alerts through ntfy when one volume
holds more than 25% or 40% of its file system, or grows by more than 1 GB in
an hour, and judges a volume listed in `notify_disk_watch_volume_limits_mb`
against its own ceiling instead (docs/08, "Disk use"). No operator action is
needed. A server with a volume that is expected to be large, such as a
document store, should list it in `notify_disk_watch_volume_limits_mb` in the
inventory, so that its alerts mean something.

---
## 2026-12-07 — The scaffold repository's Renovate pull requests pass the same gate

Auto-apply: yes

The scaffold repository now runs its own copy of Renovate Automerge, with the
servers' merge step unchanged and its own `REQUIRED_CHECKS`: every job of its
CI. A Renovate pull request here merges only when each of those checks has
passed on its current head, as on a server. The shared step starts Deploy
Ping only where the repository has `deploy-ping.yml`, so servers behave as
before.

**Operator actions.** None. The scaffold bump writes the servers' copy
through `check-server-files.sh --fix`.

---
## 2026-12-07 — No container reaches the cloud metadata address

Auto-apply: no — run the site play with a second SSH session open, because the firewall role changes (docs/12)

The Docker-aware firewall chain (`VPS-SCAFFOLD-DOCKER-USER`) now drops
traffic from every container bridge to `169.254.0.0/16`, and over IPv6 to
`fe80::/10` and `fd00:ec2::254`, ahead of the outbound port allowlist. Before
this, any container could reach a cloud metadata service on port 80. RackNerd
serves none, so nothing changes for a running app there; on a cloud host, an
app that read the metadata service would stop working, and none of the
scaffold's apps does. The firewall role is on the list that always waits for a
person (`ansible/host-apply-needs-person.tsv`), so run the site play by hand.
Afterwards, `sudo iptables -S VPS-SCAFFOLD-DOCKER-USER` lists the new DROP
lines before the port rules, and the live-state checks pass (docs/08, "Host
firewall").

---
## 2026-12-07 — GitHub Actions releases are staged, then merge by themselves

Auto-apply: yes

This partly reverses the earlier entry "GitHub Actions updates count as high
risk" (owner's decision, 2026-12-07). In the scaffold's `renovate.json5`, a
GitHub Actions release, and a release of an image that a workflow runs (the
Trivy scanner), still waits 14 days. Once every check has passed, the
release now merges by itself, each in a pull request of its own, so that a
broken one holds back no other. On a server, Renovate Automerge merges only
when the named required checks have passed (the entry "Renovate Automerge
requires named checks on the current head"). A moved GitHub Actions tag
(a digest update on an unchanged version) is an exceptional supply-chain
signal, so we escalate it (level 4), don't automate it: the pull request
opens at once and a person merges it. A digest update of the Trivy image, a
rebuild of the same tag, cannot be staged by age, because Renovate gives a
Docker digest no release timestamp, so it is also merged by a person.
Actions stay pinned by commit SHA. `check-renovate-config.py` warns, as
before, about a server rule that automerges Actions digest updates, or
Actions releases after less than 14 days.

**Operator actions.** None are required. A server that applied the earlier
entry's rules merges Actions updates by hand, which remains safe. For the
staged behaviour, add `"automerge": true` to the server's rule "GitHub
Actions releases wait 14 days", and change the rule "GitHub Actions updates
are high risk: never automerged" to match only
`"matchUpdateTypes": ["digest", "pin", "pinDigest"]`.

---
## 2026-12-07 — atop's and sysstat's logs at 0640, and units that start without the notify spool

Auto-apply: yes

atop starts a new log each day in `/var/log/atop` under systemd's default
umask, so the file was 0644. The /var/log normalisation runs earlier in the
play, so a new server's CIS scan failed `permissions_local_var_log` and v2
6.1.3.1 on that file alone, and an existing server would fail them each day
until its next play. The common role now gives `atop.service` a drop-in with
`UMask=0027`, and restarts atop once. sysstat's daily summary
(`/var/log/sysstat/sarDD`) had the same fault, because `/etc/sysstat/sysstat`
ships with `UMASK=0022`; the role sets it to 0027. The existing atop and
sysstat logs are set to 0640.
`/var/log/apt/history.log` is also 0644, as apt writes it; both benchmarks
exclude it, so it is left alone.

`vps-image-age.service` named `/var/spool/vps-notify` in `ReadWritePaths`.
That directory exists only once `vps-notify` has spooled an alert, and a
missing path stops the unit from starting (226/NAMESPACE), so on a server
that had never spooled, the image age check never ran. The entry now carries
the `-` prefix. `check-scaffold-invariants.py` refuses a `*Paths=` entry in
a role's unit that has no `-` prefix and that no role creates.

**Operator actions.** None. The host play applies both.

---
## 2026-12-07 — Renovate Automerge requires named checks on the current head

Auto-apply: yes

Renovate Automerge used to merge a Renovate pull request when every check it
could see had passed, so a check that never started, or was skipped, did not
hold the merge. The workflow now carries an explicit list of required checks
(`REQUIRED_CHECKS`): Static Checks and Compose Smoke from `ci.yml`, and the
app image scan from `container-security.yml` when the pull request changes an
app's compose file. Each must have passed on the pull request's current head
commit, from GitHub Actions and from that workflow file. A required check
that is missing, skipped, neutral, cancelled, failed, still running or from
an older commit holds the merge. The workflow reads the head again just
before merging and names that commit in the merge, so GitHub refuses the
merge if anything was pushed in between (docs/04, "Push to deploy for a
first-party app").

**Operator actions.** None. The scaffold bump writes the new workflow
through `check-server-files.sh --fix`. A server whose CI jobs carry other
names would hold every Renovate pull request; the held pull request's
Renovate Automerge run says which check it is waiting for.

---
## 2026-12-07 — GitHub Actions updates count as high risk

Auto-apply: no — in the server's renovate.json5, replace the github-actions automerge rules with the two rules below, so that no Actions update is automerged

An action runs with the workflow's token and the repository's secrets, and
whoever controls an action's repository can move a tag to another commit, as
happened in the tj-actions compromise (March 2025). The scaffold's
`renovate.json5` therefore no longer automerges any GitHub Actions update.
A new Actions release waits 14 days before Renovate proposes it, and a
person reads and merges each pull request. A digest update on an unchanged
version, which means a moved tag, opens at once for a person to read. The
images that workflows run (the Trivy scanner) are now in their own group,
"workflow tool images", and are not automerged either. Container image
digests elsewhere still automerge once CI passes.

`check-scaffold-invariants.py` now refuses any `uses:` in the scaffold's
workflows, or in the copies it ships to servers, that is not pinned by a full
commit SHA. `check-renovate-config.py` warns, without failing, about a
server rule that automerges Actions digest updates, or Actions releases after
less than 14 days. The instance template's rules ("Automerge action
pin/digest updates immediately" and "Automerge github-actions version bumps
incl. majors (3-day settle)", described as low risk) do both, so
`check-server-files.sh` prints two warnings until they are replaced.

**Operator actions.** In the server repository's `renovate.json5`, delete
the two github-actions rules named above, and the comment above the second,
then add these two rules in their place:

```json5
    {
      "description": "GitHub Actions updates are high risk: never automerged",
      "matchManagers": ["github-actions"],
      "automerge": false,
    },
    {
      "description": "GitHub Actions releases wait 14 days",
      "matchManagers": ["github-actions"],
      "matchUpdateTypes": ["major", "minor", "patch", "replacement"],
      "minimumReleaseAge": "14 days",
    },
```

Then run `bash scripts/check-server-files.sh`, which should print no
Renovate warning.

---
## 2026-12-07 — The scaffold bump runs only the scaffold's own code

Auto-apply: no — add the verified command to the Renovate runner's allow-list, then set it as the scaffold rule's post-upgrade command in each server's renovate.json5 (docs/12, "What the scaffold bump runs")

The Renovate scaffold bump ran `bash scripts/check-server-files.sh --fix` in
the fleet's Renovate runner. That runs the server repository's own copy of
the shim, with a token that also reaches the owner's other server
repositories. A person who could change one server's `main`, or point its
`.gitmodules` elsewhere, could therefore have run code with that token.
docs/12 now gives a verified command, which runs
`scaffold/scripts/server/check-server-files.sh --fix` only when `scaffold`
is a clean checkout of a commit on the scaffold's `main`, fetched from its
fixed address. The server's shim is never run.

`check-server-files.sh` now runs its Python with `-I`, so a module file such
as `re.py` at the server's root is no longer imported in place of the
standard one. That applied to CI and to operators' runs too. `--fix` refuses
to write through a symbolic link, and the check warns while a server's
Renovate config names the old command. docs/12 also records what each of
Renovate's credentials reaches, and the narrowest scopes proposed for them.

**Operator actions.** In order:

1. In `uppertoe/renovate-runner`'s `config.js`, add the verified command to
   `allowedCommands` beside the old pattern (docs/12 shows the line).
2. In each server's `renovate.json5`, set the scaffold rule's
   `postUpgradeTasks.commands` to the verified command. Once
   `check-server-files.sh` no longer prints the warning, the change is
   complete.
3. Once every server has moved over, remove the old pattern from the
   allow-list.

---
## 2026-12-07 — Every scheduled job keeps a record, and overdue jobs alert

Auto-apply: yes

After each run of a scheduled job, `vps-job-result` writes the job's record to
`/var/lib/vps-notify/job-results/<unit>.json`: when the run started, how it
ended and why, the last success, the next run, and whether a person is
needed. A systemd drop-in on each job's service runs it. The new hourly
`vps-job-freshness` check alerts through ntfy when a job has not succeeded
within its limit: backup and log export 3 hours, the host security-update
check 48 hours, the vulnerability scan, backup verify and CIS scan 8 days,
and the restore drill 40 days (`notify_job_freshness`). Until a job's first
record exists, the check reads the state file the job already writes. A new
timer, `vps-job-freshness.timer`, is listed in
`ansible/host-expectations.tsv` (docs/12, "Job records and freshness").

**Operator actions.** None. The host play installs the scripts, the
drop-ins and the timer. To change a limit, set `notify_job_freshness` in the
inventory.

---
## 2026-12-07 — The trim treats device firmware as removable on a virtual machine

Auto-apply: no — on a server with trim_apply: true, read its trim report after the site play; firmware that no protected package needs is removed on a virtual machine

On a virtual machine (`systemd-detect-virt` names a hypervisor), the trim no
longer protects `linux-firmware` and its split packages as boot packages,
since a virtual machine loads no device firmware (`trim_vm_firmware`, on by
default). On bare metal, or when detection fails, firmware stays protected.
Firmware that a protected package depends on is kept either way, and the
report now says which package needs it. On RackNerd's image that is
`linux-image-generic`, so nothing changes there. The report also states the
virtualisation it detected (docs/08, "Least functionality: the trim").

**Operator actions.** None on a server whose trim only reports. On a server
with `trim_apply: true`, run the site play when convenient and read the next
report with `sudo cat /var/lib/vps-notify/trim/report.txt`; to keep firmware
on a virtual machine, set `trim_vm_firmware: false` for it.

## 2026-12-07 — The docker role refuses a Docker apt key that is not Docker's

Auto-apply: no — run the site play; the docker role is on the needs-person list, and the play now stops if the Docker apt key on the server is not Docker's published key

The docker role fetched Docker's apt signing key over HTTPS and trusted it
without checking it. It now reads the key's fingerprint and refuses any key
other than Docker's published one
(`9DC8 5822 9FC7 DD38 854A E2D8 8D81 803C 0EBF CD88`,
`docker_apt_key_fingerprint`). The key already on a server is checked; nothing
is downloaded again.

**Operator actions.** Run the site play. If it stops at "Refuse a Docker apt
key that is not Docker's", treat the server's key as suspect: remove
`/etc/apt/keyrings/docker.asc`, run the play again, and if the fingerprint
still differs, check Docker's installation page before changing
`docker_apt_key_fingerprint`.

## 2026-12-07 — New servers are verified against Ubuntu's archive before bootstrap

Auto-apply: yes

`provision.sh` and `restore.sh` now verify a new server's image before
bootstrap, in the same `ansible-playbook` call, so a root password is still
asked for once (`ansible/image-verify.yml`, full mode). The play keeps only
Ubuntu's official APT sources and keys, upgrades and reinstalls every package
from the archive, checks every package file with `dpkg --verify` and
`debsums -c`, and lists packages beyond Canonical's minimal image, unknown
accounts, keys, services and files. It then gives the server new SSH host keys
and a new machine-id, which every copy of a provider's image otherwise shares,
and pins the new host keys in the laptop's `known_hosts`. A finding stops the
run before bootstrap until `--image-findings-reviewed`. The record stays on
the server in `/var/lib/vps-image-verify`, and the evidence bundle carries it
(docs/03, Step 4; docs/08, "Image verification").

**Operator actions.** None on a running server, which is never reinstalled
or given new host keys by the scaffold. To check one by hand, run
`ansible-playbook -i ansible/hosts scaffold/ansible/image-verify.yml`, which
is read-only and leaves nothing on the server; the report is written to
`reports/image-verify-<host>-<date>/`.

## 2026-12-07 — The trim: a weekly list of the packages a server does not need

Auto-apply: yes

A new role, `trim`, lists every installed package that is absent from
Canonical's signed Ubuntu 24.04 minimal cloud image manifest and that no part
of the scaffold needs, together with snapd, the LXD helpers, pollinate and
apport. It keeps the scaffold's own packages and everything they depend on,
required, important and boot packages, `needrestart`, the Ubuntu Pro client
and a small debugging toolbox. The basis is CIS Ubuntu 24.04 section 2 and
NIST SP 800-53 CM-7 (docs/08, "Least functionality: the trim").

On a running server the role only reports: it writes the list to
`/var/lib/vps-notify/trim/report.txt` each week, and Monday's digest and the
evidence bundle carry it. Nothing is removed until the inventory sets
`trim_apply: true` for that server. `provision.sh` and `restore.sh` apply the
trim to a new server directly.

**Operator actions.** None beyond the site play. The trim's manifests are on
`ansible/host-apply-needs-person.tsv`, so a server waits for a person before
it applies this change, and before any later change to the manifests; run
the site play (it only reports). After that play, read each server's list
with `sudo cat /var/lib/vps-notify/trim/report.txt` (docs/08 says what to look
for). To trim a server, set `trim_apply: true` for it in the inventory and run
the site play; an inventory change always waits for a person, so the nightly
apply never makes this change by itself.

## 2026-12-07 — The platform mounts the gateway's key set into apps that verify signed identity

Auto-apply: yes

An app that checks the gateway's signed `Remote-Assertion` now declares it
with a marker line in its snippet, `# scaffold-signed-identity -- <why>`, and
the route renderer mounts the gateway's `signing-keys.pub` into the app,
read-only at `/etc/vps-auth/signing-keys.pub`. The mount is written into
`.generated/caddy/networks.yml` in the long form with `create_host_path:
false`, so a missing key set fails the compose up instead of Docker creating
an empty directory in its place. Each app is given the key set of the gateway
that guards its sites, so on a server with a second gateway an app on that
gateway's domain is given `apps/auth-<name>/signing-keys.pub`. The renderer,
`check-server-files.sh` in CI and `vps-release prepare` on the server each
refuse an app with the marker whose gateway has no key set, naming the
gateway and the fix (docs/07, "Signed identity").

The host part of this change is a new check in `vps-release prepare`, which
the deploy-user role installs. A server may apply it by itself.

**Operator actions.** None at the pointer bump, because no app carries the
marker yet and the rendered files do not change. Before an app on a server
adopts signed identity, the server's gateway must sign: its pin must be at
gateway commit `f4da800` or later, `AUTH_SIGNING_KEY` must be in its SOPS
secrets, and its public line must be committed in
`apps/<gateway>/signing-keys.pub`. RCH has no gateway key yet, so RCH must
gain one before any app there adopts signed identity. An app whose compose
file already mounts `/etc/vps-auth/signing-keys.pub` itself, as the kit's
README described for v0.13, is warned about by the renderer; replace that
mount with the marker.

---
## 2026-12-06 — One heavy operation at a time: deploys wait for host plays

Auto-apply: yes

Deploys, site plays, the backups, the restore drill and AIDE now take one
shared lock, so a deploy no longer runs while a host play is part-way
through (docs/12, "The heavy-operation lock"). A deploy waits up to 45
minutes, and if the lock is still held it changes nothing and sends one ntfy
alert, "A deploy did not run". The hourly backup skips its run after 25
minutes of waiting, the backup verify and the restore drill fail after two
hours, and AIDE runs without the lock after four. The site-play lock's file
moves from `/run/vps-site-play.lock` to `/run/vps-heavy.lock`; the play that
installs this change runs under the old file, so a deploy during that one
play is not held back.

**Operator actions.** None beyond the site play. The change touches the
AIDE units in `baseline-hardening`, which `ansible/host-apply-needs-person.tsv`
lists, so `vps-host-apply` will ask a person to run that play rather than run
it itself. To give deploys a longer or shorter wait, set
`deploy_heavy_lock_wait_sec` for the server in the inventory.

---
## 2026-12-06 — restore.sh can drill an unmerged scaffold and stop before the first deploy

Auto-apply: yes

Four smaller fixes from rebuild drill 2, all on the laptop:

- `restore.sh --drill --scaffold <commit>` drills a scaffold commit that
  `main` does not pin yet, carrying the submodule pointer in the drill
  commit. The commit must be on a branch of the scaffold's origin.
- `restore.sh --stop-before-deploy` stops before the first deploy and
  reports the drill box's isolation.
- The re-key commit that `provision.sh` and `restore.sh` make is marked
  `[skip ci]`.
- The deploy key is made at the inventory's `deploy_release_key_source`
  rather than always at `~deploy/.ssh/github-deploy`, so a server such as
  markbot, whose key is `gh-deploy`, is rebuilt with the key its site play
  copies.

**Operator actions.** None.

## 2026-12-06 — Rebuilds no longer trip fail2ban before bootstrap, and bootstrap sets the host name

Auto-apply: yes

During rebuild drill 2 fail2ban banned the laptop: a dry run and the real
run each tried to sign in as `deploy` before bootstrap had made the account,
and fail2ban, which bootstrap starts, counted the six failures. `restore.sh`
now records that it has bootstrapped the box and signs in as `deploy` only
afterwards; a dry run signs in to nothing before bootstrap. `provision.sh`
remembers a refused sign-in for the rest of the run, and its dry run no
longer tries root's key. A refusal after bootstrap names the wait-out and
the unban command.

The controller's address is deliberately not added to fail2ban's
`ignoreip`. A laptop's public address is usually shared (a home router, a
carrier's NAT or a hospital's egress), so exempting it would exempt everyone
behind it, and a temporary exemption is a step that is easily left behind.
With the stray sign-ins gone, a correct run makes none to exempt.

Bootstrap now sets the host name to the inventory's name for the server (or
`vps_hostname`). It runs only on a new box, so nothing changes on a running
server.

**Operator actions.** None.

## 2026-12-06 — A drill box no longer subscribes to deploy pings, exports logs or pings the dead-man monitor

Auto-apply: yes

During rebuild drill 2 the drill box subscribed to production's deploy topic,
because bootstrap started the deploy-trigger subscriber before any setting
could stop it, and its log export pointed at production's Object-Locked
bucket. `restore.sh --drill` now also sets `deploy_push_trigger: false`, an
empty `log_export_s3_uri` and `log_export_accept_none: true`. The
deploy-trigger, log-export and dead-man units now carry
`ConditionPathExists=!/etc/vps-scaffold/drill-box`, their scripts stop when
the marker is present, and their roles keep them off on a drill box whatever
the inventory says. `vps-conformance` and the smoke test treat all three as
off on purpose on a drill box.

**Operator actions.** None. A production server has no drill-box marker, so
the site play changes nothing there but the unit files.

## 2026-12-06 — Registry logins live in SOPS, and one command sets a secret on every server

Auto-apply: yes

Rebuild drill 2 stopped at its first deploy because the recovery set held no
registry login, so the new box could not pull the private images. Root's
registry logins now come from the repo: `secrets/registry/<host>.env.sops`
holds `USERNAME` and `TOKEN`, and every deploy writes them into
`/root/.docker/config.json` (docs/13, "Registry logins"). The site play no
longer copies logins from the deploy account's `~/.docker/config.json`.
Nothing changes on a server until its repo holds a login, so a server keeps
the root configuration it has today until then.

`provision.sh` and `restore.sh` now check at preflight that every image the
stack names can be pulled, and stop with the command to run when a private
image has no working login. `scripts/fleet-set-secret.sh` is new: it reads a
value once and writes it, signed and marked `[skip ci]`, into every server
repo in `~/.config/backbar/fleet`. `set-app-secret.sh` gains `--registry`
and now hands values to sops on stdin only, which needs sops 3.10 or later.

**Operator actions.** After this pointer is on every server repo
(`check-server-files.sh --fix` adds the `scripts/fleet-set-secret.sh` shim),
make a classic token with the `read:packages` scope only, then run once on
the laptop:

```bash
printf '%s' <account> | bash scripts/fleet-set-secret.sh --registry ghcr.io USERNAME
pbpaste | bash scripts/fleet-set-secret.sh --deploy --registry ghcr.io TOKEN
```

Once each server has deployed, delete the deploy account's old copy as
admin: `sudo rm /home/deploy/.docker/config.json`.

## 2026-12-06 — Containers can no longer reach the host's SSH

Auto-apply: no — run the site play with a second SSH session open, then check that a new SSH session opens and that the apps still answer

Any container could open the host's sshd through its bridge gateway address,
because UFW's rule for port 22 accepts every source, the Docker bridges
included. The firewall role now refuses connections from `docker0` and the
compose networks (`br+`) to the host itself, except on the ports the host
publishes to the internet, less SSH (80 and 443 over TCP, 443 over UDP by
default). SSH from the internet, published ports, DNS inside containers and
container egress are unchanged. The live-state checks report a server
without the rule, and `make cis-scan` tests it from two containers.

**Operator actions.** Run the site play with a second SSH session open. Then
open a new SSH session and check that each site still answers. If an app
reaches a service on the host other than through Caddy's published ports,
tell the owner before applying: that connection will now be refused.

---
## 2026-12-06 — The live-state checks fail closed, and every server disables SSH forwarding

Auto-apply: no — run the site play with a second SSH session open, then run the smoke test and check that its live-state section passes

An outside review and the second rebuild drill found places where the
live-state checks could pass without having checked anything. They now fail
closed:

- **Audit rules** are compared rule by rule (`auditctl -l` against
  `/etc/audit/audit.rules`, both normalised), not by count.
- **A missing `auditctl`** fails, unless the server's policy switches auditd
  off. baseline-hardening now writes that policy, from the inventory, to
  `/etc/vps-scaffold/host-policy.env`. A server without the CIS Level 2 audit
  rules is held to the base set and told so, rather than failed for not being
  locked; markbot was the case.
- **A sysctl the kernel does not show, or that cannot be read,** is reported
  as unverified and fails.
- **The embedded Python** in the sysctl and audit checks must exit cleanly and
  give a result that parses, or the check fails.
- **`sshd -T`** is checked again for deploy and admin (`-C user=…`), so a
  `Match` block cannot relax the policy for them, and `make cis-scan` checks
  on its VM that SSH offers no password method and refuses root.

A fresh RackNerd server carries `/etc/ssh/sshd_config.d/99-ctrl.conf`
(`PermitRootLogin yes`, `PasswordAuthentication yes`) from the provider's
installer, and cloud-init's `50-cloud-init.conf`. devsec's `sshd_config` has no
`Include`, so neither is read, but either would open root or password logins
the moment one returned, and ComplianceAsCode's root-login rule fails on them
(found on the test server, 2026-12-06). baseline-hardening now removes any
drop-in that would allow root or password logins, and the live-state check
reports one.

`DisableForwarding yes` used to follow `baseline_cis_l2_audit_rules`, so a
server without the Level 2 audit rules showed `disableforwarding no` and
allowed stream-local forwarding. Every server now gets it. Nothing in the
scaffold uses SSH forwarding: site plays and the deploy wrapper run commands,
and the deploy key pulls from GitHub outbound.

**Operator actions.** Run the site play with a second SSH session open, then
run the smoke test and check its live-state section. A check that now fails
names what it could not verify.

---
## 2026-12-06 — One CIS rule map for v1.0.0 and v2.0.0, and the new v2.0.0 exceptions

Auto-apply: no — run the site play when convenient; it changes nothing on a server, but it touches the hardening roles' task files (tags only), which are on the needs-person list

`ansible/cis/rule-map.tsv` gains a fifth column, the CIS v2.0.0 numbers each
ComplianceAsCode rule answers, and rows named `v2:<number>` for the 46 v2.0.0
recommendations that no ComplianceAsCode rule covers. The tasks that
implement them carry `cisv2:<number>` tags, and CI checks that every one of
the 333 v2.0.0 recommendations (`ansible/cis/v2-recommendations.tsv`, numbers
only) is answered. docs/08 lists each exception's v2.0.0 numbers, and records
three new ones: **Single-address server** (5.1.24), **Off-host logs go by log
export** (6.1.2.5, 6.1.2.9, 6.1.2.10) and, under **Docker host requirements**,
the IPv4 forwarding recommendations 3.3.1.1 to 3.3.1.3.

**Operator actions.** None beyond the site play, which changes nothing.

**Markbot.** The markbot server loads only 19 audit rules and does not lock
them, because its inventory does not set `baseline_cis_l2_audit_rules: true`.
It needs that line in its inventory, then a site play and a reboot, before it
meets the CIS Level 2 audit rules this stack assumes. That rollout belongs to
the owner.
## 2026-12-06 — make cis-scan scores CIS v2.0.0 too, and the audit rules use the benchmark's keys

Auto-apply: no — run the site play, reboot in the patch window so the renamed audit keys load, then check that `sudo auditctl -s` shows `enabled 2`

`make cis-scan` now scores its VM a second time, against CIS Ubuntu 24.04
v2.0.0, with Ansible Lockdown's audit run by syver, and compares the result
with `ansible/cis/expected-results-v2.tsv` (docs/06, "The CIS v2.0.0
scorer"). The audit is pinned by commit and syver by version and SHA-256 in
`ansible/cis/content.yml`, and the release signature is checked when gpg is
installed. The audit runs only on `make cis-scan` VMs and on the drill box,
never on a production server; the weekly scan stays on OpenSCAP.

The audit rules now carry the keys the benchmark names (
`system-locale`, `identity`, `time-change`, `mounts`, `sudo_log_file`,
`kernel_modules`, `perm_chng`, `usermod`) in place of ComplianceAsCode's file
names. The rules themselves are unchanged, and ComplianceAsCode accepts any
key. `ausearch -k` takes the new names, and the audit-change alerts know both.
`/etc/login.defs` now carries `PASS_MIN_DAYS 1` with one space, which the
audit's pattern needs.

**Operator actions.** Run the site play. The rules are locked at boot, so
the new keys load after the next reboot: let the patch window reboot the
server, or reboot it yourself at a quiet time, then check that
`sudo auditctl -s` shows `enabled 2`.
## 2026-12-06 — apt installs no weak dependencies

Auto-apply: no — run the site play, then check that `sudo aide --version`, `sudo systemctl status fail2ban` and `sudo docker compose version` all answer

CIS v2.0.0 1.2.1.2 (Level 2) asks apt to install no Recommends or Suggests.
The common role now writes `/etc/apt/apt.conf.d/60-no-weak-dependencies`
before its first install, and baseline-hardening names the three packages a
Recommends used to bring and the scaffold needs: `aide-common`, `logrotate`
and `cracklib-runtime`. A fresh build no longer gets nine packages nothing
uses, among them `docker-ce-rootless-extras` and `pigz` (docs/08, "Weak
dependencies", lists them). An existing server keeps every package it already
has, because apt still counts recommended packages as important when it
autoremoves.

**Operator actions.** Run the site play. Then check that `sudo aide
--version`, `sudo systemctl status fail2ban` and `sudo docker compose version`
all answer. A package a person installs by hand from now on arrives without
its Recommends; add `--install-recommends` when one is wanted.

---
## 2026-12-06 — A static message of the day, and the console login no longer runs update-motd

Auto-apply: no — run the site play with a second SSH session open, then check that a new SSH session opens, that `sudo -n true` works for admin, and that `sudo auditctl -s` still answers

CIS v2.0.0 forbids a message of the day that names the operating system
(1.6.1, 1.6.4, 1.6.9). Ubuntu's dynamic motd does: the scripts in
`/etc/update-motd.d` print the release at every console login. The server's
motd is now the same warning as the SSH banner, in a static `/etc/motd`
(root, 0644). In `/etc/pam.d/login`, the two `pam_motd` lines become one,
`session optional pam_motd.so motd=/etc/motd noupdate`, which shows that file
and runs no scripts; the scripts that name the OS are removed. SSH logins
already showed no motd (devsec removes `pam_motd` from `/etc/pam.d/sshd`), so
nothing changes there, and no other PAM line is touched: the auth, account
and password stacks, faillock among them, are as they were.

The operator no longer sees pending updates or "restart required" at a
console login. Both already reach ntfy.

`make cis-scan` now also signs in over SSH as admin and as deploy with the
run's own keys and runs their sudo, opens and closes a console login session
and checks `su` with pamtester, and checks the motd.

**Operator actions.** Run the site play with a second SSH session open. Then
open a new SSH session, run `sudo -n true` as admin, and run the smoke test,
whose live-state section now includes the motd check.

## 2026-12-06 — Fourteen small CIS v2.0.0 settings, and a minimum password age of one day

Auto-apply: no — run the site play, reboot in the patch window so the added audit rules load, then check that `sudo auditctl -s` shows `enabled 2`

CIS Ubuntu 24.04 v2.0.0 asks for settings that v1.0.0 did not. Each is small,
and most state what the server already does:

- kernel modules `firewire-core`, `atm` and `can` are disabled (1.1.1.9,
  3.2.1, 3.2.2);
- `kernel.dmesg_restrict = 1` and `net.ipv6.conf.default.forwarding = 0` are
  written to a sysctl file (1.5.5, 3.3.2.2), and
  `kernel.apparmor_restrict_unprivileged_unconfined = 1` stops an unconfined
  process creating an unprivileged user namespace (1.3.1.4); Docker and its
  containers are unaffected;
- systemd-coredump keeps nothing (`ProcessSizeMax=0`, `Storage=none` in
  `/etc/systemd/coredump.conf.d/60-coredump.conf`; 1.5.11, 1.5.12);
- `/etc/cron.yearly` is root-only (2.4.1.7);
- journald states `Storage=persistent` and `Compress=yes` (6.1.1.1.6,
  6.1.1.1.7), which is what it already did;
- `rsyslog-gnutls` is installed (6.1.2.8), unused, because nothing forwards
  through rsyslog;
- the audit rules watch `/etc/hostname` and record `renameat2` with the other
  deletions (6.2.3.7, 6.2.3.22).

The owner also set the minimum password age to one day (`PASS_MIN_DAYS 1`;
v1.0.0 `accounts_minimum_age_login_defs`, v2.0.0 5.4.1.2), which closes the
last open rule. Every account signs in with a key and has no password, so
nothing changes for deploy or admin. devsec's template no longer writes the
line, so the os-hardening role adds it after the template, and a site play
reports two changes to `/etc/login.defs` that leave it as it was.

**Operator actions.** Run the site play. The audit rules are locked at
boot, so the two new rules load after the next reboot: let the patch window
reboot the server, or reboot it yourself at a quiet time. Then run
`sudo auditctl -s` and check that it shows `enabled 2`.

## 2026-12-06 — UFW no longer accepts multicast discovery or surplus ICMPv6

Auto-apply: no — run the site play with a second SSH session open, then check that both sessions still work and that `sudo ufw status verbose` shows the firewall active

UFW's shipped `before.rules` and `before6.rules` accept mDNS (5353) and
UPnP/SSDP (1900) multicast inbound, and ICMPv6 types that only a router, a
multicast router, a mobile-IPv6 node or SEND needs. The firewall role now
comments those lines out, each under a note giving the reason
(`firewall_ufw_drop_default_lines`), and reloads ufw. ICMP errors, echo, DHCP
replies, neighbour discovery, router advertisements and multicast listener
queries stay. The SSH, HTTP and HTTPS rules are not touched, and a reload
keeps established connections. The live-state checks gain a firewall check.

**Operator actions.** Run the site play with a second SSH session open. When
it finishes, check that both sessions still respond, that a new SSH session
opens, and that `sudo ufw status verbose` shows the firewall active with deny
in, out and routed. If the server uses IPv6, check that it still answers on
its IPv6 address.

## 2026-12-06 — The CIS scan evaluates every rule, and the tailoring names UFW as the firewall

Auto-apply: no — run the site play, reboot in the patch window so the added audit rules load, then check that `sudo auditctl -s` shows `enabled 2`

Eleven CIS rules reported `error` on every scan, and docs/08 blamed UFW and
the filesystem sweeps. The real cause was that oscap runs ComplianceAsCode's
SCE check scripts through a helper Ubuntu does not ship, from noexec `/tmp`.
The scaffold now installs its own helper (`/usr/local/bin/oscap-run-sce-script`),
for `audit-openscap.yml` and the weekly scan, and all eleven rules evaluate.
Three things follow from that:

- **Some setgid binaries had no audit rule.** `privileged.rules` lists an x86
  server's setuid and setgid binaries, and a server can carry others
  (`dotlockfile`, and `utempter` under another architecture's path).
  baseline-hardening now adds a rule for each binary the host has beyond the
  list. The audit rules are locked, so the new rules load at the next reboot.
- **The tailoring tells ComplianceAsCode that the firewall is UFW**
  (`var_network_filtering_service=ufw`, `ansible/cis/tailoring-values.tsv`).
  The 0.1.83 Level 2 profile assumes nftables, which is why the scan asked for
  UFW to be removed. `package_ufw_removed` and `service_nftables_enabled` are
  no longer exceptions. The firewall role masks `nftables.service`, which UFW
  never uses, so that no second ruleset can load beside UFW's. Three rules
  that describe a stand-alone nftables firewall remain excepted.
- **docs/08 was corrected.** It now states the host target as CIS Level 2
  (it said Level 1), says that servers apply host changes themselves in the
  nightly window, says that the container egress allowlist limits ports
  rather than destinations, and records the owner's acceptance of admin's
  passwordless sudo with its compensating controls. CI now fails when the
  level or benchmark version docs/08 states differs from the profile the scans
  use.

**Operator actions.** Run the site play. Then let the patch window reboot the
server, or reboot it yourself at a quiet time, and run `sudo auditctl -s` to
check that it shows `enabled 2`. A server with the weekly scan switched on
will report the eleven rules as differences until it runs this scaffold; after
that, a rule among them that fails is a real finding.

## 2026-12-06 — A weekly CIS scan on each server, for servers that switch it on

Auto-apply: yes

A server can now scan itself each week with the pinned CIS content and
compare every rule with `ansible/cis/expected-results.tsv`. Monday's digest
carries the result, and a rule that newly fails raises one ntfy alert
(docs/06, "The weekly scan on a server"). It is off by default
(`notify_cis_scan_enabled: false`), because a scan holds about 300 MiB for half
a minute. The ComplianceAsCode pin now lives in `ansible/cis/content.yml`,
which every scan reads.

**Operator actions.** None until a server switches the scan on. To switch it
on for a 2 GB server, set `notify_cis_scan_enabled: true` for it in the
inventory and run the site play; the first result arrives after the next
Sunday's scan, or at once with `sudo systemctl start vps-cis-scan.service`.

## 2026-12-06 — The audit ruleset loads in full on any architecture, and three gaps a fresh build exposed

Auto-apply: no — run the site play, reboot in the patch window so the full audit ruleset loads, then check that `sudo auditctl -s` shows `enabled 2`

`make cis-scan` and the new live-state checks found four defects on a fresh
server:

- **The CIS audit rules stopped loading part-way.** `privileged.rules` names
  `/usr/bin/chacl` and `/usr/bin/setfacl`, from the `acl` package, which
  Canonical's server image does not install. auditctl stops at a rule whose
  file is missing, so every later rule, including the final `-e 2` that
  locks the set, never loaded. baseline-hardening now installs `acl`. A
  server built from Canonical's image may be in this state today; the
  smoke test's "Live state" section shows it as a failed audit check.
- **On a non-x86 server the rules named syscalls that do not exist** (`open`,
  `creat`, `chmod` and others on arm64), with the same effect. Each rules file
  is now filtered through the host's own syscall tables and drops rules for
  binaries the host lacks; on x86_64 the files are written unchanged.
- **The crash record (ramoops) hung an arm64 server at boot,** because
  `memmap=` is an x86 kernel parameter. It now stays off on other
  architectures, with a message saying so.
- **AIDE's first-run logs were left at 0644,** so a new server failed the CIS
  check on `/var/log` permissions until its next play. They are now 0640.

**Operator actions.** Run the site play. The audit rules are locked at
boot, so the full set loads only after the next reboot: let the patch window
reboot the server, or reboot it yourself at a quiet time. Then run
`sudo auditctl -s` and check that it shows `enabled 2`, and that
`sudo auditctl -l | wc -l` matches `sudo grep -c '^-[aw] ' /etc/audit/audit.rules`.

## 2026-12-06 — Live-state checks in the smoke test and make cis-scan

Auto-apply: yes

`scripts/cis/live-state.sh` checks what is in force on a server rather than
what its files say: the loaded audit rules against the rules on disk, with the
set locked; every sysctl against the running kernel; `sshd -T` against the
SSH policy; the PAM stack's shape, and that cron ran a job without a
credential failure; and AppArmor in enforce mode. The post-provision smoke
test now runs it, and `make cis-scan` runs it with a throwaway user that signs
in, locks and unlocks.

**Operator actions.** None on the servers. The next smoke test shows the new
"Live state" section; a failure there names what differs.

## 2026-12-06 — make cis-scan checks the hardening on a fresh VM

Auto-apply: yes

`make cis-scan` builds a fresh Ubuntu 24.04 VM with Lima, applies the scaffold
inside it with the servers' own pinned Ansible, scans it with the pinned CIS
content, compares every rule with `ansible/cis/expected-results.tsv` and
deletes the VM (docs/06, "Checking a hardening change"). A pull request that
changes the hardening updates the expected results in the same pull request.

**Operator actions.** None. Nothing on a server changes.

## 2026-12-06 — The SSH socket switch no longer leaves sshd untracked on a new server

Auto-apply: no — run the site play; on a running server the socket is already masked, so the switch does not run and SSH is unchanged

On fresh Ubuntu 24.04 VMs, the switch from socket activation to a plain
`ssh.service` (2026-12-06, #249) failed in three builds out of four. The
daemon-reload inside `systemctl enable`, coming after the socket had stopped,
made systemd drop the sshd the socket had started, so `ssh.service` read
inactive while that sshd kept port 22, and starting the service failed. The
switch now enables the service first, while the socket still runs it, so no
reload follows the socket's stop. If the service is still not active, the play
fails with that sshd still answering on port 22 and says to reboot; nothing in
the switch ever stops an sshd.

**Operator actions.** Run the site play when convenient. A running server's
socket is already masked, so the switch does not run there; the change
matters when a new server is provisioned.

## 2026-12-06 — The CIS rule map, and a tailoring file generated from it

Auto-apply: no — run the site play; it changes nothing on the server, but the hardening roles' task files are on the needs-person list

`ansible/cis/rule-map.tsv` now records how the scaffold answers each of the
510 rules in the CIS Level 2 Server profile: implemented by a role, met by
Ubuntu's defaults, excepted, not applicable, or open. Every hardening task
that implements a rule carries the tag `cis:<rule>`. CI fails when a selected
rule is missing from the map, when a tag names a rule the map does not list,
or when an implemented rule has no tagged task. The OpenSCAP tailoring file
and the exceptions in docs/08 are now generated from the map
(`python3 scripts/cis/rule-map.py write`) and must not be edited by hand.

The Level 2 tailoring deselects the same 17 rules as before. The Level 1
profile no longer deselects ten mount-option rules for partitions the servers
do not have, nor three stand-alone nftables rules; a Level 1 scan now reports
them as not applicable (or, for `set_nftables_base_chain`, as a scanner
error) rather than as deselected. No rule changes from pass to fail.

**Operator actions.** Run the site play when convenient. The tags change
nothing that a play does, so it should report the same changes as any routine
run.

## 2026-12-06 — The OpenSCAP audit uses ComplianceAsCode 0.1.83, pinned, at Level 2

Auto-apply: no — run the site play; the SSH role's only change is the console banner in /etc/issue, so no second session is needed

`audit-openscap.yml` now scans with ComplianceAsCode 0.1.83, downloaded from
the project's GitHub release and refused unless its SHA-256 matches the pin
in the play. The play no longer asks GitHub for the latest release, and it no
longer reads `reports/openscap-source.json` to choose one: each run writes
that file as a record of the release it used. The default profile is now the
tailored CIS Level 2 profile, the scaffold's target; pass
`-e openscap_tailoring_profile=xccdf_org.ssgproject.content_profile_cis_level1_server_cloud_vps`
for a Level 1 scan.

0.1.83 fixes two checks that failed through no fault of the servers.
`grub2_audit_backlog_limit_argument` now accepts the scaffold's backlog of
16384, and `aide_build_database` now reads AIDE 0.18's `database_in=`
directive, so the tailoring selects it again.

0.1.83 also checks that the console banner, `/etc/issue`, does not name the
operating system (`banner_etc_issue_cis`, CIS 1.7.5). Ubuntu's banner reads
"Ubuntu 24.04.5 LTS", which 0.1.81 did not catch. The SSH role now writes the
same warning text to `/etc/issue` as it writes to `/etc/issue.net`.

**Operator actions.** Run the site play, which rewrites `/etc/issue`; nothing
else on the server changes. The next audit reports against 0.1.83 at Level 2.
Compare it with the last report through the rule-level changes listed in the
pull request rather than through the totals alone.
## 2026-12-06 — PAM faillock in the form the CIS checks expect

Auto-apply: no — run the site play with a second SSH session open, then confirm that a new SSH session as admin works and that cron logs no credential failures

Since the PAM fix of 2026-12-02, OpenSCAP has failed four CIS rules:
`accounts_passwords_pam_faillock_enabled`, `_deny`, `_unlock_time` and
`_root_unlock_time`. The lockout itself worked. The checks look for the
line `auth [default=die] pam_faillock.so authfail`, and devsec's profile
wrote `required` in place of `[default=die]`.

baseline-hardening is now the only role that writes the PAM stack. devsec's
PAM tasks are switched off (`os_pam_enabled: false`), which also stops devsec
and baseline-hardening rewriting `/etc/security/faillock.conf` in turn on
every play. The role writes the two faillock profiles in the CIS form, as
ansible-lockdown's UBUNTU24-CIS role writes them: `requisite` for the
preauth line and `[default=die]` for the authfail line, with every setting in
`faillock.conf`. The role also adds `no_pass_expiry` to pam_unix in
`common-account` itself, as devsec did.

The first play after the bump regenerates `/etc/pam.d/common-auth`,
`common-account`, `common-password` and `common-session` once, with
`pam-auth-update --force`, and then removes `nullok` again and puts back the
pwquality, pwhistory and `no_pass_expiry` edits in the same run. A hand edit in any of those four
files is replaced at that point. Later plays leave the files alone unless the
faillock lines are wrong again.

**Operator actions.** Keep a second SSH session open while the site play
runs. Once it has finished, open a new SSH session as admin and run
`sudo -n true`. Then run
`sudo journalctl --since -1h -g "Failure setting user credentials"`, which
should print nothing once cron has run a job. The next OpenSCAP audit should
show the four faillock rules passing.
## 2026-12-06 — No app-manage rule without verbs, and admin leaves the docker group

Auto-apply: no — run `site-quick.yml` by hand with a second admin session open; afterwards admin runs Docker as `sudo docker`

Two root paths that no server uses are closed.

- In restricted mode, the deploy account's sudoers no longer grants
  `vps-app-manage` while `deploy_allowed_app_manage_commands` is empty (the
  default, and the value on every current server). The play removes
  `/usr/local/sbin/vps-app-manage` and `/etc/vps-scaffold/app-manage.allow`
  as well. Setting at least one verb restores all three on the next play.
- `deploy_allow_direct_docker_for_admin` now defaults to `false`, and the
  play removes `admin` from the `docker` group. Group membership gave
  `admin` nothing that `sudo` does not, and it ran Docker without a sudo
  record. The docker-bench audit no longer lists `admin` as a trusted Docker
  user.

**What an operator loses.** `admin` can no longer run `docker` without
`sudo`. Use `sudo docker ps`, `sudo docker exec …` and so on, as docs/16
already does; an SSH session opened before the play keeps the group until
it ends. To keep the old behaviour on a server, set
`deploy_allow_direct_docker_for_admin: true` in its inventory before the
play.

**Operator actions.** The scaffold changes the deploy-user role, so
`vps-host-apply` waits for a person. With a second admin session open, run
`bash scripts/site-play.sh scaffold/ansible/site-quick.yml`, then check that
`ssh <admin-alias> 'sudo -n true && sudo docker ps'` still works. The smoke
test now reports `admin`'s group membership and checks that
`vps-app-manage` is installed only with an allowlist.

## 2026-12-06 — setup.sh generates the sign-in gateway's keys

Auto-apply: yes

`bash scripts/setup.sh gateway-keys` writes the gateway's `SESSION_SECRET`
and `DATA_ENCRYPTION_KEY` into `secrets/apps/auth/.env.sops`, each from its
own `openssl rand -hex 32`, without showing either value. A key that is
already set is left unchanged. Where the file has a `SESSION_SECRET` but no
`DATA_ENCRYPTION_KEY`, the script stops, because a gateway that has already
run stored its secrets under a key derived from `SESSION_SECRET`; it carries
on only with `--new-gateway`. A second gateway's keys are written with
`gateway-keys auth-<name>`. The checklist (`bash scripts/setup.sh`) now
reports a missing key when `apps/auth` is enabled.

Nothing changes on the host. A server whose gateway already sets both keys
needs no action.

## 2026-12-06 — provision.sh and restore.sh build onto the release tree; restore.sh needs --drill or --real

Auto-apply: no — run the site play by hand (the deploy-user role changed)

`provision.sh` and `restore.sh` now build every server straight onto the
release tree (docs/15). Neither clones `/opt/deploy` any more, and neither
switches a restricted inventory to the default model for the run. Both read
the inventory as it stands and connect as its `ansible_user`, so a server
can be in restricted mode from its first boot. Both refuse an inventory
without `deploy_release_tree: true` and an SSH `deploy_repo_url`. The order
is bootstrap, the re-key on the deployed branch, the read-only deploy key,
`site-first-run.yml`, the backup units, and the first deploy with
`sudo vps-deploy`.

`restore.sh` refuses to start until you pass `--drill` or `--real`
(docs/09):

- `--drill` commits the re-key and the drill settings to a new branch,
  `drill/<date>`, pushes only that branch, and the drill box deploys it.
  The drill settings are `vps_drill_box: true`, `backup_timers_enabled:
  false`, `docker_firewall_block_egress: true` and an empty
  `notify_deadman_url` with `notify_deadman_accept_none: true`. `main` is
  never touched. A drill needs the tracked inventory and a scaffold that
  knows `vps_drill_box`.
- `--real` commits the re-key and the new address for `main` and sets
  `vps_drill_box=false` explicitly.

The deploy-user role lets bootstrap run on a release-tree inventory before
the deploy key exists, because bootstrap creates the deploy account. Any
other site play on the release tree refuses to run while neither
`deploy_release_key_source` nor `/etc/vps-scaffold/deploy-key` exists. On a
server already on the release tree, root's key is in place and the play
changes nothing. `inventory-to-ini.py --rebuild` is retired in favour of
`--set NAME=VALUE`.

**Operator actions.** Run `site-quick.yml` as usual; the play reports no
change on a server already on the release tree. Instructions that called
`restore.sh` without a mode now need `--drill` or `--real`. A server that
should be rebuilt on the release tree needs `deploy_release_tree: true` and
`deploy_repo_url` in its inventory, which RCH and MCH already have.

## 2026-12-06 — restore.sh re-keys every server rule, names each file's type, and connects with the inventory key

Auto-apply: yes

The rebuild drill on 2026-12-06 stopped `restore.sh` in several places, and
this entry fixes each of them. Nothing on a server changes; the changes are to the
laptop scripts and the docs.

- The re-key now puts the new server key on every rule in `.sops.yaml` except
  the recovery rule, so a repo with a `secrets/host/` rule no longer stops
  with "expected one general secrets rule". The old server key is replaced
  wherever it appears, and the abbreviated key in the header comment is
  updated with it. `provision.sh` uses the same step.
- `sops updatekeys` is given each file's type: `dotenv` for an env file and
  `binary` for a whole file. Without it, sops refused every `.env.sops` file.
- Every SSH call from `restore.sh`, and the smoke test it runs at the end,
  uses the inventory's `ansible_ssh_private_key_file`. The smoke test takes a
  new `--identity <file>` option for this.
- `restore.sh --root-key <file>` bootstraps a box whose provider gave a root
  key rather than a root password. The deploy account still receives
  `deploy_user_public_key`, or the public half of the inventory key when the
  inventory sets none.
- `restore.sh --dry-run` now previews every stage on a fresh clone, reading
  `ansible/inventory.yml` without decrypting anything.
- `restore.sh` checks for `/etc/restic/config.env` after the first deploy
  rather than after the backup play. On a SOPS server the backup role leaves
  `/etc/restic` to the deploy, which renders it from `secrets/backup/`, so a
  rebuild used to stop at stage 6.

**Operator actions.** None. Anyone who re-keys by hand should use the loop in
docs/03 Step 8, which names the type for each file.

## 2026-12-06 — The recovery bundle is retired

Auto-apply: yes

Every server keeps its recovery set in SOPS, so the encrypted recovery
bundle is gone from the scaffold: `make-recovery-bundle.sh`, `restore.sh`'s
bundle mode and `--list`, the helpers that copied plaintext env files onto
the box over SSH, and the smoke test's bundle check. `restore.sh` reads only
the SOPS recovery set (the tracked inventory with `secrets/host/`, or
`secrets/recovery.sops`, and `secrets/backup/`); `--from-sops` is still
accepted and is now the default. Given a bundle file or `--list`, it stops
and says the bundle is retired. The smoke test's "Recovery set" check now
passes on a tracked inventory as well as on `secrets/recovery.sops`. Nothing
on a server changes.

**Operator actions.** With the pointer bump, run
`bash scripts/check-server-files.sh --fix`, which deletes the
`scripts/make-recovery-bundle.sh` shim, and commit. An old bundle file kept
offsite can be destroyed once the server's SOPS recovery set has been
checked with the recovery key.

## 2026-12-06 — Backup alerts are sent by ntfy only

Auto-apply: yes

`backup.sh` no longer sends email. A failed backup or verify run writes its
summary to the journal and exits non-zero, and the `OnFailure=notify@` hook on
`backup.service` and `backup-verify.service` sends the ntfy alert, as it
already did. The script ignores `ALERT_EMAIL`, every `SMTP_*` setting and
`NOTIFY_ON_SUCCESS`, so a server whose `/etc/restic/config.env` still sets
them backs up as before and sends no mail.

The backup role no longer installs msmtp. On its next run it removes the
msmtp package and any `/tmp/msmtprc.*` file that an interrupted backup run
left behind; on a box without them, both steps change nothing. Mail from the
apps (the sign-in gateway, Planka) is sent from their own containers and is
unaffected, as is `scripts/aws-ses-setup.py`.

`check-server-files.sh` warns, without failing, when
`secrets/backup/config.env.sops` still names `ALERT_EMAIL` or an `SMTP_` key.
It reads only the key names, which SOPS keeps in the clear, and never
decrypts the file. The post-provision smoke test gives the same warning for
`/etc/restic/config.env` on the box, again by key name only.

**Operator actions.** None are needed before the apply. At your convenience,
open the backup set with `sops secrets/backup/config.env.sops`, delete the
`ALERT_EMAIL` and `SMTP_*` lines, then commit signed and push; the next deploy
installs `/etc/restic/config.env` without them. If the SMTP user existed only
for backup alerts, you can then delete its access key in AWS.

## 2026-12-06 — The weekly digest names the drill-box and backup-off files

Auto-apply: yes

A box carrying `/etc/vps-scaffold/drill-box` or
`/etc/vps-scaffold/backup-timers-off` makes no scheduled backups, and
`vps-conformance` stops expecting the backup timers while either exists. The
weekly security digest now has a line for each of the two files that exists,
and `sudo vps-conformance` names them under its report, so a production
server carrying one is noticed within a week.

**Operator actions.** No operator action is needed. The digest changes at the next site play, and
`vps-conformance` changes at the next deploy, because it runs from the
deployed scaffold. If a production server's digest names either file, run
the site play with `vps_drill_box=false` and `backup_timers_enabled=true`.

## 2026-12-06 — A drill box keeps its backup timers off and its containers offline

Auto-apply: no — run the site play by hand and confirm the container egress rules afterwards (the firewall role changed)

The 2026-12-06 rebuild drill found that a rebuilt box, before cutover, would
back up to and prune production's restic repository, and that nothing stopped
its apps sending production's mail. Three settings now cover a drill or a
rebuild before cutover (docs/09, "Drills and rebuilds before cutover"):

- `backup_timers_enabled` (default `true`). With `false`, the backup,
  verify, freshness and restore-drill timers are installed but disabled and
  stopped, and the role writes `/etc/vps-scaffold/backup-timers-off`.
  `vps-conformance` does not expect the four timers while that file exists,
  and the smoke test reports them as switched off.
- `docker_firewall_block_egress` (default `false`). With `true`, the
  Docker-aware firewall drops all container traffic to the internet; traffic
  between containers on one network, replies, and the published ports are
  unchanged, and so is the host's own egress.
- `vps_drill_box`. With `true`, the site play writes
  `/etc/vps-scaffold/drill-box`, which turns both of the above on whatever the
  inventory says, so the nightly `vps-host-apply` (which reads production's
  inventory) cannot undo them. Only `vps_drill_box=false` removes it.

The firewall script is now rendered from a template file
(`roles/firewall/templates/vps-scaffold-docker-firewall.j2`) instead of
inline text, with an `Ansible managed` comment at the top. On a server with
none of the settings, its rules are unchanged; the play reports the script as
changed once and re-applies the same chain.

**Operator actions.** Run `site-quick.yml` as usual (the firewall role is on
the list that needs a person). Afterwards, confirm that
`sudo iptables -S VPS-SCAFFOLD-DOCKER-USER` still lists the outbound ports
(`--dport 443`, `587` and so on) and that `/etc/vps-scaffold/drill-box` and
`/etc/vps-scaffold/backup-timers-off` do not exist. Production servers set
none of the new settings.

## 2026-12-06 — The site plays install the backup scripts and units

Auto-apply: yes

The backup role now runs in `site-quick.yml` and `site-first-run.yml`, so
the nightly `vps-host-apply` keeps `/opt/backup`, the backup units and
`backup-freshness` current with the scaffold. Before this, only the server
repo's own `ansible/backup.yml` installed them, and no host apply delivered
a change to `backup.sh`.

The site plays run the role only where the server repo carries
`secrets/backup/config.env.sops`, and the role then copies no config: the
deploy renders the backup set into `/etc/restic` as before. A server with no
SOPS backup set gets nothing from the site plays, and its `ansible/backup.yml`
still installs from plaintext `backup/` as before. The role also refreshes
the package lists at most hourly, and its restic check runs correctly under
`--check`.

**Operator actions.** None. The first apply after this entry installs the
current `backup.sh`, including the 2026-12-05 staging-directory fix. To
confirm, compare `sudo sha256sum /opt/backup/backup.sh` on the box with
`sha256sum scaffold/ansible/roles/backup/files/backup.sh` in the server repo.
`ansible/backup.yml` still works and is no longer needed after a site play.

## 2026-12-06 — "Host play due" is sent only when a person is needed

Auto-apply: yes

`vps-deploy` and the weekly `scaffold-drift-check` used to send "Host play
due" whenever the deployed scaffold was ahead of the applied one, which is
every Renovate scaffold bump, although the server applies most of them
itself that night. Both now ask `vps-host-apply --plan`, which makes the
same decision as the nightly apply (the upgrade notes through
`upgrading-notes.py plan`, the person-gate list, the inventory, the hold and
`host_auto_apply`). They alert only when the answer is not `auto`, and
otherwise write the status sentence to their journal. A checkout server, a
server with `host_auto_apply: false`, a held or failed apply, and a box
without `vps-host-apply` still get the alert. "Host play needs you" and
"Scaffold N commit(s) behind upstream" are unchanged.

**Operator actions.** None.

## 2026-12-06 — check-server-files warns about a volume with no backup

Auto-apply: yes

`check-server-files.sh` now lists the named volumes that the apps declare and
warns about each volume that no backup service covers. The warning never
fails CI; in a pull request it shows as an annotation on the app's compose
file. Nothing changes on a server.

After the pointer bump, read the warnings once. For a volume that holds data
worth keeping, add a backup service (docs/03, step 9). For a cache or a
volume rebuilt from git, add a line to `backup/exempt-volumes.txt` with the
volume's name and the reason (docs/14, "Backup coverage"). To see every
volume with its status, run
`python3 scaffold/scripts/server/check-backup-coverage.py --report`.

## 2026-12-06 — The pinned Ansible installs even where the system has the same version

Auto-apply: yes

The `host-apply` role installs the pinned ansible-core into a venv that can
see the system's Python packages. Where the system already had the same
ansible-core version, pip treated the wheel as installed and wrote no
`ansible-playbook` or `ansible-galaxy` into the venv, so the role failed at
the collection install. CI's Molecule test image gained ansible-core 2.21.7
on 2026-12-06 and failed this way. The role now passes `--ignore-installed`,
so the venv always gets its own copy. A server whose pin set is already
installed skips the step and sees no change.

**Operator actions.** None.

## 2026-12-06 — The Sveltia relay and the admin dashboard leave the scaffold

Auto-apply: yes

`docker/cms-auth/` (the retired Sveltia OAuth relay) and `docker/dashboard/`
(the opt-in admin hub, whose cards still linked retired pages) are removed.
No server repo includes either: servers run the Decap commit broker as their
own `apps/cms-auth/`, from `uppertoe/cms-auth`. Nothing on a server changes.

**Operator actions.** None. A server that had copied the dashboard into
`apps/dashboard/` and mounts `scaffold/docker/dashboard/www` must copy the
page into its own app before bumping the pointer.

## 2026-12-06 — Every value in `notify.env` and `deploy-trigger.env` is shell-quoted

Auto-apply: yes

The notify scripts and `deploy-trigger` source these files as shell, as
root. The ntfy, fallback and dead-man URLs, the priority and the numeric
settings in `notify.env`, and both values in `deploy-trigger.env`, are now
shell-quoted, as the tokens already were. A URL holding `&`, `;`, `$`, a
quote or a space now reaches `curl` unchanged instead of being run or split.
A plain URL or number renders exactly as before, and an unset URL stays
empty. The smoke test reads a quoted dead-man URL's host correctly.

**Operator actions.** None.

## 2026-12-06 — One Trivy scan per image; audit-vuln.yml runs vuln-scan.sh

Auto-apply: yes

`vuln-scan.sh` scanned each running image twice a day, once for the table
and once for the JSON. It now scans once, to JSON, and makes the table from
that JSON with `trivy convert` in a container that has no Docker socket and
no network. The reports, their names and the summary line are as before.
`audit-vuln.yml` copies the same script to the box and runs it with a state
directory of its own instead of repeating the scan inline, so the two can no
longer drift apart; it still alerts on any fixable CRITICAL and fetches the
same files into `reports/`. The script gains `NOTIFY=0`, which the audit
uses so that it sends its own alert rather than the daily one.

CI now runs the play on the box's ansible-core (2.21.7) and Python (3.12),
with `ansible/requirements.yml` pinned to the collection versions the box
installs. A laptop's `provision.sh` installs the same pins.

**Operator actions.** None. The daily Trivy container still mounts the
Docker socket to read the images; removing it is a separate decision.

## 2026-12-06 — A fresh Ubuntu 24.04 server keeps SSH through the first site play

Auto-apply: yes

A fresh Ubuntu 24.04 server runs sshd through `ssh.socket`. devsec's SSH
role masks and stops the socket, removes the link that ties `ssh.service`
to it, and then starts `ssh.service` without reloading systemd. systemd
still holds the old dependency on the masked socket, so the start fails and
nothing listens on port 22. The 2026-12-06 rebuild drill lost its server
this way during `site-first-run.yml`.

The `ssh-hardening` role now moves sshd to `ssh.service` before devsec runs,
in one command that reloads systemd, disables the socket and enables the
service. The running sshd keeps its listening socket throughout. A server
whose `ssh.socket` is already masked skips the step, so the running servers
see no change.

**Operator actions.** None. If a box was locked out by an earlier first run,
reboot it from the provider's console: sshd then starts as a plain service,
and the site play can be run again.
## 2026-12-05 — The log-export script and restore.sh read the tracked inventory

Auto-apply: yes

On a server whose inventory is tracked (`ansible/inventory.yml`, with the
secret variables in `secrets/host/vars.env.sops`):

- `scripts/server/aws-logs-setup.py` writes the new log-export key id and
  secret into `secrets/host/vars.env.sops` and sets `log_export_s3_uri` and
  `log_export_aws_region` as host variables in `ansible/inventory.yml`,
  keeping its comments. Commit both. A server still on `ansible/hosts` is
  handled as before.
- `set-app-secret.sh --host <variable>` sets one site-play variable in
  `secrets/host/vars.env.sops`, unseen. Names are lower case, and `ansible_*`
  and `vps_*` are refused.
- `restore.sh --from-sops` builds a temporary 0600 `ansible/hosts` from the
  tracked inventory and the host secrets, with the rebuild's access settings
  (docs/09), so it no longer needs `ANSIBLE_HOSTS_B64` in
  `secrets/recovery.sops`. Delete that `ansible/hosts` once the box serves.

Nothing changes on a server. `provision.sh` still reads `ansible/hosts`; a
first server writes it from `ansible/hosts.example` as before, then moves to
the tracked inventory with the docs/05 steps.


## 2026-12-05 — The server applies its own host layer; the inventory moves into the repo

Auto-apply: no — move the inventory into `ansible/inventory.yml` and `secrets/host/vars.env.sops`, then run one site play by hand

A release-tree server now applies the scaffold's host layer itself. Each
night at 13:10 UTC, `vps-host-apply` compares the applied scaffold with the
deployed one; when they differ and no entry in between says
`Auto-apply: no`, it runs `site-quick.yml` against the box from the
deployed release, first with `--check`, under a lock that every site play
now takes. A flagged entry, a failure or a missing inventory sends one
alert instead. `vps-conformance` checks the host against
`ansible/host-expectations.tsv` after each apply and weekly. The scaffold
also tags a dated release when CI passes on `main`. See docs/12.

The site play now carries a new role, `host-apply`, which installs a pinned
ansible-core in a root-owned venv, the lock helper, the apply and the
conformance check. Both site plays take the site-play lock first, so a play
fails to start while another holds it. A laptop checkout whose scaffold
predates this entry does not take the lock: bump the pointer in every
checkout you run plays from.

The apply never runs unattended over a change to SSH, PAM, sudoers, the
accounts, the Docker daemon or the firewall
(`ansible/host-apply-needs-person.tsv`), over a host-layer change with no
new upgrade note, or over a change to the inventory or the host secrets; it
checks SSH, Docker, admin's sudo and Caddy before and after, and keeps the
play's output out of the journal. While a play holds the lock, the
unattended upgrade and the daily AIDE check wait for it. The play records
the server repo commit it applied in `/var/lib/vps-site-applied-repo`, and
`notify.env` now shell-quotes the ntfy and dead-man tokens.

**Operator actions.**

1. Move the inventory into the server repo. Copy the host's variables from
   `ansible/hosts` into `ansible/inventory.yml`
   (`scaffold/ansible/inventory/inventory.example.yml` shows the shape), as
   host variables, with `deploy_user_public_key` and
   `deploy_admin_public_key` as the literal keys and `provision_data_class`
   set.
2. Move every secret variable (`notify_ntfy_token`, `notify_deadman_token`,
   `log_export_aws_access_key_id`, `log_export_aws_secret_access_key` and
   any other token or password) into `secrets/host/vars.env.sops`, one
   `name=value` line each. Add a `.sops.yaml` rule for `secrets/host/` that
   encrypts to the server key as well as the owner and recovery keys, then
   encrypt with `sops --encrypt --input-type dotenv --output-type dotenv`.
3. Run `bash scripts/check-server-files.sh --fix` to add the
   `check-inventory.sh` and `site-play.sh` shims, then
   `bash scripts/check-inventory.sh`, and commit. Push with `[skip ci]` in
   the last commit's message so that no deploy starts yet. The box's
   secrets renderer predates `secrets/host/` and refuses to deploy a commit
   that carries it, so the deploy has to wait for the play in step 4.
4. Run one site play by hand:
   `bash scripts/site-play.sh scaffold/ansible/site-quick.yml`. This installs
   the role and the new secrets renderer, and records the inventory host.
   Then start the deploy (`sudo systemctl start auto-deploy.service` through
   the admin alias, or `~/deploy` on a server in the default access mode)
   and confirm that the box serves the new commit. From the next deployed
   scaffold on, the server applies the host layer itself.
5. To keep the host layer manual on a server, set `host_auto_apply: false`
   in its inventory before step 4.

`secrets/recovery.sops` still carries the old `ansible/hosts` for a rebuild.
Refresh it once `ansible/inventory.yml` is in place, or leave it until
`restore.sh` reads the tracked inventory.

---

## 2026-12-05 — Stale assistant guidance fails the server-files check

`check-server-files.sh` now reads a server's `CLAUDE.md` and `AGENTS.md` and
fails on phrases from the retired model: plaintext `.env` files set to mode
600 on the server, `/opt/deploy` as a clone that pulls, `git pull
--recurse-submodules`, and the docs range `01`–`12`. An assistant reads that
file first and would otherwise write plaintext secrets on the server. The
check names each phrase and why it is stale.

Auto-apply: no — rewrite the named parts of CLAUDE.md (or AGENTS.md) for SOPS and the release tree, using server-instance-template's CLAUDE.md as the reference, before the bump's CI can pass.

**Operator actions.** Run `bash scaffold/scripts/server/check-server-files.sh`
after bumping the pointer. If it reports `stale:` lines, rewrite those parts
of the guidance and commit them with the bump; `--fix` cannot write a
server's own guidance.

## 2026-12-05 — The first-server path: setup.sh, a SOPS-aware provision.sh, and secrets kept out of view

`scripts/setup.sh` is a new checklist for a first server, with the steps that
need a person marked as such. `provision.sh` now provisions only servers that
keep their secrets in SOPS: after bootstrap it puts the server's age key into
`.sops.yaml`, re-encrypts `secrets/`, commits and stops until the commit is on
`main`; it makes the box's read-only deploy key before the clone; its
preflight lists every failed gate, `--dry-run` previews every stage, and DNS
for every site host is checked before the run. `--skip-bundle` and
`--force-bundle` are retired. The AWS setup scripts no longer print a secret:
the backup key goes into `secrets/backup/config.env.sops`, the log-export key
into the inventory (then sealed into `secrets/recovery.sops`), and the SES
settings into the gateway's SOPS file; `aws-ses-setup.py --ntfy-token` is
refused in favour of `--ntfy-token-stdin`. `set-app-secret.sh` refuses an app
with no `apps/<app>/` folder and gains `--root`, `--backup-config` and
`--recovery`. The smoke test warns when the dead-man receiver is an IP
address. See `docs/03-provisioning-a-server.md` and `docs/13-secrets.md`.

Auto-apply: no — run `bash scripts/check-server-files.sh --fix` to add the `scripts/setup.sh` shim, and commit it.

**Operator actions.** After bumping the pointer, run
`bash scripts/check-server-files.sh --fix` and commit the new
`scripts/setup.sh` shim. Nothing on the box changes until the next site play,
which only rewrites a comment in the notify defaults. If a script or a habit
of yours runs `set-app-secret.sh root <KEY>` or another name with no app
folder, use `--root <KEY>` instead; a new backup service with no app folder
needs `--create`. If a script passes `--ntfy-token` to `aws-ses-setup.py`,
pipe the token to `--ntfy-token-stdin` instead.

## 2026-12-05 — Each database dump is compared with its container's memory limit

After each database dump, `backup.sh` logs the dump's size beside the
database container's `mem_limit`, and sends a notice when the dump is half
the limit or more. `DUMP_MEMORY_WARN_PERCENT` in the backup `config.env`
changes the share, and `off` disables the check. The check never fails a
backup.

**Operator actions.** Re-run `site-quick.yml` to install the new
`backup.sh`. If a notice arrives, raise that database's `mem_limit` within
the data tier, or reduce what the database holds.

Auto-apply: yes

## 2026-12-05 — Memory-limit kills are reported, and Postgres is analysed after crash recovery

`vps-container-watch` now reads each running container's `memory.events`
and sends a notice when its `oom_kill` count rises, naming the container
and its memory limit. `vps-boot-check` runs `vacuumdb --all
--analyze-only` in every Postgres container whose log shows crash recovery
at this start, and says so in the "Rebooted OK" notice.
`BOOT_CHECK_PG_ANALYZE=0` in `notify.env` turns the second off.

**Operator actions.** Re-run `site-quick.yml` to install the new scripts.

Auto-apply: yes

## 2026-12-05 — First-party image owners come from `.scaffold-server.yml`

The image provenance check and the server's image-age alert no longer carry
a built-in list of GitHub owners. Both read `first_party_owners` from the
server repo's `.scaffold-server.yml` (owner names separated by spaces). If
the setting is absent, the provenance check uses the repository's own owner
and prints a note, and the image-age alert sends one notice that it has
nothing to watch. `notify_image_age_namespaces` now defaults to empty; an
inventory value still takes precedence.

**Operator actions.** Add `first_party_owners:` to `.scaffold-server.yml`,
listing every GitHub owner whose `ghcr.io` images this server runs as its
own, and commit it with the pointer bump. A server whose images all live
under the repository's own owner may leave it out. Then re-run
`site-quick.yml`, so that the image-age unit stops passing the old list.

Auto-apply: no — set `first_party_owners` in `.scaffold-server.yml`, then re-run `site-quick.yml`

## 2026-12-05 — Advice on short healthcheck start periods

The compose audit, in CI and on the box, now prints an `[ADVICE]` line (and
a GitHub warning in Actions) for each service Caddy reaches whose
healthcheck has no `start_period` or one under 60 seconds. The advice does
not fail the audit.

**Operator actions.** None. For each service the advice names, set
`healthcheck.start_period` to 60s or more unless the app answers its
healthcheck within a few seconds of starting.

Auto-apply: yes

## 2026-12-05 — AIDE exclusions may not cover binaries or system config

The baseline-hardening role now refuses to run when an entry in
`baseline_aide_exclude_paths`, including one an inventory adds, matches a
path in the new `baseline_aide_protected_paths` (binaries, libraries,
`/boot`, `/etc`, cron, dpkg's maintainer scripts and `authorized_keys`). The
scaffold's CI also checks timers and the audit rules, which changes nothing
on a server.

**Operator actions.** None unless the site play stops at "Refuse AIDE
exclusions that cover binaries or system config". If it does, remove or
narrow the exclusion it names in the inventory, then re-run the play.

Auto-apply: yes

## 2026-12-05 — The drift check reads the server's Renovate config

`check-server-files.sh` now fails when the server's Renovate config lets
Renovate edit a scaffold-managed workflow (each managed workflow with an
action reference must be listed in `ignorePaths`, or covered by a glob), or
when a rule matching digest updates sets `minimumReleaseAge` without
`"minimumReleaseAgeBehaviour": "timestamp-optional"`. The failure names the
file, the rule or path, and the line to add.

**Operator actions.** None for a server whose Renovate config already lists
the managed workflows. If the check fails after the bump, add the paths it
names to `ignorePaths` in `renovate.json5` and commit.

Auto-apply: yes

## 2026-12-05 — Server CI loads the routes in Caddy

Auto-apply: yes

Server CI gains a step, "Verify Caddy accepts the assembled routes", which
runs `scripts/server/check-caddy-adapt.sh`: the committed `Caddyfile` and
`.generated/caddy/apps.caddy` are assembled by `run-caddy.sh` in the pinned
Caddy, with no network, and adapted. A route that imports a snippet no file
defines (for example a static site's `import error_pages` on a server
without the site builder's `apps/orchestrator/orchestrator.caddy`) now fails
CI instead of stopping Caddy on the box. Nothing on the server changes. If
the new step fails on the bump, the server's routes would already have
stopped Caddy at its next restart: define the snippet it names or remove the
import, then re-render. Run it locally with
`bash scaffold/scripts/server/check-caddy-adapt.sh` (Docker needed).

## 2026-12-05 — A backup stops when its SQLite staging directory cannot be prepared

Auto-apply: yes

`backup.sh` copies each SQLite database into a staging directory
(`/var/lib/vps-backup/sqlite/<service>` by default) before restic reads it.
That step ran where errexit is suspended, so when the directory could not be
created the staging path came out empty, and the copy helper resolved an
empty path to the current directory. A test run on a laptop left a copy of
a test database inside the repository that way (#228). Run as root with the
same failure, the helper's destination would have been the live database
itself.

`backup.sh` now records a failure for the service ("SQLite staging directory
unavailable") when the directory cannot be prepared, and
`sqlite-snapshot.py` refuses an empty, relative or `/` staging directory and
any copy whose destination is the live database. A healthy server is
unaffected: root can always create the default directory.

**Operator actions.** None from the 2026-12-06 entry on, whose site play
installs the backup scripts. With a scaffold older than that, `site-quick.yml`
does not install them: run the server repo's `ansible/backup.yml` instead.


## 2026-12-04 — A gate for pages that need a person, not a network

Auto-apply: yes

The renderer accepts `import role_gate_person "<app>" "<role>"`, the
gateway's new static-site gate for pages that a person must sign in to read
even on a hospital computer. It counts as `role_gate` does in the manifest,
the route lint and `route-access.tsv`, where its row reads
`<app> <role> person`. With a second gateway enabled, the render now also
requires the catalogue's `(auth_gate_static)` and `(auth_gate_person)`
snippets, when present, to ask `{vars.scaffold_gateway}`. See
`docs/07-auth.md`.

**Operator actions.** None on bumping the pointer. Before a server's
`apps/auth/auth.caddy` uses `role_gate_person`, its gateway image must be
the release that sends `Remote-Reader` and honours `X-Auth-Require`;
otherwise the gate stays shut for everyone. Update the gateway first, then
copy the new catalogue snippets into `apps/auth/auth.caddy`, re-render and
commit.

## 2026-12-03 — Working on a server, and one SOPS setting at a time

Auto-apply: yes

`docs/16-working-on-a-server.md` gathers what a person or an agent needs to
change an app's settings or run a one-off command on a server: where the
settings live, how to tell a deploy has finished, the admin alias and
`docker exec`, and keeping secrets out of command lines. The new
`scripts/set-app-secret.sh` sets one value in an app's SOPS file from stdin
without printing it.

**Operator actions.** After bumping the pointer, run
`bash scripts/check-server-files.sh --fix` to add the `scripts/set-app-secret.sh`
shim, and commit it.

## 2026-12-03 — Caddy and the gateway go first for CPU

Auto-apply: no — set `cgroup_parent: vps-noswap-front.slice` on the gateway service in `apps/auth/docker-compose.yml`

Until now every container and every host job competed for the single vCPU at
the same weight, so a page from Caddy or a forward_auth check from the
gateway could queue behind a busy app, a site build, AIDE or a backup. The
existing `CPUWeight=20` on the backup and the other timers ranked them only
against their neighbours in `system.slice`; at the top level `system.slice`
and `vps.slice` (the containers) were equal, so a backup still took half the
vCPU whenever it collided with the apps. Three slices now set the order:

- `vps-noswap-front.slice` holds Caddy and the auth gateway at
  `CPUWeight=400` (`docker_front_cpu_weight`). It is a child of
  `vps-noswap.slice`, so the swap ban and memory ceiling are unchanged.
- `vps-batch.slice` drops to `CPUWeight=50` (`docker_batch_cpu_weight`).
- `background.slice` (common role, `CPUWeight=20`,
  `common_background_cpu_weight`) now holds the backup, backup-verify,
  restore drill, AIDE, unattended upgrades, log export, vuln scan, docker
  prune, the SQLite watch and the pending-updates check.

A weight only matters while the vCPU is contended, and reserves nothing.
Caddy and the gateway go ahead of the apps in the no-swap tier; against the
data tier (databases, and apps such as neverdrugs kept out of the no-swap
tier) the tiers compete at 100 each, as before.
`docker/caddy.base.yml` now names `cgroup_parent: vps-noswap-front.slice`, and
the compose audit accepts children of the no-swap slice for `web_no_swap`.

**Operator actions.**

1. In a server repo with the auth gateway, set
   `cgroup_parent: vps-noswap-front.slice` on the gateway service in
   `apps/auth/docker-compose.yml` (on markbot, on both gateways). Nothing
   else belongs in that slice.
2. Re-run `site-quick.yml` to install the slices and move the host jobs.
   Order does not matter: if the deploy recreates Caddy first, systemd
   creates the slice under `vps-noswap.slice` with the default weight until
   the play installs the unit.
3. Check it with `cat /sys/fs/cgroup/vps.slice/vps-noswap.slice/vps-noswap-front.slice/cpu.weight`
   (400), `cat /sys/fs/cgroup/background.slice/cpu.weight` (20) and
   `systemctl show -p Slice backup.service` (`background.slice`).

## 2026-12-03 — Backups give way to the apps

Auto-apply: yes

The hourly backup now runs at the lowest CPU priority and reads and writes at
no more than 10 MB/s each way (`IOReadBandwidthMax`/`IOWriteBandwidthMax` on
`backup.service`). The virtio disks use mq-deadline, which ignores the
existing `IOWeight`, so a large service's copy could hold the disk: on
prod-rch-vps a neverdrugs page load waited 6 s behind the copy of its own
databases. Two per-service settings are new:

- `BACKUP_INTERVAL_HOURS=N` backs a service up every N hours instead of every
  run; backup-freshness allows N + 2 hours before alerting.
- `BACKUP_EXCLUDE` now also stops the consistent SQLite copy of a matching
  database, not only the snapshot of the live file.

**Operator action:** the site play installs the unit and scripts. Consider
`BACKUP_INTERVAL_HOURS` and `BACKUP_EXCLUDE` for any service whose data is
large, slow-changing or regenerable.

---

## 2026-12-03 — Security updates install overnight

Auto-apply: no — on a busy server, run the play after that day's update run and its re-baseline have finished

Ubuntu installs its daily updates at 06:00 UTC plus up to an hour, which is
17:00–18:00 in Melbourne. Any package change then starts a full AIDE
re-baseline 20 minutes later, and on a single vCPU that held prod-rch-vps at
83–91% busy for half an hour every evening. Updates now install at 15:30 UTC
(02:30 AEDT, 01:30 AEST) plus up to 10 minutes. That is after the nightly AIDE
check, and the re-baseline finishes before the 17:00 UTC reboot window. Set
`common_apt_upgrade_schedule` and `common_apt_upgrade_random_delay` to change
it.

**Operator action:** none beyond the site play, which writes the timer drop-in.
Check it with `systemctl list-timers apt-daily-upgrade.timer`: the next run
should be at 15:30–15:40 UTC.

The timer catches up missed runs (`Persistent=true`), so on a running server
the play starts one update run straight away if the server's last run came
before the latest 15:30 UTC. Any package change then brings an AIDE
re-baseline 20 minutes later. On a busy single-vCPU server, run the play
after that day's 17:00–18:00 AEDT update and its re-baseline have finished;
the new schedule then has nothing to catch up. (Touching the timer's stamp
file does not prevent it: systemd keeps the last trigger time itself.)

---

## 2026-12-01 — Card roles for break-glass cards

Auto-apply: yes

A snippet may now name roles that only break-glass cards hold, with
`# scaffold-card-roles: <role> ...`, and guard exactly the pages a card
should reach with them, instead of giving a card the app's whole User role
(docs/07). The renderer writes `@card-role` lines to the app-roles manifest
and refuses a card role that is undeclared or is `user`; its paths may not
overlap any other role's. It also refuses any path with an empty, "." or ".."
segment. On every pull request, server CI compares who decides each path,
across every gateway's manifest, with the base: a path an ordinary role other
than user decided that a card role now decides fails, and a new card role is
flagged with its paths for review.

**Operator actions:** none until a snippet uses the marker. A snippet that
uses it needs a gateway release that reads `@card-role` (vps-scaffold-auth
#118 and later).

## 2026-12-01 — Renovate pull requests merge as soon as their checks pass

Auto-apply: no — add the server repository to the Renovate runner's list and delete any `RENOVATE_DISPATCH_TOKEN` secret

Renovate merges a pull request only during one of its own runs, and only when
the checks have already passed, so first-party image updates waited a day or
more and stalled from 10 November. The new managed workflow
`.github/workflows/renovate-automerge.yml` merges a Renovate pull request
that Renovate marked for automerge as soon as every check on it has passed,
then starts Deploy Ping. It uses the repository's own token; no secret is
needed.

For push to deploy (docs/04, "Push to deploy for a first-party app"), the
server repository is listed in the servers job of the fleet's Renovate
runner (`uppertoe/renovate-runner`, `renovate.yml`).

**Operator actions:** make sure the server repository is in that list. If it
holds the secret `RENOVATE_DISPATCH_TOKEN`, delete it; only app repositories
need it. A `vps-server` topic, if one was added, does nothing and can be
removed.

## 2026-12-01 — An alert when our own app images stop reaching the server

Auto-apply: yes

`vps-image-age` checks four times a day whether a newer build of any
first-party image (by registry namespace: `notify_image_age_namespaces`) has
waited more than `notify_image_age_hours` (6) without reaching the server,
and alerts through ntfy if so. Push to deploy brings a new image in about
fifteen minutes and Renovate's daily run catches the rest, so a late image
means the pipeline has stalled, as it did unnoticed from 10 November. The
sign-in gateway, pinned by hand after review, is excluded
(`notify_image_age_exclude`). It reads GHCR with the credentials docker
already uses.

**Operator actions:** re-run `site-quick.yml`. `sudo vps-image-age --dry-run`
prints the current state without alerting.

## 2026-11-30 — The daily AIDE check runs overnight and gives way to the apps

Auto-apply: yes

Ubuntu's packaged timer started the daily AIDE check between 12:50 and 14:50
AEDT, and on a single vCPU the scan slowed every app for most of an hour. The
check now starts at 14:30 UTC (01:30 AEDT, 00:30 AEST) with up to 30 minutes
of random delay, set by `baseline_aide_check_schedule` and
`baseline_aide_check_random_delay`. The check and the re-baseline both run at
idle CPU and disk priority, so any other process is served first. Override
the schedule per instance if the service serves a different region.

**Operator actions:** re-run `site-quick.yml`. If the play finishes after
14:30 UTC on a day whose check ran earlier under the old schedule, systemd
catches up with one check straight away; at idle priority it does not slow
the apps.

## 2026-11-29 — A second gateway for another domain

Auto-apply: no — re-render and commit `.generated`, and change `apps/auth/auth.caddy` before enabling a second gateway

A server can now run a second sign-in gateway for a domain that is managed
apart from the others, in an app folder `apps/auth-<name>/` whose snippet
carries `# scaffold-gateway-domains: <domain>`. docs/07, "A second gateway
for another domain", describes the setup.

The renderer now writes `vars scaffold_gateway <service>:8080` into every
site block, naming the gateway of that site. On a server with one gateway
every site names `auth:8080`, and nothing else in the bundle changes.

Operator actions:

1. Re-render and commit `.generated` (`bash scaffold/docker/render-caddy-routes.sh`).
   CI fails on drift until you do.
2. On a server with one gateway, nothing else is needed. You can change the
   guard catalogue now or later, as in step 3. Once the catalogue is
   changed, CI's role guard check also tests that each site asks its own
   gateway.
3. Before you enable a second gateway, change one line in
   `apps/auth/auth.caddy`. In the `(auth_gate_role)` snippet, replace
   `reverse_proxy auth:8080 {` with `reverse_proxy {vars.scaffold_gateway} {`.
   The renderer refuses a second gateway while the catalogue still names
   `auth:8080`. The gateway's end-to-end suite (`gateway_chain`) needs a
   `gateway_ref` whose `e2e/Caddyfile` sets `vars scaffold_gateway` on each
   site, so leave this line unchanged until such a gateway commit exists.
4. In an app's `.env`, `GATEWAY_MEMBERS_URL` should read
   `http://auth-members:8081`. The older `http://auth:8081` in docs/04 was
   wrong, because the gateway's members listener answers only on the
   `auth-members` addresses.

No host play is needed.

---

## 2026-11-27 — CI uses fewer Actions minutes

Auto-apply: yes

The secret scan now runs inside CI's Static Checks job on every push and pull
request, and `secret-scan.yml` keeps only the weekly and on-demand runs. The
gateway suite runs only when `apps/auth/`, `.scaffold-server.yml`, the CI
caller or the scaffold pointer changes. A merge to main is not scanned again
by Container Security when its pull request's scan passed, and
`container-security.yml` now grants `pull-requests: read` and `checks: read`
so the scan can see that. Together these cut about 40% of the minutes a busy
server bills.

**Operator actions:** none beyond the usual
`check-server-files.sh --fix`, which rewrites `secret-scan.yml` and
`container-security.yml`.

---

## 2026-11-27 — The older guards are refused, and route-groups.tsv is gone

Auto-apply: no — replace `apps/auth/auth.caddy` with the role guards, remove `ROUTE_GROUPS_FILE`, re-render and commit

The renderer now refuses any import of an older guard: `protected` and its
`protected_*` forms, `auth_gate` and its variants, and every `*_gate` or
`*_redir` snippet other than `role_gate` and `role_redir`. The error names
the file, the line and the snippet. The gateway has decided by app role alone
since its release 7360625, and it refuses a request that carries
`X-Auth-Policy`.

The renderer no longer writes `.generated/caddy/route-groups.tsv`, and it
removes a copy left by an older scaffold. The `# scaffold-groups:` marker and
the `@pending` line are retired, `route-access.tsv` lists only `roles` and
`public` rows, and a `# scaffold-app:` marker on a site with no role guard is
refused. `ci-forward-auth-test.sh` now tests the `(role)` snippet, so a
server's `apps/auth/auth.caddy` must define it, and it fails unless
`strip_client_identity` deletes a client's `Remote-Groups` and `Remote-Name`.

In a site with a guard, an `import` now counts as serving, because a snippet
can wrap a proxy: a block whose import is not a role guard, a strip snippet
or `error_pages` needs a guard or an open-path marker. A hand-written
`import auth_gate_role` must follow `import strip_client_identity` in the
same `route` block.

**Operator actions:** in each server repo, replace `apps/auth/auth.caddy`
with the role guards and strip snippets from the gateway's
`deploy/auth.caddy` (vps-scaffold-auth #98 or later, whose
`strip_client_identity` deletes `Remote-Name`), keeping any server-specific
snippets. Remove
`ROUTE_GROUPS_FILE` and its mount from `apps/auth/docker-compose.yml`, then
re-render and commit with `git add -A .generated`, so that the old
`route-groups.tsv` is removed too. Nobody is signed out. A server that no
longer uses an older guard keeps the same access, which a comparison of
`route-access.tsv` and `app-roles.tsv` before and after confirms.

---

## 2026-11-18 — A site guarded by roles may be public apart from its protected sections

Auto-apply: no — give each handle nested beside a guard import its own handle with the guard inside it

In a site guarded by app roles, the renderer now accepts an open-path marker
on the catch-all `handle` when the marker names the whole site, as
`# scaffold-lint: open-path -- /*: <reason>` (or `*`). The manifest then
holds `@open<TAB><app><TAB>*<TAB><reason>`, and the guarded handles still
decide their own paths. A catch-all marker that lists any other paths, and an
open-path marker at the top level of the site, are still refused.
`check-routes.sh` asks for a made-up path under the open `*` and fails if it
is sent to sign in. docs/07 "A public site with protected sections" gives
the shape.

With the catch-all open, a guarded exact path such as `/guidelines` must be
paired with `/guidelines/*` under the same role, or the render fails.
`check-routes.sh` now also asks for a path below every exact guarded path,
such as `/guidelines/scaffold-route-check`, and expects it to be sent to sign
in.

The render now also fails on a `handle`, `handle_path` or `invoke` nested
inside a handle guarded by a role, because Caddy runs it before the gate. The
route lint no longer counts a guard snippet in an enclosing handle as
covering a nested `handle`, for the same reason; a guard inside a `route`,
and a `forward_auth`, still cover what is nested beside them.

**Operator actions:** none for RCH, MCH and markbot, whose snippets render
unchanged. A server repo with a handle nested beside a guard import must give
those paths a handle of their own with the guard inside it. The gateway
already reads an open `*` line.

---

## 2026-11-18 — Roles can be declared before the switch; two more role guards

Auto-apply: yes

A site still on the older guards may now name its app with
`# scaffold-app: <app>` and carry the `scaffold-roles`, `scaffold-app-label`
and `scaffold-card-pages` markers. `app-roles.tsv` then lists the app's roles
with a `@pending` line and no paths, so that roles can be assigned on the
gateway before the site moves to role guards. The older guards render as
before, and `apps.caddy`, `route-access.tsv` and `route-groups.tsv` change only
by the marker lines. Markers without `# scaffold-app:` on such a site are still
refused. On a site that has role guards, `# scaffold-app:` must name the
guards' app.

The renderer also recognises `import role_gate "<app>" "<role>"`, for a site
that serves files itself, and `import role_redir "<app>" "<role>" "<target>"`,
which redirects once the person is admitted. Both count as role guards
everywhere `import role` does, including the `roles` rows that
`vps-deploy-probes` reads. docs/07 "Declaring roles before switching" and "A
site that serves files or redirects" describe both changes.

**Operator actions:** none for a server that adds no new markers or guards;
the rendered files do not change. Add `# scaffold-app:` only on a gateway
image that reads the `@pending` line, because an older gateway skips the line
and shows the app as one with no paths. Before using `import role_gate` or
`import role_redir`, copy both snippets from the gateway's `deploy/auth.caddy`
into the server repo's copy, from a gateway release that defines them.

---

## 2026-11-16 — The renderer writes the member-readers manifest

Auto-apply: no — re-render and commit `.generated`

`render-caddy-routes.sh` now writes a sixth file,
`.generated/caddy/member-readers.tsv`, which lists the groups each app may
read from the gateway's members endpoint, one `<app><TAB><group>` line each.
The renderer takes the groups from every `# scaffold-members:` marker in an
enabled app's snippets, so the marker is now the one place an app's groups
are entered. A group name must match the gateway's grammar,
`^[a-z0-9][a-z0-9_-]*$`. The renderer refuses any other name, a marker that
names no group, and the base roles `admin`, `user` and `guest` in any case.
When no app has a marker, the file holds only its header.

**Operator actions:** after bumping the pointer, re-render and commit
`.generated` (step 2 above), or the drift check fails on the new file. To
let the gateway read the file, mount it in `apps/auth/docker-compose.yml` at
`/etc/vps-auth/member-readers.tsv` with `:ro` and set
`MEMBER_READERS_FILE=/etc/vps-auth/member-readers.tsv` (docs/04 "An app that
reads group members"), on a gateway image that reads `MEMBER_READERS_FILE`.
Once the gateway reads the file, `MEMBER_READERS` can be removed from
`apps/auth/.env`; the gateway takes the union of the two, so leaving it in
place does no harm. Each app's `MEMBER_READER_TOKEN_<APP>` stays as it is.

---

## 2026-11-12 — The renderer writes the app-roles manifest

Auto-apply: no — re-render and commit `.generated`

`render-caddy-routes.sh` now writes a fifth file, `.generated/caddy/app-roles.tsv`,
the manifest of every app guarded with `import role "<app>" "<role>" <upstream>`.
The gateway reads it as `APP_ROLES_FILE`. Until an app is migrated to role
guards the file holds only its header, and every other rendered file is
unchanged. The renderer refuses a site that mixes `import role` with the older
guards, and docs/07 "Protecting an app with roles" lists the markers and the
other refusals. `route-access.tsv` lists a role guard as a `roles` row, and
`vps-deploy-probes` treats that row as a gate. `docker/check-routes.sh`
requests every path in the manifest without signing in and reports each path
that does not answer as the manifest declares.

**Operator actions:** after bumping the pointer, re-render and commit
`.generated` (step 2 above), or the drift check fails on the new file. The
auth service reads the manifest only once `apps/auth/docker-compose.yml`
mounts it at `/etc/vps-auth/app-roles.tsv` and sets
`APP_ROLES_FILE=/etc/vps-auth/app-roles.tsv`; that change belongs with the
first app migrated to role guards. `vps-deploy-probes` learns the `roles` row
at the next site play.

---

## 2026-11-06 — A failed probe set rolls the deploy back when no image or hook changed

Auto-apply: no — decide `deploy_probe_rollback` in the inventory before the play

Under the release tree, `vps-deploy` now undoes a deploy whose acceptance
probes fail, provided the deploy changed no image and no `apps/*/deploy.sh`
file. It switches
`/opt/deploy` back to the previous release, brings it up, runs the probes
against it, records it as the deployed commit and holds the failed commit, so
the hourly `auto-deploy` does not bring that commit straight back. One alert,
`Deploy probes failed: rolled back to <commit>`, names the failing hosts,
says that the previous release is live again and whether its probes passed,
and ends with how to resume: automatic deploys skip the failed commit until a
new commit reaches the branch, and `sudo vps-release unhold` lets them deploy
the same commit again once the cause has been fixed outside the repo. The
deploy still exits non-zero, so `auto-deploy` records the failure as before.

A deploy that changed an image or a hook is never rolled back automatically,
because a migration may have changed data the previous release cannot read; it
stays live, and the alert gives the reason. So is a redeploy of the commit
already live. The rollback therefore covers routes, configuration and secrets,
and an image bump stays alert-only. The checkout layout
(default-mode servers) stays alert-only as well, and its alert says that
automatic rollback needs the release tree. docs/15 "Automatic rollback" and
docs/05 "Acceptance probes" have the detail.

**Operator actions:** none. The behaviour arrives with the site play that
installs the new wrapper and writes `PROBE_ROLLBACK=1` to
`/etc/vps-scaffold/release.env`. A server that should keep every failed
deploy live sets `deploy_probe_rollback: false` in its inventory before that
play. After an automatic rollback, fix the cause and push; if the cause was
outside the repo and the same commit should go out again, run
`sudo vps-release unhold` and the next `auto-deploy` run deploys it.

---

## 2026-11-04 — Deploys end with acceptance probes against the local Caddy

Auto-apply: no — list any site whose DNS the box does not yet serve in `deploy-probes.skip`

After `docker compose up --wait` has reported the containers healthy, both
deploy entrypoints (`vps-deploy`, and the default-mode `./deploy`) now run
`vps-deploy-probes`. It reads the release's `.generated/caddy/route-access.tsv`
and asks the local Caddy for the root of every site: a gated site must send
`302` to the gateway's `/login` page, with and without a forged
`Remote-Email` header; a public site must answer below 500 (a root with no route answers 404 by design); nothing may
answer 5xx or fail to answer. A failed probe prints the failing hosts, sends
one `vps-notify` alert, and makes the deploy exit non-zero, so `auto-deploy`
records the failure and its `OnFailure` alert fires. The deploy stays live
and nothing is rolled back; rolling back remains the operator's decision
(`sudo vps-deploy --rollback` under the release tree). docs/05 "Acceptance
probes" has the detail.

**Operator actions:** none beyond the site play that installs the probes. Be
aware of the new failure mode: a deploy can now report failure after its
containers are up and serving. The alert names the hosts; the deploy log
(`journalctl -u auto-deploy`, or the terminal of a hand-run deploy) has each
probe's answer. A site whose DNS the box does not yet serve, so that Caddy
holds no certificate for it, is listed with a reason in `deploy-probes.skip`
at the root of the server repo and committed.

---

## 2026-11-04 — Documentation brought into line with restricted mode, SOPS and the release tree

Auto-apply: no — bring the compliance pack up to date with the templates

No code lands with this entry. The docs now describe the platform as it runs:
the rebuild and LTS runbooks say that `restore.sh` and `provision.sh` assume
default mode and a checkout, docs/04 and docs/07 say where a secret is changed
on a SOPS server (`sops` on the laptop, never `.env` on the box), docs/12
says that Renovate bumps the pointer, docs/11 freezes `deploy-trigger.service`
as well as the timer, and the compliance templates cite SOPS, TOTP-on and
restricted mode as the controls.

**Operator actions:**

1. `restore.sh` now stops when the recovered inventory sets
   `deploy_restricted_mode` or `deploy_release_tree`. For a rebuild, set both
   to `false` with `ansible_user=deploy`, complete the drill, then restore
   the settings and run `site-quick.yml` as `admin` (docs/09).
2. In each server repo's `compliance/` pack, re-read control-matrix rows 5,
   16, 24 to 27 and the incident-response recovery section against the
   updated templates, and bring the filled copies up to date.

---

## 2026-11-04 — Ansible corrections from the 2026-11-03 review

Auto-apply: no — remove outer quotes from `deploy_allowed_signers` in the inventory before the play

**The CIS L2 audit ruleset now follows `baseline_cis_l2_audit_rules`.** The
task that copied `cis-l2-audit.d/*.rules` into `/etc/audit/rules.d/` ran on
every host; it now runs only where the flag is true, and a host with the flag
false (the default) has those files removed on its next site play. Rules
already loaded under the immutable flag (`-e 2`) stay in the kernel until the
host reboots, so such a host keeps auditing setuid executions until then.
Hosts that set the flag true (the RCH and MCH servers) see no change.

**`deploy_restricted_mode` has left the playbook `group_vars/all.yml`.** Its
default of false lives in the deploy-user and docker role defaults, so an
inventory may now set it in `[servers:vars]` as well as per host. A host var
keeps working unchanged. The refusal to narrow deploy's sudo from the deploy
account now reads the account that invoked sudo (`SUDO_USER`), since the
plays gather facts as root.

**The play refuses a string-valued `deploy_allowed_signers` or
`deploy_github_webflow_fingerprints`.** An INI value wrapped in outer single
quotes is read as one string, and the trust store rendered from it refused
every operator-signed deploy (prod-mch-vps, 2026-08-18). Write the list
without outer quotes (docs/05).

**`audit-docker.yml` clones docker-bench-security at a pinned commit** and
passes the trusted docker users derived from the access model; the JSON
report is now fetched from the path the tool writes. Renovate proposes a
pull request when upstream moves; it is not automerged.

**Smaller corrections, no action needed:** `vps-panic-guard-stable.timer` is
templated from `notify_panic_guard_stable_min`; the never-read SSH MACs
drop-in under `sshd_config.d` is removed (the MACs come from devsec's
`ssh_macs` in `sshd_config` itself); the duplicate `INACTIVE=30` task is
gone; the home-directory permission passes run the chmod as the owning
account; the site plays record the scaffold commit from
`/opt/deploy/.release` under the release tree; turning
`host_vm_overcommit_memory_enabled` off removes the sysctl; the log export
takes its "newer than" mark at the start of a run; `vps-deploy` reads
`deploy_verify_signature` through `| bool`. Ports removed from the
`firewall_allowed_*` lists still keep their ufw rules; delete those by hand
(`sudo ufw delete allow <port>/<proto>`).

**Operator actions:**

1. Re-run the site play. On a host without `baseline_cis_l2_audit_rules`,
   reboot in a maintenance window if you want the removed L2 rules out of
   the running kernel.
2. If an inventory carries `deploy_allowed_signers` in outer single quotes,
   remove the quotes before the play (it would otherwise fail with the
   reason).

---

## 2026-11-04 — CI checks what the docs say it checks

Auto-apply: no — re-render, add the open-path markers the render reports, and commit

From the 2026-11-03 review, batch 3 (docs/14 "The check", docs/08 "Container
CIS Docker §5 controls").

**The workflow callers pass one named secret instead of `secrets: inherit`.**
`check-server-files.sh --fix` rewrites `ci.yml` and `container-security.yml`
as it does on every bump; the callers now pass `GHCR_READ_TOKEN` alone, and
the shared workflows run with the repository's own token where it is not set.

**The compose smoke now checks the CIS Docker section 5 block as declared.**
Every service in the resolved compose config is held to the same controls
and the same `ansible/audit-exceptions.yml` register as `audit-compose.yml`
applies on the host, so a pull request fails where the host audit would have.
A server whose host audit is clean passes unchanged; one with an open finding
sees it in CI from this bump and either fixes the compose file or records
the exception. A service without `user:` fails the non-root control unless
CI has pulled its image; declare `user:` explicitly.

**The route lint treats the site block as the outermost frame.** A
`reverse_proxy`, `file_server` or `respond` written at the top level of a
site whose guard sits only inside a `handle` now needs a guard or an
open-path marker beside it, as a `handle` would. The orchestrator's
`hooks.{$DOMAIN}` site ends in a bare `respond 404` after its guarded and
marked handles; add the marker on the line above it, for example
`# scaffold-lint: open-path -- /*: every other path is answered 404`, then
re-render the bundle and commit `.generated/`.

**The drift check refuses three things `--fix` cannot write.** A
`.gitignore` line below the canonical block that un-ignores a secret path, a
workflow the manifest does not name that runs on `pull_request_target`, and a
`.scaffold-server.yml` value the shared CI cannot act on (anything but
`true`/`false`, a `gateway_ref` that is not a 40-character commit, an unknown
key). Each is reported with the line; correct it by hand.

**Operator actions:**

- Bump the pointer, run `bash scaffold/scripts/server/check-server-files.sh --fix`
  and `bash scaffold/docker/render-caddy-routes.sh`, add the open-path marker
  above any top-level `respond 404` the render reports, and commit.
- No host play is needed for this entry. `vuln-scan.sh` is reinstalled by the
  next `site-quick`; from then on a run in which any image could not be
  scanned exits non-zero (the unit's failure hook notifies) instead of
  reading as clean, and `summary.txt` carries `SCANNED=` and `FAILED=` counts.

---

## 2026-11-04 — Whole files in SOPS: the renderer carries a key or a user list, not only env files

Auto-apply: yes

A secrets file whose name does not end in `.env.sops` is now a whole file
(docs/13 "Whole files"): `vps-secrets-render` decrypts it with sops' binary
type and writes it byte for byte to its mirrored path, mode `0600`, below a
subdirectory of its app (`apps/<app>/<dir>/<file>`). The deploy's
world-readable permission pass skips these files, the release tree's bind
check accepts a bind of one, and a rendered whole file whose secrets file has
left the repo is removed at the next render (the record lives in
`/var/lib/vps-secrets-render/`, root-only). A secrets file that would be
rendered over a tracked file is refused by CI, by the wrapper and by
`vps-release`. `check-secrets-encrypted.sh` accepts the binary document.

**Operator actions:**

1. Re-run the site play (`site-quick.yml`) to install the new renderer,
   wrapper and `deploy` script. Nothing changes until a whole-file secret is
   committed.
2. To carry a file this way, encrypt it on the server with
   `sops --encrypt --filename-override secrets/<path>.sops --input-type binary --output-type binary <path>`
   and commit the ciphertext as `secrets/<path>.sops`; the file must not be
   tracked itself. The container that mounts it must run as the rendered
   file's owner (the deploy account in checkout mode, root under the release
   tree), because the file is `0600`.

---

## 2026-11-03 — Restricted mode requires the release tree and the signature gate; the wrapper refuses rewinds

Auto-apply: no — add `deploy_release_tree` or `deploy_restricted_checkout_ok` to each restricted host's inventory

From the 2026-11-03 review (docs/05 "The Repo-to-Root Trust Boundary").

**The site play now refuses `deploy_restricted_mode: true` unless
`deploy_release_tree: true` and `deploy_verify_signature: true` are set.** A
server still on the checkout layout must either adopt the release tree
(docs/15) or set `deploy_restricted_checkout_ok: true` for the transition;
one without the gate must set it up (docs/05) or set
`deploy_restricted_unsigned_ok: true`. The play also refuses to narrow
deploy's sudo while connected as the deploy account, and creates the admin
account before it narrows deploy.

**The deploy account's sudoers allows the bare `vps-deploy` only.** `~/deploy`
is unchanged; `--rollback` and the new `--allow-rewind` are run by the admin
account with `sudo`.

**Rewind guard, both modes:** root records the last deployed commit in
`/var/lib/vps-deploy/last-deployed` and refuses a HEAD that does not descend
from it. A deliberate deploy of an older commit (a revert is the normal
route) needs `sudo vps-deploy --allow-rewind` as admin; `--rollback` is
exempt. The first deploy after the upgrade records without checking.

**Checkout layout hardening** (no action): explicit git directories, a
repository-configuration deny list, no attributes file under `.git`, and
the permission passes run as the deploy account. A checkout whose
`.git/config` sets `core.worktree`, any `filter.*`, `include.*`,
`core.hooksPath` or similar key is refused until the key is removed
(`vps-git config --unset <key>`). `vps-git-heal` no longer passes paths
through `xargs`.

**Operator actions:**

1. Add `deploy_release_tree=true` (after reading docs/15) or
   `deploy_restricted_checkout_ok=true` to each restricted host's inventory
   before the next site play.
2. Re-run the site play.
3. Tell anyone who runs `./deploy --rollback` as deploy that it is now
   `sudo vps-deploy --rollback` as admin.

---

## 2026-11-03 — The recovery bundle retires on SOPS servers; the deploy installs /etc/restic from secrets/backup/

Auto-apply: no — move the restic configuration into `secrets/backup/` and compare the service files before the next deploy

On a server whose repo carries `secrets/recovery.sops`, the smoke test now
passes the recovery check as "held in SOPS", `provision.sh` skips the bundle
stage, and `make-recovery-bundle.sh` does nothing unless `FORCE_BUNDLE=1`.
`restore.sh --from-sops <new-ip>` rebuilds such a server from the repo and
the owner or recovery age key (docs/09). Servers without SOPS keep the bundle
path unchanged.

The renderer (`vps-secrets-render`) now takes `--restic-dir`, and both deploy
paths pass `/etc/restic`: when the repo carries `secrets/backup/config.env.sops`
the rendered backup set is installed there, root-only, and a service file
under `/etc/restic/services/` that the repo no longer names is **removed**, so
a retired service stops being backed up. A repo without `secrets/backup/`
leaves `/etc/restic` alone.

**Operator actions:**

1. Re-run the site play to install the new wrapper and renderer.
2. If the restic configuration is still only on the box, move it into
   `secrets/backup/` (encrypt `/etc/restic/config.env` and each
   `/etc/restic/services/*.env` on the box with `sops` and commit the
   ciphertext; docs/13 "Adopting on a server"). Until then the smoke test
   warns that `/etc/restic` is hand-managed.
3. Before the first deploy after step 2, compare `/etc/restic/services/` with
   `secrets/backup/services/`: any service file missing from the repo is
   deleted by that deploy. Add it to the repo first if it should stay.
4. If `secrets/recovery.sops` still carries a `RESTIC_ETC_TGZ_B64` tarball
   from the interim layout, drop it once `secrets/backup/` is in place.

---

## 2026-11-03 — The release tree (opt-in): root fetches, verifies and exports each deploy

Auto-apply: yes

**Nothing changes until you opt in.** With `deploy_release_tree: true` in the
inventory, the next site play installs `vps-release`, copies the read-only
deploy key to `/etc/vps-scaffold/deploy-key`, pins GitHub's host key and
writes `/etc/vps-scaffold/release.env`. The deploy after that exports the
verified commit into `/opt/deploy-releases/<commit>`, renames the old checkout
to `/opt/deploy-legacy` and makes `/opt/deploy` a link to the release. See
`docs/15-release-tree.md`.

**Before opting in:**

1. Every file the running stack reads from `/opt/deploy` must be tracked, and
   no container may write into `/opt/deploy`. The play checks this and lists
   any offending bind mount.
2. In restricted mode, set `deploy_repo_url` and `deploy_verify_signature:
   true` in the inventory; the play refuses the release tree without them,
   because root must not deploy whatever a URL read from the deploy account's
   checkout serves. In default mode, set `deploy_repo_url` if the checkout's
   `origin` is not the server repo's GitHub URL.
3. Move any hand-placed file out of `/opt/deploy` (into SOPS, a volume, or
   elsewhere): a release contains only what git tracks.
4. The read-only deploy key must exist at `/home/deploy/.ssh/github-deploy`
   (`deploy_release_key_source`); the play copies it to
   `/etc/vps-scaffold/deploy-key` for root's fetches.

**After the first release deploy:** `sudo vps-deploy --rollback` as admin
switches back to the previous release; `sudo vps-git log` reads root's
mirror; remove `/opt/deploy-legacy` once the server has deployed cleanly from
releases.

---

## 2026-11-03 — A deploy recreates only what changed

Auto-apply: yes

**What lands automatically on the next `site-quick.yml`:** `vps-deploy`,
which every automatic deploy and every restricted-mode or release-tree
`./deploy` runs, no
longer runs `docker compose up --force-recreate` for the whole stack. Compose
recreates a container itself when its image, definition or environment (env
file contents included) changed; the wrapper additionally recreates the
services whose bind-mounted repo files changed in this deploy (the Caddy
bundle and route tables, `sites.yaml`, custom terms, override images), found
from the resolved compose config. A deploy of a small change therefore starts
one or two containers, not twenty, and a slow starter no longer misses its
health deadline because every other app is starting beside it (prod-rch-vps,
2026-11-02, 02:29Z and 22:16Z).

**What to check:** a hook that relied on the full recreate (none known) must
recreate its own service. A file read once at start-up that is NOT
bind-mounted from the repo is unaffected, as before. A hand-run `./deploy` on
a default-mode server in the checkout layout does not go through the wrapper
and still recreates every container.

---

## 2026-11-02 — Digest freshness resolves private images and closes its issue; empty comment lines in secrets

Auto-apply: yes

**What to do in each server repo:** `bash scripts/check-server-files.sh --fix`
after the bump; the canonical `digest-freshness.yml` is report-only, opens or
updates a drift issue and closes it when the pins are fresh again, and passes
`GHCR_READ_TOKEN` (or the repo token) so private first-party images resolve. A
server-specific copy is no longer needed for that.

`check-secrets-encrypted.sh` now accepts an empty comment line (`#` alone or
with spaces), which SOPS leaves unencrypted; a comment with content must still
be encrypted.

---

## 2026-11-02 — Server tooling moves into the scaffold; servers keep shims and call reusable workflows

Auto-apply: no — edit `.scaffold-server.yml` for this server

**What to do in each server repo (one-off, after bumping the pointer):**

1. `bash scaffold/scripts/server/check-server-files.sh --fix`. This writes the
   `scripts/` shims over the old script copies, the three workflow callers
   (`ci.yml`, `container-security.yml`, `secret-scan.yml`) pointing at this
   commit, the identical shared files, and seeds `.scaffold-server.yml`.
2. Edit `.scaffold-server.yml`: `gateway_chain`, `gateway_ref`,
   `image_provenance`, `secrets_sops` for this server.
3. Delete `scripts/lib/` (it now lives in `scaffold/scripts/server/lib/`) and
   any server-only copy of a script the manifest names. Keep server-only
   scripts that are not in the manifest.
4. Review `.gitignore`: the canonical block is prepended if it was not present
   verbatim; keep this server's own lines (for example whether `compliance/`
   is tracked) below it.
5. `git add -A && git commit`. CI now runs `check-server-files.sh` first and
   fails on drift.

**What this changes:** `docs/14-server-tooling.md`. The checks themselves are
the union of what the server repos ran: the template's `concurrency` blocks,
the RCH server's gateway suite, provenance step and private-registry login,
and the SOPS encryption check, each switched by `.scaffold-server.yml`.

---

## 2026-11-02 — The renderer sorts in one collation; the deploy wrapper waits for AIDE

Auto-apply: no — re-render and commit `.generated`

**What lands automatically on the next `site-quick.yml`:**

- `vps-deploy` waits for `dailyaidecheck.service` and `aide-rebaseline.service`
  as it already waits for apt and the backup, because containers recreated
  while the AIDE scan holds the CPU miss their health deadline and fail the
  deploy for no fault of their own.
- The "Containers not Up" listing after a failed deploy no longer names
  one-shot init containers that exited cleanly.

**What to do in each server repo:**

- `render-caddy-routes.sh` now sets `LC_ALL=C`, so a render made on a Mac
  matches the one CI makes. Re-render once after bumping the pointer and
  commit `.generated/` if it changes; from then on no `LC_ALL` prefix is
  needed on either machine.

---

## 2026-11-02 — Deploy checks run as root against a copied index; checkout self-heal; web-flow key allow-list

Auto-apply: no — replace `deploy_github_webflow_fingerprint` with the list `deploy_github_webflow_fingerprints` in the inventory

**What lands automatically on the next `site-quick.yml`:**

- `vps-deploy` compares the working tree with HEAD, the `scaffold` submodule
  with the commit HEAD records, and each hook's trackedness, all as root under
  an isolated git configuration and a private copy of the index. The deploy
  account's own git configuration is no longer consulted for any decision, and
  no root-side read writes to the deploy-owned repository.
- `auto-deploy` and `vps-deploy` first run `vps-git-heal`, which hands back to
  the deploy account anything under `/opt/deploy/.git` that a hand-run root git
  left root-owned, and announces the repair over ntfy. A `sudo git status` in
  the checkout therefore no longer blocks the next deploy.
- `vps-git` is installed for administrators: `vps-git <args>` runs git in the
  checkout as the deploy account. Use it instead of `sudo git -C /opt/deploy`.
- The GitHub web-flow trust anchor is now an allow-list of primary
  fingerprints. Only allow-listed keys are imported and any other key already
  in `/etc/vps-scaffold/gnupg` is deleted, which retires GitHub's expired 2017
  key on existing hosts.

**Operator actions:**

- If your inventory sets `deploy_github_webflow_fingerprint` (singular), replace
  it with the list `deploy_github_webflow_fingerprints`. The default lists only
  the fingerprint GitHub publishes for its current web-flow signature,
  `968479A1AFF927E37D1A566BB5690EEEBB952194`.

---

## 2026-11-02: Open paths beside a gate must be declared; the access-log filter covers percent-encoded tokens and Location

Auto-apply: no — add the open-path markers the render reports and commit `.generated/caddy`

**What lands automatically on the next render and deploy:**

- The Caddy route renderer requires a marker on every open path of a gated
  site. Inside a site that has a guard, a `handle`, `handle_path` or `route`
  block that serves something itself (`reverse_proxy`, `file_server` or
  `respond`) must be guarded or carry
  `# scaffold-lint: open-path -- <paths>: <reason>` inside the block or on the
  comment line above it. The marker becomes a `public` row in
  `route-access.tsv`, so the auth service's "who can reach what" table shows a
  public QR view, a webhook, a calendar feed or an office-network door beside
  the gate it sits next to. See `docs/04-server-repo.md`.
- The access-log token filter also recognises a token whose delimiters are
  percent-encoded (the login redirect carries the asked-for URL inside its
  `rd=` value) and is applied to the `Location` response header. The change
  is in the per-site log block the renderer stamps and in the default logger
  block `run-caddy.sh` assembles; nothing to configure.

**Operator actions:**

1. Before bumping the pointer, run the renderer in the server repo
   (`bash scaffold/docker/render-caddy-routes.sh`) and add the marker to each
   block it reports, then commit the re-rendered `.generated/caddy`. A site
   that already carries `# scaffold-lint: public` for a path inside its block
   can replace that line with the `open-path` marker, which carries the paths
   as well as the reason.

---

## 2026-11-02 — zram swap tier; a data tier and one ceiling for the whole estate; quieter apt and journal

Auto-apply: no — give every container a `cgroup_parent` in the server repo

**What lands automatically on the next `site-quick.yml`:**

- The common role masks `packagekit.service`, empties PackageKit's apt hook
  (`/etc/apt/apt.conf.d/20packagekit`, a conffile dpkg now keeps), disables
  `update-notifier-download.timer`, `update-notifier-motd.timer` and
  `motd-news.timer`, sets `ENABLED=0` in `/etc/default/motd-news`, runs
  `pro config set apt_news=false`, and masks `apt-news.service` and
  `esm-cache.service`. Switches: `common_disable_desktop_apt_hooks` and
  `common_disable_pro_apt_hooks` (set the latter false on a host attached to
  Ubuntu Pro).
- ufw logging is turned off (`host_ufw_logging: "off"`); the exceptions
  register in docs/08 records what is and is not still logged.
- `docker-prune.service` gains a third pass, `docker-prune-unused-tagged`,
  which removes tagged images no container uses, older than the same seven
  day window, by image ID. `docker image prune --all` keeps whatever image
  carries `repo:latest` while a container created from
  `repo:latest@sha256:…` runs (containerd image store), which is how four
  pre-pinning images from June and July outlived every prune.

- The common role installs `systemd-zram-generator` and a `/dev/zram0` swap
  device at priority 100 (half of RAM, capped at 2 GB, zstd). The encrypted
  swapfile stays active as overflow; its own priority becomes 10 at the next
  boot (an already-active swap keeps its old priority until then, and the
  role never swaps a live device off). `swapon --show` should list both.
  Turn it off with `host_swap_zram_enabled: false`; size it with
  `host_swap_zram_size: 768M`.
- The docker role installs `vps.slice` (`MemoryMax=1600M`,
  `MemorySwapMax=1024M`) as the parent of the tiers, a new `vps-data.slice`
  (`900M`, swap allowed) for databases and the apps excepted from the no-swap
  tier, and lowers `vps-noswap.slice` from 1400M to 1100M. The five values
  are `docker_slice_memory_max`, `docker_slice_swap_max`,
  `docker_noswap_memory_max`, `docker_batch_memory_max` and
  `docker_data_memory_max`; the arithmetic is in the role defaults and in
  docs/04 ("Memory tiers").
- `audit-compose.yml` gains `memory_tier`: every long-running container must
  name some `vps*.slice` in `cgroup_parent`, or it is a WARN. Containers that
  sat in `system.slice` until now will fail the audit until the server repo
  places them.

**Operator actions (memory tiers):**

1. In the server repo, give every container that has no `cgroup_parent` one:
   `cgroup_parent: vps-data.slice` for Postgres, Redis and the apps the
   register excepts from `web_no_swap`. Deploy, then run `audit-compose.yml`
   and expect zero `memory_tier` warnings.
2. After the play, confirm the parent cap took effect on the running slice:
   `systemctl show vps.slice -p MemoryMax -p MemorySwapMax` should print the
   configured bytes, not `infinity`. If it still reads `infinity`, apply it
   to the running slice without a reboot with `systemctl set-property
   --runtime vps.slice MemoryMax=1600M MemorySwapMax=1024M`; the unit file
   governs from the next boot regardless.
3. Confirm with `swapon --show` that zram has the higher priority, and expect
   `zramctl` to show pages moving there in preference to the file over the
   following days.

---

## 2026-11-02: Kernel crash record kept in reserved RAM (ramoops), archived and shipped

Auto-apply: yes

**What lands automatically on the next `site-quick.yml`:**

- The notify role chooses a 1 MiB region at the top of low RAM from the
  host's `/proc/iomem`, records it in `/etc/vps-scaffold/crash-record.env`,
  reserves it on the kernel command line
  (`/etc/default/grub.d/99-vps-scaffold-crash-record.cfg`, `update-grub`),
  configures the `ramoops` module to keep kernel crash records in it, pins
  `systemd-pstore` to archive those records to `/var/lib/systemd/pstore`, and
  installs `vps-crash-record-check.service`, which reports over ntfy after
  each boot. `kernel.panic_print` is set to 31 by the panic guard so a panic
  prints the task list and memory state. The log export's default
  `EXTRA_PATHS` gains `/var/lib/systemd/pstore`.
- The play refuses with a clear message if the memory map has no suitable
  region; `notify_crash_record_enabled: false` opts out.

**Operator actions:**

- Expect one ntfy message, "Reboot required for crash record". Nothing
  reboots by itself for this. The next patch-window reboot (or your own
  `reboot` in a window) applies the reservation; the boot after it reports
  "Crash record active", and the one after that reports whether the region
  survived the reboot on this hypervisor ("Crash record survives a reboot" or
  "did NOT survive"). If it did not survive, the record cannot be kept on this
  box and a network console is the remaining option; see docs/09.
- Do not test with `echo c > /proc/sysrq-trigger` on a production host. The
  recipe for a throwaway VM is in docs/09 §"The crash record".

---

## 2026-11-02 — Secrets phase 1: age, sops and the server key land on every host

Auto-apply: yes

**What lands automatically on the next `site-quick.yml`:** the deploy-user
role installs `age` from the Ubuntu archive, the pinned and checksum-verified
`sops` release (`deploy_secrets_sops_version`, 3.13.3) and
`vps-secrets-render`, creates the server's age key in
`/etc/vps-scaffold/age/` (root `0400`) and prints its public key. Nothing is
decrypted until the server repo carries a `secrets/` directory.

**Operator actions:** none until the server adopts SOPS; the adoption steps
are in docs/13 "Adopting on a server".

---

## 2026-10-11 — Deploy wrapper executes only the verified HEAD; off-host Caddy logs; audit rules load at boot

Auto-apply: no — fix any `reverse_proxy` the renderer reports before bumping the pointer

**What lands automatically on the next `site-quick.yml`:**

- `vps-deploy` refuses to deploy unless the checkout is on `deploy_branch`
  (default `main`) tracking `origin/<branch>`, every tracked file matches HEAD
  (a dirty `scaffold` submodule counts), no compose override file is present,
  and every `apps/*/deploy.sh` is tracked. Other untracked files (an operator's
  `.bak` copy of an env file) stay allowed. With `deploy_verify_signature`,
  the signature check now runs as root against root-owned configuration only;
  the web-flow key is fingerprint-pinned and imported into
  `/etc/vps-scaffold/gnupg`.
- `log-export.sh` resolves a `/var/lib/docker/volumes/<name>/_data` entry by
  volume-name suffix when the literal path does not exist (compose prefixes
  volume names with the project, so `caddy_logs` is `deploy_caddy_logs`) and
  records every entry's outcome in the archive's `files/EXTRA_PATHS.txt`.
  Until now the Caddy access logs were silently absent from the off-host
  record on every compose-managed host.
- `99-vps-scaffold.rules` no longer watches `/run/containerd/containerd.sock`,
  which aborted `augenrules --load` at boot and dropped every later rule
  (the CIS L2 set and the `-e 2` immutable flag).
- `vps-scaffold-docker-firewall.service` and `vps-cryptswap-swapon.service`
  page via `OnFailure`; the firewall script now fails when the `DOCKER-USER`
  chain is missing instead of reporting success.
- The deploy-trigger config task is `no_log`.
- The Caddy route renderer fails on a brace inside a comment, on unbalanced
  braces, and on any site-block `reverse_proxy` to an app upstream that does
  not strip the gateway session cookie (`import strip_auth_cookie`); a
  deliberate exception is declared with `# scaffold-lint: allow-session-cookie`
  on the preceding line.

**Operator actions:**

1. Before bumping the pointer, run the renderer in the server repo and fix any
   `reverse_proxy` it reports; the fix is a block with
   `import strip_auth_cookie` (see the instance template's `apps/*/*.caddy`).
2. If a deploy fails with "working tree differs from HEAD", the box has local
   edits: inspect with `sudo -u deploy git -C /opt/deploy status`, then either
   land them through git or discard them (`git checkout -- <file>`).
3. On an L2 host, after the next reboot confirm `sudo auditctl -s` reports
   `enabled 2` and `sudo auditctl -l | wc -l` is in the hundreds.
4. After the next nightly export, confirm the journal for `log-export.service`
   shows the `caddy_logs` entry resolving to the project-prefixed volume.
5. Optional tidy-up: the deploy user's keyring copy of the web-flow key
   (`~deploy/.gnupg`) is no longer read and may be removed.

---

## 2026-07-04 — Hands-off update fast path

Auto-apply: no — set `deploy_auto_update` in the inventory

**What lands automatically on the next `site-quick.yml`:** the
`auto-deploy` and `scaffold-drift` timers (installed but auto-deploy is
opt-in), and Renovate automerge rules for digest-class updates in both
repos' `renovate.json5`.

**The model:** Renovate proposes digest/submodule bumps → repo CI validates →
Renovate automerges on green → the daily `auto-deploy.timer` applies the
result on the box (announced via ntfy; failures alert). Only the
compose/Caddy layer flows this way. Ansible-layer scaffold changes still
require an operator (they carry the actions in this file) — the weekly
`scaffold-drift.timer` alerts when any are waiting.

**Operator actions:**

1. Enable the fast path per host: `deploy_auto_update=true` in
   `ansible/hosts`, re-run `site-quick.yml`.
2. Have Renovate run against your server repo (and the scaffold, if you fork
   it) — automerge does nothing until Renovate is opening PRs. (This entry
   named the Mend app; Renovate has run on the fleet's self-hosted runner
   since 2026-07-11.)
3. First run by hand to see the loop end-to-end:
   `sudo systemctl start auto-deploy.service` (no-op when already current).

## 2026-07-04 — Victorian health compliance wave

Auto-apply: no — the compliance steps in this entry, in order

Covers everything merged 2026-07-02 → 2026-07-04 (compliance controls, the
deploy/admin access split, evidence dashboard, CIS/docker findings closure).
An instance built from a June 2026 scaffold gets all of the following on its
next bump.

**What lands automatically on the next `site-quick.yml`:**

- Daily Trivy CVE scan (`vuln-scan.timer`) + daily patch-SLA check; monthly
  backup **restore drill** with RPO/RTO reports (`/var/lib/backup-drill/`)
- **Encrypted swap** (random key per boot). The play converts live; if RAM
  can't absorb the swapped pages it finishes the config and encrypts on the
  next reboot — check `swapon --show` afterwards
- `admin` **break-glass account** (key from `deploy_admin_public_key`,
  defaults to the deploy key) and the root-owned wrapper entrypoints
- AIDE: narrowed `/var/lib` exclusions (dpkg/info now monitored), recorded
  pre-re-baseline checks, re-baseline announcements via ntfy
- auditd suspension alerting; audit rules files normalised to 0600
- **Container logs move to the journald driver** — containers are recreated
  on the next `./deploy`; `docker logs`/`compose logs` still work
- CIS closures: account-expiry lockout (INACTIVE=30), 0750 home dirs, 0740
  user dot files, explicit GSSAPI-off, X11 remnants purged, ETM-only SSH MACs,
  **ECDSA host key no longer offered** (clients prefer ed25519; no
  known_hosts churn expected)

**Operator actions (in order):**

1. `apps/auth/.env` on the server: set `TOTP_ENABLED=true` (template default
   changed; your live gitignored .env does not update itself). Admins enrol
   on next login.
2. Off-host logs (ISM-1988): from your laptop,
   `python3 scripts/aws-logs-setup.py --profile <admin> --bucket <name>
   --iam-user <name>`, paste the printed `log_export_*` vars into
   `ansible/hosts`, re-run `site-quick.yml`, then
   `ssh <host> 'sudo systemctl start log-export.service && sudo tail
   /var/lib/log-export/hash-chain.log'`.
3. Dead-man's switch: create a Gatus external endpoint (or Healthchecks
   check), set `notify_deadman_url` (+ `notify_deadman_token` for Gatus) in
   the inventory. Gatus must alert via a channel independent of this VPS.
4. Secret recovery: `cp backup/services/env-files.env.example
   backup/services/env-files.env`, fill in, run `ansible/backup.yml`, and
   **store that repository+passphrase pair in your password manager** (it is
   the recovery root).
5. First-run the new timers once by hand and eyeball output:
   `sudo systemctl start vuln-scan.service restore-drill.service`.
6. Staged (when ready): flip `deploy_restricted_mode=true` +
   `ansible_user=admin` per the runbook in
   [docs/05-access-model.md](docs/05-access-model.md) — verify admin SSH+sudo
   FIRST. Retires the register's deploy root-equivalence exception.
7. Evidence: copy [docs/templates/](docs/templates/) into the server repo's
   `compliance/` and fill them in; run `audit-all.yml` for the baseline
   bundle; update the docs/08 register verification log with the date.
8. Optional: have Renovate run against the repo (configs are ready in both
   repos; the fleet's self-hosted runner has replaced the Mend app since);
   the weekly digest-freshness workflow covers drift detection either way.

**Watch-outs:** the encrypted-swap conversion prefers a quiet window; the
journald log-driver change means old `json-file` logs for recreated
containers are no longer readable via `docker logs` (journald has them going
forward); expect one AIDE delta acknowledgment after the upgrade.
