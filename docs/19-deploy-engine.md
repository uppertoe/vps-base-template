# 19 — The deploy engine

Status (2026-12-06): built behind `deploy_engine: deployd` (default
`shell`). A server on the release tree can opt in; the shell wrapper stays
the default until the engine has run on the staging server and the owner
has decided the switchover.

`vps-deployd` is a Go program that runs one deploy and exits. It is not a
daemon, and it listens on nothing. `vps-deploy` stays the entry point, so
the units, the sudo rules, `~/deploy` and the documents that name it do not
change. On a server that has opted in, `vps-deploy` takes the
heavy-operation lock as before (docs/12), waits for apt as before, and then
hands the run to `vps-deployd` with the same arguments.

## 1. Why a program, and why now

The shell wrapper grew to 850 lines, and its recovery rules live in the
order of its statements. A run killed half-way leaves no record of how far
it got, so the next run cannot tell a half-finished switch from a finished
one. Blue/green deploys add more steps that must survive a crash, and
those steps are where a shell script is weakest. The engine therefore
records every step in a journal before it takes the next one, and reads
that journal against the host before it starts.

The engine keeps the shell's safeguards and calls the same helpers for
them. `vps-release` still fetches, verifies the signature, exports, renders
the secrets, switches the link, holds and prunes; the engine never repeats
those steps itself. The rewind guard reads and writes the same
`/var/lib/vps-deploy/last-deployed`. The engine takes the same
`/run/vps-deploy.lock`, so the shell and the engine can never deploy at
once during the migration.

## 2. How a deploy runs

Each state is saved to the journal, with `fsync` on the file and its
directory, before the next one begins.

| State | What happens | If it fails |
|---|---|---|
| plan | `vps-release prepare` (or `previous` and `recheck` for a rollback), the hold, the `COMPOSE_*`/`DOCKER_*` and override refusals, the rewind guard, then the plan (§4) is printed and stored with a fingerprint of its inputs | nothing has changed |
| prepare | disk and inode admission (§7), then `docker compose pull --policy always` | nothing has changed |
| validate | the inputs are read again and must match the fingerprint; the pulled image IDs must match; memory headroom is checked for each blue/green service | nothing has changed |
| activate | the blue/green candidates take traffic (§5), the link is switched, the hold is updated, the hooks run, compose brings the stack up, and the deployed commit is recorded | as the shell: the alert says what is live |
| verify | the five layers (§6) | the shell's automatic-rollback rule (docs/15 §4) |
| commit | image prune, release prune, the rollback notice and the host-play notice | logged; the deploy is committed |

The exit codes are those of the shell, with one addition. Exit 0 means
committed, 1 failed, 2 usage, 3 a held commit skipped, and 4 means a person
must look before another deploy can start. The wrapper's 75 (the heavy lock
timed out) is unchanged.

`sudo vps-deployd status` prints the current or last journal record, and
`sudo vps-deployd plan` prepares the tip and prints its plan without
changing anything else.

## 3. The journal and reconcile

Each run is one JSON file in `/var/lib/vps-deploy/journal/` (directory
0700, files 0600, root only), and a file named `current` names the run that
has not finished. The newest 50 records are kept. A record holds the
commits, the release, the plan, the fingerprint, the image IDs, the
progress of every blue/green relay, the result of each verification layer
and the outcome. It holds no setting's value and no hash of one, because a
hash of a short secret can be guessed.

A run that finds an unfinished record reconciles before anything else. It
reads Caddy's live upstreams, the candidate containers and the link, then:

- if Caddy sends a service to its candidate and the service container is
  ready, Caddy is moved back to the service container;
- if the service container is not ready, compose brings it up again while
  the candidate keeps serving, and Caddy is moved back once it is ready;
- every candidate is then removed;
- a rollback whose hold was not yet recorded has the hold recorded.

Reconcile never moves the link and never touches data. The run that
follows brings the containers to the release the link points at. When the
interrupted run had already switched the link, the run that follows plans
against the release that run started from, so the automatic-rollback rule
judges the change that was actually made. If reconcile cannot reach a safe
state, the record is marked as needing attention, one alert is sent, and
each later run stops at reconcile with exit 4 until the host is safe.

## 4. The plan

The plan compares the resolved Compose configuration of the live release
with that of the new one (`docker compose config --format json` in each
release directory), service by service. It shows the image, user, memory
and pids limits, read-only root, privileged mode, network mode, mounts,
networks, capabilities added and dropped, security options, the files a
bind mount reads that the commit changed, and the declared migration. It
names the settings added, removed and changed, and never shows a value. It
also lists the routes added and removed in `route-access.tsv` and the
hooks the commit changed, and gives each service its strategy with the
reason.

The fingerprint covers the new release's `.release` and `.manifest` (every
file's mode and hash, rendered secrets included), both resolved
configurations and the live link. Validate recomputes it, and the
activation checks the link again, so a release, a setting or a link that
changed after the plan is refused.

