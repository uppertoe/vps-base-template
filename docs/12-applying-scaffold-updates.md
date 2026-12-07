# Applying scaffold updates to an existing box

The scaffold (`vps-base-template`) keeps improving: hardening fixes, new
controls, security patches to the roles. This runbook is how those reach a box
that is **already provisioned**. New boxes get the latest scaffold at
provision time. On an existing box both lanes are automatic, and the host lane
stops for a person when an upgrade note asks for one.

## The two lanes

| Lane | What flows | How it applies | Speed |
|---|---|---|---|
| **Compose / Caddy** | app images, routes, the Caddy base, `run-caddy.sh`, the route renderer, the scaffold pointer | Renovate bumps the `scaffold` pointer and the image digests, CI proves the merged stack, Renovate automerges, and `auto-deploy` ships it | within minutes when the push trigger is on, otherwise at the next daily run |
| **Host / Ansible** | hardening roles, timers, scripts, the wrappers | `vps-host-apply` on the box runs `site-quick.yml` against itself from the deployed release, as a transaction that rolls itself back if access breaks, unless an upgrade note (`upgrading.d/`) in the range says `Auto-apply: no` | the next nightly window (13:10 UTC by default) after the deploy |

On a server where Renovate manages the `scaffold` submodule (every server
made from the instance template), Renovate opens the bump pull request, its
post-upgrade task runs the scaffold's `check-server-files.sh --fix` so the
shared files and workflow callers match the new commit, CI passes, and the
merge deploys. From then on `run-caddy.sh`, the compose base and the route
renderer are live, and what a role installs waits for the host lane.

## What the scaffold bump runs

The post-upgrade task runs inside the fleet's Renovate runner, with the
servers pass's token, so it must run only the scaffold's own code at the
commit being moved to. The task used to be `bash scripts/check-server-files.sh
--fix`, which runs the server repository's own copy of the shim. Anyone who
can change a server repository's `main` could have changed that file, or
pointed `.gitmodules` at another repository, and had their code run with a
token that also reaches the owner's other server repositories.

The task is now the command below. Before it runs any scaffold code, it
checks three things:

- `scaffold` is a real directory and the root of its own git checkout;
- the checkout has no modified, untracked or ignored file;
- the checkout's commit is on the `main` branch of
  `uppertoe/vps-base-template`, which the command fetches from its fixed
  address, whatever `.gitmodules` names.

If any check fails, the task stops before running anything else. The bump
branch then lacks the rewritten files, the drift check fails its CI, and
the pull request is not merged. Otherwise the command runs `scaffold/scripts/server/check-server-files.sh --fix`
from that checkout. The server's `scripts/` shim is never run, and the
script runs its Python with `-I`, so a module file in the server's tree
cannot be imported in place of a standard one. `--fix` refuses to write
through a symbolic link.

<!-- scaffold-bump-command:begin -->
```
bash -c 'set -eu; test ! -L scaffold; prefix="$(git -C scaffold rev-parse --show-prefix)"; test -z "$prefix"; dirty="$(git -C scaffold status --porcelain --ignored --untracked-files=all)"; test -z "$dirty"; git -C scaffold fetch --quiet --no-tags https://github.com/uppertoe/vps-base-template.git main; git -C scaffold merge-base --is-ancestor HEAD FETCH_HEAD; exec bash scaffold/scripts/server/check-server-files.sh --fix'
```
<!-- scaffold-bump-command:end -->

Two places hold the command, and they change together:

1. **The runner's allow-list.** `allowedCommands` in `uppertoe/renovate-runner`'s
   `config.js` accepts the command exactly. Add the new pattern next to the
   old one first, so that bumps keep working while servers move over:

   ```js
   const scaffoldBump = String.raw`<the command above>`;
   const exact = (c) => '^' + c.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '$';
   // While servers move over, the old pattern stays beside the new one.
   allowedCommands: serversPass
     ? [exact(scaffoldBump), '^bash scripts/check-server-files\\.sh --fix$']
     : [],
   ```

2. **Each server's `renovate.json5`.** In the scaffold submodule rule, set
   `postUpgradeTasks.commands` to the command above. In JSON5, write the
   command in double quotes, with each `"` inside it written as `\"`.

Once every server uses the new command, remove the old pattern
(`^bash scripts/check-server-files\.sh --fix$`) from the allow-list.
`check-server-files.sh` warns while a server's Renovate config still names
the old command.

The checks do not protect against the scaffold's own `main` being
compromised. Every server already runs that code as root through the host
lane, so it is trusted to the same degree everywhere.

## What Renovate's credentials reach

The runner (`uppertoe/renovate-runner`, `renovate.yml`) mints a GitHub App
installation token for each pass. Each token lasts an hour. Any command that
Renovate runs, including the post-upgrade task, should be taken to be able
to read that token, because the command runs in Renovate's container,
under the same user as Renovate, which holds the token.

| Credential | What it reaches | Permissions |
|---|---|---|
| Servers pass token, one per owner | that owner's server repositories in the job's matrix (for `uppertoe`, server-instance-template among them) | contents, pull requests, issues, workflows and commit statuses: write; checks: read |
| Fleet pass token, one per owner | every other repository the app is installed on for that owner, except the runner's own | the same as the servers pass; no command may run |
| `GHCR_READ_TOKEN`, in `RENOVATE_HOST_RULES` | every container package that the token's account can read | a classic token with `read:packages` |

