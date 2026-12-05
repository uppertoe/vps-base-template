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
| **Host / Ansible** | hardening roles, timers, scripts, the wrappers | `vps-host-apply` on the box runs `site-quick.yml` against itself from the deployed release, unless an `UPGRADING.md` entry in the range says `Auto-apply: no` | the next nightly window (13:10 UTC by default) after the deploy |

On a server where Renovate manages the `scaffold` submodule (every server
made from the instance template), Renovate opens the bump pull request, its
post-upgrade task runs `scripts/check-server-files.sh --fix` so the shared
files and workflow callers match the new commit, CI passes, and the merge
deploys. From then on `run-caddy.sh`, the compose base and the route renderer
are live, and what a role installs waits for the host lane.

## The host lane

`vps-host-apply.timer` starts `vps-host-apply` each night in the
maintenance window. In order, it:

1. exits quietly when the scaffold the last site play applied
   (`/var/lib/vps-site-applied`) is the one deployed (`scaffold=` in
   `/opt/deploy/.release`);
2. stops with a reason unless the server is on the release tree (docs/15),
   the repo carries `ansible/inventory.yml`, a site play has run once since
   the host-apply role was installed, and the deployed scaffold descends from
   the applied one;
3. reads the `UPGRADING.md` entries the deployed scaffold has and the applied
   one lacks. If any says `Auto-apply: no — <action>`, it sends one **"Host
   play needs you"** alert naming the actions and stops;
4. stops when `host_auto_apply` is false or `/etc/vps/host-auto-apply.hold`
   exists;
5. takes the site-play lock, decrypts the play's secret variables into a
   root-only file under `/run`, and runs `site-quick.yml` with `-c local` from
   `/opt/deploy-releases/<commit>` as the transient unit
   `vps-host-apply-check` (with `--check`) and then `vps-host-apply-run`,
   each with memory and CPU limits;
6. on success, the play records the applied scaffold and re-baselines AIDE
   as any play does, and `vps-conformance` runs. On failure, one **"Host play
   failed"** alert carries the failing lines with the secret values removed,
   and the apply is not retried until a newer scaffold is deployed.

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
| **"Host play needs you"** | Carry out the actions the alert names (they are the entries' `Auto-apply: no` lines). Then run the play from a laptop (below), or on the box run `sudo vps-host-apply --notes-done`. |
| **"Host play failed"** | Read `journalctl -u vps-host-apply-run` (or `-check`), fix the cause, then run `sudo vps-host-apply --retry`. |
| You want to know what will happen | `sudo vps-host-apply --status` prints one sentence; the "Host play due" alerts carry the same sentence. |
| You want the host layer left alone for a while | `sudo touch /etc/vps/host-auto-apply.hold`, and remove the file afterwards. To turn the apply off for a server, set `host_auto_apply: false` in the inventory and run one play. |
| A play from a laptop refuses to start because another play holds the lock | Wait for it. If no play is running (one failed part-way), `sudo vps-site-lock release --force`. |

Two alerts still say when the host layer is behind:

- **"Host play due"**, sent by `vps-deploy` when a deploy moved the scaffold
  pointer, and repeated weekly by `scaffold-drift-check` while the deployed
  scaffold differs from the applied one. Each now says whether the server
  will apply it itself in the window, or why a person must.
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

## Writing an upgrade note

Every pull request to the scaffold that changes the host layer (`ansible/`,
apart from the audit plays, their files and role tests) must add an
`UPGRADING.md` entry, and every entry carries one classification line under
its heading:

```
Auto-apply: yes
Auto-apply: no — <the operator action>
```

Choose `no` when a person must do anything before the unattended play, or
instead of it: a new required inventory variable, a server-repo change that
`check-server-files.sh --fix` does not write, a one-way migration, or a play
that must run at a particular time. Choose `yes` when the play alone carries
the change. CI (`scripts/upgrading-notes.py`) refuses an entry without the
line and a host-layer change without a new entry. Renovate branches, which
move pins only, are exempt from the new-entry rule.

## Running the play by hand

Run the play by hand for a first play, after a "Host play needs you" alert,
or on a server that does not apply its own host layer.

1. **See the drift**, from the alert or with `sudo vps-host-apply --status`.
   In the server repo, `git -C scaffold log --oneline <applied>..HEAD` lists
   what the host layer is missing.

2. **Read the notes.** Read the `UPGRADING.md` entries for that range and
   carry out every `Auto-apply: no` action.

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

- `notify_deadman_url` unset → set it, or `notify_deadman_accept_none: true`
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
posture, except where a change altered on-disk data; those entries say so.
On a release-tree server `sudo vps-deploy --rollback` as admin switches to
the previous release without a commit.

## Following releases instead of main

The scaffold tags a release, `vYYYY.MM.DD` (or `vYYYY.MM.DD.N` for a later
one the same day), each time CI passes on a commit on `main` that changes
anything shipped. The release notes list the new `UPGRADING.md` entries,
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
  deploy. A "Host play needs you" alert is the only one that waits for a
  person; deal with it promptly when the change is security-relevant.
- The quarterly maintenance window (`maintenance-day.yml` opens the reminder
  issue on the first day of January, April, July and October) is the time to
  bump the pins Renovate does not manage, including the pinned Ansible in the
  host-apply role's defaults.
- A quiet drift channel and a passing conformance check mean you are
  current.