A server repo chooses a service's strategy with labels on the service.
These live in the reviewed, signed server repo; nothing is read from an
image's own labels.

| Label | Values | Default |
|---|---|---|
| `vps-scaffold.deploy.strategy` | `blue-green`, `stop-first`, `recreate` | `recreate` |
| `vps-scaffold.deploy.readiness` | the readiness path | `/readyz` |
| `vps-scaffold.deploy.drain` | seconds a replaced container is kept, 30 to 60 | 45 |
| `vps-scaffold.deploy.migration` | `none`, `compatible`, `incompatible` | not declared |
| `vps-scaffold.deploy.release-path` | a public path that answers with `X-Release` | `/healthz` |
| `vps-scaffold.deploy.port` | the port Caddy dials, when the routes do not say | from Caddy |

The plan refuses a blue/green service that publishes a port or uses its
own network mode, and any value it does not recognise. It also refuses any
of these labels on the shared `caddy` and `caddy-init` services, which serve
every app and which several apps' compose files extend (planka, cms-auth,
orchestrator): no per-app step acts on them, and a change to Caddy is the
stack's own recreate, as before.

An app's `deploy.sh` hook runs only while the root `docker-compose.yml`
includes the app, by the rule the route renderer uses (an uncommented
`- apps/<name>/docker-compose.yml` line). The hook of a removed or
quarantined app is not run, and the log says so.

## 5. Blue/green

Blue/green is for first-party apps built on the kit (v0.11.1 or later,
for `/readyz`, `X-Release` and the drain on stop). Compose stays the only
owner of the long-lived container, so the new version reaches it in two
hops, which this document calls the relay.

1. The candidate starts from the new release with `docker compose run -d
   --no-deps --name <app>-candidate`. Compose gives it the service's image,
   user, capabilities, limits, volumes and networks, but no network alias,
   no published port and no restart policy. Caddy can reach it only by its
   own name.
2. The candidate must answer `/readyz` with 200, asked with curl inside
   Caddy's container, over the network and name Caddy will use.
3. Caddy is switched to the candidate through its admin API: the engine
   reads the live configuration, rewrites every upstream that dials
   `<app>:<port>`, and posts the result to `/load` with the configuration's
   ETag. Caddy validates the whole configuration before it replaces the
   running one, and requests already in flight finish on the old handlers.
4. Each of the app's sites is asked through the local Caddy, and must
   answer with the candidate's `X-Release`.
5. The link is switched and the hooks run.
6. The old container is kept for the drain time, then compose recreates
   the service from the new release.
7. The new service container must be ready and report the candidate's
   release; Caddy is switched back to it, and the sites are asked again.
8. The candidate is kept for the drain time, then removed.

If the candidate fails at steps 1 to 4, Caddy is moved back to the old
container (which never stopped), the candidate is removed, the link is not
switched, nothing else changes, and the commit is held as after a
rollback. After step 6 the old version is gone, so a failure leaves Caddy
on the candidate, which is the verified new version; the deploy exits 4,
and the next run finishes the relay. No data is ever restored.

The two versions run together for about a minute against the same data
volume. A schema change must therefore be compatible in both directions
(expand, then contract in a later release), or the service declares
`vps-scaffold.deploy.migration: incompatible` and is brought up
stop-first. The kit's singleton-job lease keeps the two from both running
a background job.

A blue/green service is brought up stop-first, with the reason in the plan
and in an alert, in three cases only: it declares an incompatible
migration, a network it is on changed its definition (compose recreates
that network), or there is no memory for a second copy. The memory test
is: `MemAvailable` must cover one and a half times what the live container
uses now (at least 32 MiB, at most its limit) plus a reserve of 128 MiB
(`DEPLOY_MEMORY_RESERVE_MB`). The engine never falls back silently.

### Caddy's admin API

Before this change Caddy's admin API listened on TCP `127.0.0.1:2019`
inside its container, and only the healthcheck used it. It now listens only
on a unix socket, `/run/caddy-admin/admin.sock`, mode 0600, on a tmpfs
inside the Caddy container, owned by Caddy's own uid (`run-caddy.sh`). No
TCP listener remains. The healthcheck asks the socket with the image's
curl. Root on the host reaches the socket through
`/proc/<caddy pid>/root/`, so no path is published to the host and no
other container can reach it. A configuration loaded through the API lasts
only until Caddy restarts; Caddy then reads its Caddyfile again, which
always routes to the service containers.

## 6. Verification

A deploy is committed only when every configured layer passes.

| Layer | What is checked | When it is skipped |
|---|---|---|
| local | `vps-deploy-probes`, as before: each site through the local Caddy, gated sites send 302 to sign-in with and without a forged identity | never |
| release | each relayed app's sites answer through the local Caddy with the new `X-Release` | no blue/green service changed |
| external | each site in `route-access.tsv` through public DNS, with the certificate verified, answers below 500 | a host not in public DNS; `DEPLOY_VERIFY_EXTERNAL=0`; `deploy-probes.skip` |
| smoke | `/etc/vps-scaffold/deploy-smoke`, run with the deploy as JSON on stdin, exits 0 | the hook is absent (the default) |
| negative | a gated site refuses a deep path sent with forged `Remote-User`, `Remote-Email` and `Remote-Groups`; no candidate name is routable through Caddy | never |