The narrowest scopes that still let the pipeline work are these, and the
owner makes each change in the runner's repository:

- **The allow-list.** Allow only the verified command above, and nothing
  in the fleet pass. The fleet pass already allows nothing.
- **One token per server repository.** Give the servers job one matrix entry
  per server repository rather than one per owner, and set `repositories` to
  that repository alone. Then a post-upgrade task in one server's bump holds
  a token for that server only, and cannot reach a sibling server under the
  same owner.
- **The permissions.** Each permission the servers pass holds is needed.
  Contents and pull requests let Renovate push the branch and open the pull
  request. Workflows lets it rewrite the managed workflow callers. Issues
  lets it keep the Dependency Dashboard, which `check-update-pipeline.sh`
  reads as Renovate's heartbeat. Commit statuses lets it set its stability
  status. Checks, read only, lets it read CI results. Nothing more should be
  granted.
- **The registry token.** Replace the classic `read:packages` token with
  one from an account that can read only the private first-party packages
  the servers use. A classic token reaches every package its account can
  read, across every organisation.

## The host lane

`vps-host-apply.timer` starts `vps-host-apply.service` each night in the
maintenance window. In order, it:

1. exits quietly when the scaffold the last site play applied
   (`/var/lib/vps-site-applied`) is the one deployed (`scaffold=` in
   `/opt/deploy/.release`);
2. stops when `host_auto_apply` is false or `/etc/vps/host-auto-apply.hold`
   exists. This is checked before anything below, so a server that is on
   hold or switched off never sends a "Host play needs you" alert;
3. stops with a reason unless the server is on the release tree (docs/15),
   the repo carries `ansible/inventory.yml`, a site play has run once since
   the host-apply role was installed, and the deployed scaffold descends from
   the applied one;
4. sends one **"Host play needs you"** alert naming the reasons, and stops,
   when any of these holds:
   - an upgrade note in `upgrading.d/` that the applied scaffold lacks says
     `Auto-apply: no — <action>`;
   - the host layer (`ansible/`) changed and no new note says whether it
     may be applied unattended;
   - a changed scaffold file is listed in
     `ansible/host-apply-needs-person.tsv`: the accounts, keys and sudoers
     (which grant authority) and the trim manifests (whose package removals
     cannot be rolled back), each with its reason. When these files are the
     only reason, the server first asks a check run (`--check -v`) whether
     the roles they belong to change anything on this server. If no task in
     those roles would change, and none was skipped for a reason other than
     a false condition, the change is applied unattended. Otherwise the
     alert names the tasks, and the decision is kept for that scaffold so
     the check run is not repeated each night;
   - with the host transaction off, a changed scaffold file is listed in
     `ansible/host-apply-transaction.tsv` (SSH, PAM, the firewall, Docker and
     the hardening roles), or a new note says `Auto-apply: verified`;
   - without an external witness, the firewall role changed, or a new entry
     names the live-state firewall check;
   - the last transaction for this scaffold was rolled back because the
     change widens access (`--notes-done` is a person's approval);
   - `ansible/inventory.yml` or `secrets/host/` changed in the server repo
     since the commit the last play applied (`/var/lib/vps-site-applied-repo`);
   - the inventory fails `scripts/check-inventory.sh`;
5. takes the site-play lock, decrypts the play's secret variables into its
   runtime directory (each value tagged `!unsafe`, so no Jinja in a secret is
   ever evaluated), checks that `sshd -t` passes, SSH and Docker are up,
   admin's `sudo -n` works and Caddy answers on 127.0.0.1, and runs
   `site-quick.yml` with `-c local` from `/opt/deploy-releases/<commit>` as
   the transient units `vps-host-apply-check` (with `--check`) and then
   `vps-host-apply-run`, each bound to the service and limited in memory,
   swap, time and priority. The play's output goes to a root-only log in
   `/var/lib/vps-host-apply/logs` (the last twenty are kept), never to the
   journal, which leaves the host; the journal gets the play's recap and
   systemd's summary, including its memory peak;
6. runs the real play as a host transaction (below): the change is kept only
   when a new SSH login, sudo, PAM and UFW all answer afterwards and nothing
   that answered before has stopped answering, and is otherwise rolled back
   with an urgent alert. With the
   transaction off, it repeats the checks and sends an urgent **"Host play
   may have cut off access"** alert if one that passed before fails now.
   Then the play's recorded commits are checked and `vps-conformance` runs;
7. on a failure, sends one **"Host play failed"** alert with the failing
   tasks and their messages, secret values replaced. It tries again on the
   next two nights, or for up to seven nights when the failure looks
   transient (the dpkg lock, the network, or the check run alone), and then
   once a week for as long as the same scaffold is deployed. It never stops
   trying for good, because the play is idempotent and runs in check mode
   first. A failure of a kind already reported for this scaffold (the same
   phase and the same failing tasks) is written to the journal only, and one
   **"Host play still failing"** alert is sent when the nightly retries are
   spent. A failure of a new kind is alerted as before. `--retry` runs at
   once and starts the count again.

While a play holds the site-play lock, the other heavy jobs wait for it (see
"The heavy-operation lock" below), `vps-release prune` keeps the
release the play runs from, and a shutdown inhibitor refuses a scheduled
reboot where logind is available. The unattended upgrade schedules its own
reboot only when it finishes, so the reboot window cannot fall inside a
play. The lock is held for twice the play's time limit plus half an hour,
and the service waits twice the limit plus an hour.

The window, 13:10 UTC (23:10 AEST, 00:10 AEDT), falls after the hourly
backup's start, clear of the weekly backup verify, the monthly restore drill,
auto-deploy and the morning scans, and early enough that the play and its
AIDE re-baseline finish before the nightly AIDE check (14:30), the
security-update run (15:30) and the reboot window (17:00). Change it with
`host_apply_schedule` and `host_apply_window_text`. A missed window is not
caught up at boot.

What to do about each alert, and the commands on the box (as admin):

| Situation | What to do |
|---|---|
| **"Host play needs you"** | Carry out the actions the alert names (they are the notes' `Auto-apply: no` lines). Then run the play from a laptop (below), or on the box run `sudo vps-host-apply --notes-done`. |
| **"Host play failed"** or **"Host play still failing"** | Read the newest log in `/var/lib/vps-host-apply/logs` and fix the cause. Then run `sudo vps-host-apply --retry`, or leave the server to try again on its own, nightly at first and then weekly. |
| **"Host change rolled back"** or **"Host change rolled back at boot"** | The server has undone the change, and every check that passed before it passes again. Read `verify-after-rollback.txt` and the play's log (named in the alert) to see which check failed, then fix the scaffold. The apply tries again on its own, nightly at first and then weekly. |
| **"Host rollback did not restore access"** or **"Host rollback at boot needs you"** | The restore ran, but a check still fails. From a session you already have open, or from the provider's console, look at the failing item (`sudo vps-host-txn verify` lists them). The snapshot is in `/var/lib/vps-host-txn/<id>/snapshot.tar`. |
| **"Planned reboot failed its checks; rebooting once more"** | The checks after a planned reboot failed, so the server restored the files saved before the play and rebooted again. Read the alert that follows; if it says the checks pass, nothing more is needed beyond fixing the scaffold. |
| **"Host rollback could not complete; retrying"** | A restore could not finish, usually for lack of disk space. The transaction stays open and is retried every five minutes and at boot. Free some space (`df -h /`), and check `sudo vps-host-txn status`. |
| **"Host rollback refused: snapshot damaged"** | The saved files no longer match their checksum, so nothing was restored and the play's change stays. Check access at once, compare `/var/lib/vps-host-txn/<id>/` by hand, and close the transaction with `sudo vps-host-txn commit` once the server is right. |
| **"SSH is not accepting logins after a host rollback"** | New SSH logins fail after the rollback. Use a session you already have open, or the provider's console, and read the failing checks in the alert; `sudo sshd -t` names a configuration the installed sshd refuses. |
| **"Host rollback left access wider than before"** | After the rollback, the server still lets people do more than before the play (the alert names what). From a session you already have open, or the console, remove the widening at once, then compare `authority.txt` and `authority-after-rollback.txt` in `/var/lib/vps-host-txn/<id>/`. |
| **"Host rollback made things worse; kept the play's state"** | The files saved before the play failed more checks than the play's own, so the server kept the play's. Check the failing items named in the alert from a session you already have open or the console. |
| **"Host play may have cut off access"** (transaction off) | From a session you already have open, check the failing item at once (`sshd -t`, `systemctl status ssh docker`, `sudo -n true` as admin, `curl -I http://127.0.0.1/`). |
| You want to know what will happen | `sudo vps-host-apply --status` prints one sentence, and `--plan` prints one word (`current`, `auto`, `person`, `disabled`, `held` or `failed`); the "Host play due" alerts carry the same sentence. |
| You want the host layer left alone for a while | `sudo touch /etc/vps/host-auto-apply.hold`, and remove the file afterwards. To turn the apply off for a server, set `host_auto_apply: false` in the inventory and run one play. |
| A play from a laptop refuses to start because another play holds the lock | Wait for it. If no play is running (one failed part-way), `sudo vps-site-lock release --force`. |
| **"A deploy did not run"** | A play or another heavy job held the lock for the whole of the deploy's wait. Nothing was changed. `sudo vps-heavy-lock status` names the holder; once it has finished, run the deploy again, or wait for the next push or the daily auto-deploy. |

## The host transaction

Every real run of `vps-host-apply` is one transaction, made by
`vps-host-txn`, so that a change which cuts off access is undone by the
server itself, and a change which widens access waits for a person. The
transaction is on by default (`host_apply_transaction`).

1. **Before the play**, the server checks that it can verify a change. Each
   access check must print PASS; if any fails, or is missing, the apply stops
   with a "Host play needs you" alert naming it:
   - `sshd -t` passes, SSH is running, and SSH, UFW and the boot-time restore
     are enabled for the next boot;
   - a new SSH session opens from the box to its own address (the source
     address of its default route) as admin, with the probe key;
   - `sudo -n true` works for admin;
   - PAM accepts the right password for the `vps-pamprobe` account through
     `login` (with a session), `sudo` and `cron` (with credentials set), and
     refuses a wrong one;
   - UFW is active, and the first rule naming the SSH port allows it, in its
     rules and in the loaded chain.

   Docker, its containers, Caddy (any answer below 500) and `findmnt --verify`
   on `/etc/fstab` are checked too, and afterwards must not stop passing. The
   checks end with an `END` line; output that stops early counts as failed.
2. **It opens the transaction** in `/var/lib/vps-host-txn/<id>/` (root
   only). It copies `vps-host-txn`, its authority helper, its settings and
   the configured witness there, and from then on uses those copies, so a
   play that installs new ones cannot change how its own change is judged
   or undone. The live-state checks a note asks for come from the deployed
   release, which a play does not write. If less than 1 GB is free under
   `/var/lib`, the transaction does not open, and the alert says so; the
   apply tries again in the next window. Otherwise it saves a compressed
   snapshot of the files a lockout can come from, with its checksum: `/etc/ssh` and the SSH units,
   PAM (`/etc/pam.d`, `/etc/security`, `/usr/share/pam-configs`,
   `/var/lib/pam`), the sudoers, the account files, the login profiles,
   `/etc/ufw` and the Docker-aware firewall, sysctl, Docker's `daemon.json`,
   `/etc/fstab`, `/etc/crypttab`, `/etc/modprobe.d`, GRUB's defaults, the
   audit rules, every `authorized_keys`, the transaction's own tools and
   units, and the play's applied-commit records. It records the running
   sysctl values and the server's authority (below), and arms a rollback
   timer for the play's time limit plus `host_apply_transaction_verify_sec`
   (20 minutes, the longest the checks can take).
3. **The play runs.** When it ends, the timer is moved to 20 minutes from
   then, and the checks run again, with any live-state checks a `verified`
   note named.
4. **If every check passes and nothing widened**, the transaction is
   committed. If a note asks for a reboot, the transaction stays open
   instead: `vps-host-txn-reboot.timer` reboots the server in the reboot
   window, after any heavy job has finished, and after the boot the checks
   run again with the note's live-state checks. The transaction is committed
   only if they pass; otherwise the saved files are restored and the server
   reboots once more, so that they are the ones in force.
5. **If a check fails**, the server restores the snapshot (a file the play
   added is removed), puts back the sysctl values a removed file had set,
   reloads SSH, UFW, sysctl, Docker or GRUB where their files differ, checks
   again, and sends an urgent **"Host change rolled back"** alert. The night
   counts as a failed apply, so it is tried twice more and then waits for a
   person. A play that fails part-way is checked the same way. If the
   restored files fail more access checks than the play's did (old
   configuration against new packages), the server puts the play's files
   back and says so.
6. **If nothing commits the transaction** (the play hangs, or
   `vps-host-apply` is stopped), the timer rolls it back. **If the server
   restarts** with the transaction open, `vps-host-txn-boot.service`
   restores the snapshot early in boot, before the local mounts, SSH, UFW
   and Docker start, so a broken `fstab` is put right before it is used;
   `vps-host-txn-postboot.service` checks and alerts once the network is up.
7. **If the restore cannot finish** (a full disk, say), each path it was
   changing is left as the play left it, the transaction stays open, and the
   rollback runs again in five minutes and at the next boot. A snapshot that
   no longer matches its checksum is never applied, in part or in whole; the
   alert says so and asks for a person. The three newest closed transactions stay in
   `/var/lib/vps-host-txn` for a person to compare with, and older ones are
   removed.

### What widens access

The transaction records what the server lets people do before the play,
and compares it afterwards (`vps-host-txn-authority`). A change that adds to
any of these is rolled back and waits for a person, even when every other
check passes:

- every value `sshd -T` prints, for no context and for each account that can
  sign in (root, admin, deploy, every `AllowUsers` name and every account
  with a login shell) from a loopback and a non-local address, so a `Match`
  block that applies to any of them shows. A new member of `AllowUsers` or
  `AllowGroups`, a removed member of `DenyUsers` or `DenyGroups`, a more
  permissive `PermitRootLogin` or yes/no setting, a higher sign-in limit and
  a new algorithm count as widening; any other change to sshd's settings,
  a new port or listen address among them, counts as widening too;
- each `Match` section of `sshd_config` and the files it includes: one that
  is added, changed or removed counts as widening;
- UFW's allow rules, each ACCEPT rule in `/etc/ufw/*.rules`, and each ACCEPT
  rule loaded in UFW's input chains;
- the sudoers files, and the members of the root, sudo, admin, wheel,
  docker, adm, shadow, disk, lxd and systemd-journal groups, by the group
  file and by primary group;
- the accounts that can sign in (a login shell) or hold a usable password;
- every authorized key, in every file sshd's `AuthorizedKeysFile` names for
  any account (the scaffold sets it to `.ssh/authorized_keys` alone);
- the TCP ports listening on an address other than loopback;
- docker.socket's mode, group and listeners, and the drop-ins of
  docker.socket and docker.service;
- polkit's rules and actions;
- `pam_group`, `pam_permit`, `pam_rootok` and `pam_wheel` lines in
  `/etc/pam.d`, and `/etc/security/group.conf`.

A list of places to look can always miss one, so a second rule backs it.
When a role that can widen access changed (every role in
`ansible/host-apply-transaction.tsv`), the transaction also takes a list of
every configuration file under `/etc`, `/usr/local/sbin`, `/usr/local/bin`,
the system unit directories and polkit's, and the **origin** check fails if
the play changed the contents, mode or owner of any file outside the ones
the transaction saved. Such a change rolls back and waits for a person as
well. The transaction also saves those files themselves, so the rollback
puts back each file the play changed and removes each file it added; the
alert names any file that still differs afterwards. Binaries larger than
4 MB under `/usr/local` are not saved, only their checksums, so a change to
one still fails the check, and the alert names it as a file the rollback
could not put back.

A transaction never undoes a package change. The transaction records every
package's version and installed state before the play (a hold alone is no
change). If the play installed, removed or upgraded a package, the
**packages** check fails: the configuration is rolled back as for any other
refusal, the packages stay as the play left them, and the alert names them
and asks for a person, as for an `Auto-apply: no` change. A package whose
configuration files the rollback put back or removed can be repaired with
`sudo apt-get install --reinstall -o Dpkg::Options::=--force-confmiss
PACKAGE`; then `sudo vps-host-apply --notes-done` applies the release.