The smoke hook is where a synthetic test identity belongs. It is not
configured by default. It must be a root-owned executable that no one else
can write, in a directory no one else can write, and the engine refuses
anything else rather than run it as root. Its credentials are the hook's
own business and live in SOPS like any other secret.

## 7. Admission

Before the pull, and again before the new containers start (when an app
may migrate its data), the engine checks Docker's root directory,
`/opt/deploy-releases` and `/var/lib/vps-deploy`. Each must have at least
1024 MB free (`DEPLOY_MIN_FREE_MB`) and 50,000 free inodes
(`DEPLOY_MIN_FREE_INODES`). A deploy that fails the check changes nothing,
and the message names the path, what is free, what is needed and how to
free space.

## 8. Shipping the binary

Two ways were weighed. Building on each server with a pinned Go toolchain
puts a 250 MB compiler on every 2 GB server, runs a build on a single vCPU
beside the apps, and is an on-host build, which the platform avoids.
Building in CI and committing a checksum keeps the server small, and the
trust still comes from a reviewed, signed commit.

The engine is built in CI and its checksum is committed. The build is
reproducible: the module uses the standard library only (no third-party
code at all), the toolchain is a Go image pinned by digest, and the build
has no cgo, no paths, no VCS stamp and no build ID.
`bash deployd/build.sh` rebuilds both architectures and compares them with
the committed `deployd/SHA256SUMS`, which CI does on every pull request, so
a reviewer can check on any machine that the checksum belongs to the
source. On a merge to `main` the release workflow publishes the two
binaries as the `deployd-v<version>` release. The deploy-user role
downloads the binary for the server's architecture and installs it only if
it matches the checksum in the scaffold commit the play runs from; the
release host is untrusted transport. A server without GitHub access can
set `deploy_engine_binary_src` to a copy on the controller, which is
checked against the same checksum.

A Renovate bump of the Go image changes the bytes, so the bump also needs a
rebuilt `SHA256SUMS`. CI fails until it has one, which is intended.

## 9. Migration

1. Merge the engine; the role installs nothing until a server opts in.
2. Opt the staging server in (`deploy_engine: deployd`), run the site
   play, and deploy.
3. Opt one app into blue/green with the strategy label in its compose
   file, and watch the relay on the staging server.
4. Then production, one server at a time, once the owner decides.

`deploy_engine: deployd` requires `deploy_release_tree: true`; the
checkout layout keeps the shell. Setting `deploy_engine: shell` again
returns a server to the shell wrapper on the next play, and the journal
stays where it is.

## 10. Security notes (defensive)

- The engine runs only as root, through `vps-deploy`, under the
  heavy-operation lock; started directly without the lock it refuses.
- Every child runs by absolute path with a fixed environment, never through
  a shell. Names that reach the docker CLI are checked against a strict
  pattern first.
- Files are read from a release only inside the release, after resolving
  links.
- The journal and the plan carry setting names, never values or hashes of
  values. The compose configuration, which holds values, is hashed only as
  a whole, together with everything else in the fingerprint.
- The candidate has no network alias, no published port and no restart
  policy. The negative layer checks that it cannot be reached by name
  through Caddy.
- Caddy's admin API has no TCP listener. The socket is 0600 on a tmpfs in
  the Caddy container, reachable only by Caddy's uid and by root on the
  host.
- The smoke hook runs only when root owns it and no one else can write it
  or its directory.

## 11. Testing

- `deployd/` unit tests cover each state, every refusal, each relay
  failure and each verification layer against an in-memory host.
- The crash tests kill a real process with SIGKILL at every durable step
  (63 points over four scenarios: a full blue/green deploy, a failing
  candidate, a candidate serving the wrong release and an automatic
  rollback), then run a fresh process and check that Caddy never routed to
  a stopped container, that no candidate is left and that the host ends in
  the expected state.
- `test_vps_deploy.sh` checks that the wrapper hands over only when the
  engine is enabled, and that the shell path is unchanged otherwise.
- The Lima end-to-end run (`deployd/e2e/`) deploys a made-up server repo
  with two apps from vps-app-template, one on blue/green, 100 times under
  continuous traffic, then kills deploys at random points.

## 12. Open decisions

- When to switch production servers over, and in which order.
- Whether blue/green should become the default for kit apps that declare
  `migration: none`, instead of opt-in.
- Whether a failed candidate should hold its commit (it does now, as after
  a rollback), or let the next push try again without `vps-release
  unhold`.
- Who provisions the synthetic identity for the smoke hook, once the
  gateway can issue a service session.