Before a rollback reloads anything, the installed programs check the
restored configuration: `sshd -t` for SSH, `visudo -c` for the sudoers, and
`dockerd --validate` where Docker supports it. A play that upgraded one of
these may leave a program that refuses the old files. In that case the
server puts the play's files for that group back, unless the play's state
widened access, and the alert says so. A rejected configuration never
reaches its service, and a running sshd is never restarted, so it keeps
serving. If SSH does not accept logins after a rollback, the alert is
**"SSH is not accepting logins after a host rollback"**, and it comes before
anything else.

If the play widened access and its sshd refuses the restored configuration,
sshd keeps running with the play's settings until someone repairs the
files, and it would not start after a reboot. The alert says both. Every
automatic reboot is then held: the planned-reboot timer waits, and
unattended-upgrades does not reboot. The hold is released when `sudo sshd -t`
passes, either in the next reboot window or by
`sudo vps-host-txn clear-reboot-hold`. `sudo vps-host-txn status` shows the
hold.

After every rollback, the server compares what it lets people do with the
record taken before the play. A comparison that cannot be made counts as
wider. A packages check that cannot compare fails. If anything is still wider, the alert is
**"Host rollback left access wider than before"**, and someone needs to
check the server at once. The saved files include
fail2ban's jails, the AppArmor profiles and the time zone, which the play
rewrites as a matter of course.

The alert names what widened. The refused run records those lines, and
`sudo vps-host-apply --notes-done` is a person's approval of exactly them,
and of the files outside the saved ones that the refused run named: the next
run accepts those lines and files and no others, and still rolls back if
access breaks, anything else widens or any other file changes. `ansible/group_vars/all.yml` and the
deploy-user role are on the needs-person list, because they decide who may
sign in.

### The probe accounts

The probe key is made on the box by the deploy-user role. Its line in
admin's `authorized_keys` can run only `/usr/bin/true`, with no terminal and
no forwarding, and only from loopback and the address of the default route
(the one the check signs in to). Docker's bridge addresses are left out, so
the line does not change when an app's network does. If the server's
address changes, the preflight fails until a play rewrites the line. The
`vps-pamprobe` account has no shell and no home, is not in
`ssh_allow_users`, and its password is locked except for the seconds the
PAM check takes (CIS 5.4.2.8). The password is readable only by root and is
replaced every 90 days, by the play or by the check itself.

### What the transaction does not cover

- **The firewall from outside.** The new-login check runs from the box to
  its own address, so the connection does not pass through the firewall's
  input rules. A change to the firewall role, and a note that names the
  live-state firewall check, therefore applies unattended only on a server
  with an external witness (below); without one it waits for a person.
- **A reboot that does not come back.** The checks after a planned reboot
  roll back what they can, but if the server does not boot, only the
  provider's console helps.
- **Packages.** Restoring files cannot reinstall a package the play
  removed; the trim's lists stay on the needs-person list. A new system
  account a package created is kept when the account files are restored.
- **Everything else the play changed** (new timers, scripts, packages)
  stays applied after a rollback, and AIDE reports the restored files at its
  next check.

On the box, `sudo vps-host-txn status` says whether a transaction is open and
when it rolls back, and `sudo vps-host-txn verify` runs the checks.

### The external witness

A login from the box to its own address proves that sshd, PAM and the
account work, but it cannot see the firewall's input rules, a provider's
firewall or a broken upstream route. An external witness is a machine
elsewhere that confirms SSH answers from outside before the transaction
commits. Set `host_transaction_external_check` in the inventory:

| Value | The witness |
|---|---|
| `""` (the default) | None. The local checks decide alone, and firewall changes wait for a person. |
| `gatus` | The operator's Gatus, which already TCP-checks the server's port 22 and HTTPS. Set `host_transaction_gatus_url` and `host_transaction_gatus_endpoints` (the endpoint keys, `group_name`). `vps-txn-witness-gatus` waits up to four minutes for a result from each endpoint newer than the change. Give those endpoints an interval of a minute or less. |
| `pull` | A machine elsewhere (a monitoring host, or a drill's laptop) that signs in every half minute over a new connection. Set `host_transaction_witness_public_key` (that machine's key) and `host_transaction_witness_from` (its addresses). The deploy-user role makes a `vps-witness` account whose key can run only `sudo vps-txn-witness-pull --beat`, from only those addresses; the witness never holds a key that reaches a shell or root. The beat records when its SSH connection was opened, so a connection kept open through a change does not count as a new sign-in. `vps-txn-witness-pull` waits up to three minutes for a sign-in made after the change. |
| an absolute path | Any root-owned executable, in root-owned directories that nobody else can write, that follows the contract below. |

The witness runs as `CHECK --phase before|after|rollback|boot --address
ADDR --port PORT --since EPOCH`, within five minutes, and judges a connection
made after `EPOCH`. Its exit status decides:

- **0, up:** the witness reached SSH from outside, and the check passes.
- **1, down:** the witness could not reach SSH. The check fails like any
  other access check, so a change is rolled back. Before the play, a witness
  that reports the server down stops the apply with a "Host play needs you"
  alert.
- **Anything else, a timeout, or no witness configured:** the local checks
  decide alone, except for a firewall change, which then rolls back. The
  apply's alert says "External reachability is unverified", and the job
  record (`/var/lib/vps-notify/job-results/vps-host-apply.service.json`)
  carries the note "external unverified" with the reason.

The pull witness reports down only when the outside machine had signed in
within the five minutes before the change and then stopped. If no outside
machine has been signing in, it reports unverified, never down.

## The heavy-operation lock

One heavy operation runs at a time. Deploys (by hand, by push and by the
daily auto-deploy), site plays (from a laptop or `vps-host-apply`), the hourly
backup, the weekly backup verify, the monthly restore drill, the daily AIDE
check and the AIDE re-baseline all take the same lock, an flock on
`/run/vps-heavy.lock`. `sudo vps-heavy-lock status` names the holder.

Each job waits for the lock for a bounded time, and then does the following:

| Job | Wait | When the wait runs out |
|---|---|---|
| A deploy | 45 minutes (`deploy_heavy_lock_wait_sec`) | changes nothing, exits 75 and sends "A deploy did not run" |
| A site play | 30 minutes for a shorter job; it refuses at once while another play runs | refuses, naming the holder; `vps-host-apply` tries again in the next window |
| The hourly backup | 25 minutes | skips that hour; `backup-freshness` alerts if runs keep being skipped |
| The backup verify and the restore drill | 2 hours | fails, so the usual failure alert is sent |
| The daily AIDE check and the re-baseline | 4 hours | runs without the lock |

The unattended upgrade waits up to four hours for the lock to be free before
it starts, and does not take it. Hugo builds run inside the orchestrator's
container, not on the host, so the lock does not cover them.

A play that holds the lock and then deploys passes the lock's token to the
deploy in `VPS_HEAVY_LOCK_TOKEN` (the site play's token is in
`site_lock.stdout`, or `vps_site_lock_token` under `vps-host-apply`). The
deploy then runs at once instead of waiting for its own play. A token that
matches no current holder is ignored.

Three alerts still say when the host layer is behind:

- **"Host play due"**, sent by `vps-deploy` when a deploy moved the scaffold
  pointer, and repeated weekly by `scaffold-drift-check` while the deployed
  scaffold differs from the applied one, but only when a person is needed:
  `vps-host-apply --plan` is anything but `auto` (a note says
  `Auto-apply: no`, a person-gated file changed, the apply is off or
  waiting a week after repeated failures, or the server deploys from a
  checkout). When the server will apply the scaffold itself in the window, both write the status sentence to
  their journal instead of alerting. The alert says why a person must act.
- **"Host apply on hold for N days"**, sent weekly by `scaffold-drift-check`
  once `/etc/vps/host-auto-apply.hold` is two weeks old and the deployed
  scaffold differs from the applied one. A younger hold is the decision of
  the person who placed it, so neither check alerts about it.
- **"Scaffold N commit(s) behind upstream"**, from the same timer, when the
  pointer itself is behind the scaffold's `main`. On a Renovate-managed server
  this clears by itself once the bump merges.

## The conformance check

`vps-conformance` compares the server with `ansible/host-expectations.tsv`
in the deployed scaffold: every timer the server should have (from the
inventory and the files on the box) must be installed, enabled and active,
its last run must have succeeded, and it must have fired recently enough
(backups within 2 h, backup verify within 8 d, the restore drill within
35 d). It also checks that the applied scaffold is the deployed one. It runs
after each host apply and weekly (Monday 07:35 UTC), alerts on a failure,
and the Monday digest carries its summary. Run it by hand with
`sudo vps-conformance` (or `--json`).

A role that installs a new timer adds one line to the table; the scaffold's
CI fails while a timer named under `ansible/` is neither listed nor exempt.

## Job records and freshness

After each run of a scheduled job, `vps-job-result` writes the job's record
to `/var/lib/vps-notify/job-results/<unit>.json`. The record holds when the
run started, how it ended (systemd's result, and one sentence saying why it
failed), when the job last succeeded, when it runs next, and whether a person
is needed. Every timer in `ansible/host-expectations.tsv` has its service in
`notify_job_result_units`, and CI fails while one is missing. A drop-in on
each service runs the recorder, and a failure to record never fails the job.

`vps-job-freshness` runs hourly. It alerts through ntfy when a job has not
succeeded within its limit:

| Job | Limit |
|---|---|
| Backup (`backup.service`) | 3 hours |
| Log export (`log-export.service`) | 3 hours |
| Host security-update check (`pending-security-updates.service`) | 48 hours |
| Vulnerability scan, backup verify and CIS scan | 8 days |
| Restore drill (`restore-drill.service`) | 40 days |

The alert names each overdue job, when it last succeeded, why its last run
failed, and when it runs next. The alert is repeated each day while any job
stays overdue, and one notice is sent when all are back on time. A job whose
unit or timer is not on the server is skipped; the conformance check says
whether it should be there. To change a limit, set `notify_job_freshness`
in the inventory.

Until a job's first record exists, the check reads a state file the job
already writes as its last success: the backup success stamps, the log
export's stamp, the vulnerability scan's reports, the CIS scan's summary and
the restore drill's reports. A seed can count a failed run as a success, and
the first record replaces it. A job with neither is measured from when the
check began watching it, so a new server is not alerted about jobs that have
not had time to run.

On the box, `sudo vps-job-freshness` prints every job's state, and
`sudo cat /var/lib/vps-notify/job-results/<unit>.json` shows one record.

## Writing an upgrade note

Every pull request to the scaffold that changes the host layer (`ansible/`,
apart from the audit plays, their files and role tests) must add an upgrade
note. A note is a new file of its own, `upgrading.d/<YYYY-MM-DD>-<slug>.md`,
so that pull requests adding notes never touch the same lines. The slug uses
lower-case letters, digits and hyphens. The note opens with its heading,
`## <YYYY-MM-DD> — <title>`, with the same date as the file name, and
carries one classification line under the heading:

```
Auto-apply: yes
Auto-apply: verified — <steps>
Auto-apply: no — <the operator action>
```

A server identifies a note by its heading, so a merged heading must not
change: a changed heading reads as a new note, and a server would ask about
it again. The notes are read newest first, in reverse order of file name.
`UPGRADING.md` holds only the instructions for upgrading, and CI refuses a
dated entry added to it.

A change to a path listed in `ansible/host-apply-needs-person.tsv` always
waits for a person on the box, whatever its note says. Add a path there,
with its reason, when its change can grant authority (a new account, key or
sudo right) or cannot be rolled back by restoring files. Add a path to
`ansible/host-apply-transaction.tsv` instead when a mistake in it could lock
people out but restoring the files undoes it; the transaction then covers it.
Mark a row `witness` when only a check from outside can see the mistake.

Choose `no` when a person must decide or do something the server cannot: a
new required inventory variable, a server-repo change that
`check-server-files.sh --fix` does not write, a one-way migration, or a
review of what the play removed. Choose `yes` when the play alone carries the
change. Choose `verified` when the follow-up is mechanical. Its steps,
separated by `; `, come from a fixed list:

- `reboot`: the server reboots itself in the reboot window
  (`host_apply_reboot_schedule`, 17:00 UTC by default), keeping the
  transaction open until the checks pass after the reboot. While the
  transaction is open, the unattended upgrade skips its run, so the checks
  after the reboot judge only the play's changes; the job's record says
  "skipped: a host transaction is open", and the upgrade runs on the next
  day's timer;
- `live-state NAME[,NAME]`: these checks of `scripts/cis/live-state.sh`
  (`audit`, `sysctl`, `sshd`, `pam`, `apparmor`, `motd`, `firewall`) must
  pass after the play, or the change is rolled back. With a `reboot` step,
  they run after the reboot, and the transaction stays open until they pass.
  A note that names `firewall` applies unattended only on a server with an
  external witness.

For example, `Auto-apply: verified — reboot; live-state audit` replaces "run
the site play, reboot in the patch window, then check that `sudo auditctl
-s` shows `enabled 2`". "Open a second session" and "check that a new SSH
session opens" need no step, because every transaction makes those checks.
A server without the transaction treats a `verified` note as `no` and names
its steps in the alert. CI (`scripts/upgrading-notes.py`) refuses a note
without the line, a changed or removed heading, and a host-layer change
without a new note. A pull request opened by Renovate (its author is one of
the Renovate identities in the CI job), which moves pins only, is exempt from
the new-note rule. The box applies the same rule again: a host-layer change
with no new note waits for a person.

## Running the play by hand

Run the play by hand for a first play, after a "Host play needs you" alert,
or on a server that does not apply its own host layer.

1. **See the drift**, from the alert or with `sudo vps-host-apply --status`.
   In the server repo, `git -C scaffold log --oneline <applied>..HEAD` lists
   what the host layer is missing.

2. **Read the notes.** Read the upgrade notes for that range and carry out
   every `Auto-apply: no` action. From the server repo,
   `python3 scaffold/scripts/upgrading-notes.py show --since <date> scaffold`
   prints the notes dated on or after a day, newest first.

3. **Bump the pointer, if Renovate has not.** Where you bump by hand, follow
   docs/14 "Bumping the pointer": check out the commit, run
   `bash scaffold/scripts/server/check-server-files.sh --fix` and
   `bash scaffold/docker/render-caddy-routes.sh`, review `git status`, and
   commit everything the check wrote.

4. **Dry-run, then apply**, from the server repo root, with the repo's own
   inventory and its secret variables (decrypted with your key for the run):
   ```bash
   bash scripts/site-play.sh scaffold/ansible/site-quick.yml --check
   bash scripts/site-play.sh scaffold/ansible/site-quick.yml
   ```
   A server whose inventory still lives in a gitignored `ansible/hosts` runs
   `ansible-playbook -i ansible/hosts scaffold/ansible/site-quick.yml` as
   before. On a restricted-mode server the inventory connects as `admin`.
   Expect **0 failed**. Over a slow link, `sudo vps-host-apply --notes-done`
   runs the same play on the box itself.

5. **Verify.** `sudo vps-conformance` on the box, and the audit bundle when
   the change touches controls:
   `ansible-playbook -i ansible/inventory.yml scaffold/ansible/audit-all.yml`.

## Fail-fast is a feature, not a breakage

Newer scaffold versions **refuse to provision** a box that is missing a control
rather than silently shipping without it. If `site-quick` stops with a `fail:`
message, it is telling you an operator action:

- no dead-man's switch → set `notify_heartbeat_cloudwatch: true` after
  `heartbeat-setup.py setup` (docs/03, Step 10), or set `notify_deadman_url`,
  or `notify_deadman_accept_none: true`
- `notify_ntfy_url` unset → set it, or `notify_alerts_accept_none: true`
- `log_export_s3_uri` unset (with export enabled) → set it, or
  `log_export_accept_none: true`
- admin key == deploy key in restricted mode → give admin a **dedicated** key
  (docs/05), or `deploy_admin_key_allow_shared: true`
- restricted mode without the release tree or the signature gate → set
  `deploy_release_tree: true` and `deploy_verify_signature: true` (docs/15,
  docs/05), or accept the transition posture with
  `deploy_restricted_checkout_ok: true` / `deploy_restricted_unsigned_ok: true`

`scripts/check-inventory.sh`, which the server's CI runs, catches each of
these in the tracked inventory before the play does. Each opt-out is a
documented, deliberate acceptance, not a default you can drift into.

## Rollback

The submodule pointer is just a git ref. If an update misbehaves:
```bash
git revert <the bump commit>          # or: git -C scaffold checkout <old sha>
bash scaffold/scripts/server/check-server-files.sh --fix
git add -A && git commit
```
The compose layer rolls back with the revert's deploy. The host layer does
not follow by itself: `vps-host-apply` refuses a deployed scaffold that does
not descend from the applied one, so a person runs the play
(`bash scripts/site-play.sh scaffold/ansible/site-quick.yml`). The roles are
idempotent, so re-applying the previous scaffold restores the previous
posture, except where a change altered on-disk data; those notes say so.
On a release-tree server `sudo vps-deploy --rollback` as admin switches to
the previous release without a commit.

## Following releases instead of main

The scaffold tags a release, `vYYYY.MM.DD` (or `vYYYY.MM.DD.N` for a later
one the same day), each time CI passes on a commit on `main` that changes
anything shipped. The release notes list the new upgrade notes,
with the `Auto-apply: no` actions first.

Renovate's `git-submodules` manager can follow tags: it updates a submodule
to the newest tag that satisfies the versioning when the submodule's
`branch` in `.gitmodules` names a tag. A server that wants releases rather
than every commit on `main` sets, in its `.gitmodules`,

```
[submodule "scaffold"]
	path = scaffold
	url = https://github.com/uppertoe/vps-base-template.git
	branch = v2026.12.05
```

and adds `"versioning": "loose"` to its existing `matchManagers:
["git-submodules"]` package rule, so that the four-part `.N` tags sort
correctly. Renovate then rewrites `branch` and the pointer together. Two
consequences follow: `git submodule update --remote` no longer works for
that submodule (Renovate's documentation says so), and
`scaffold-drift-check`'s "behind upstream" count still measures against
`main`, so on such a server it reports commits that are not yet released.

## Cadence

- The host lane applies routine and security changes the night after they
  deploy, including SSH, PAM, firewall and Docker changes, inside the host
  transaction. A "Host play needs you" alert is the only one that waits for
  a person; deal with it promptly when the change is security-relevant.
- The quarterly maintenance window (`maintenance-day.yml` opens the reminder
  issue on the first day of January, April, July and October) is the time to
  bump the pins Renovate does not manage, including the pinned Ansible in the
  host-apply role's defaults.
- A quiet drift channel and a passing conformance check mean you are
  current.
