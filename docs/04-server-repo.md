# Server Repo Structure

Each VPS has its own git repo, created from
[server-instance-template](https://github.com/uppertoe/server-instance-template),
which has this scaffold wired in as the `scaffold/` submodule. The files a
server repo must carry outside `scaffold/` (its CI workflows, the `scripts/`
shims, the ignore rules) are the scaffold's canonical set under
`server-files/`, kept in step by `scripts/check-server-files.sh`; see
[14-server-tooling.md](14-server-tooling.md).

## Creating a server repo

Create the repo from
[server-instance-template](https://github.com/uppertoe/server-instance-template)
on GitHub ("Use this template"). It already carries the scaffold as a
submodule over HTTPS, which the release tree requires
([15-release-tree.md](15-release-tree.md)). If you add the submodule by hand,
use the HTTPS URL:

```bash
git submodule add https://github.com/uppertoe/vps-base-template.git scaffold
```

Then run `bash scripts/setup.sh`, which lists what to fill in and in what
order: commit signing, the encryption keys in `.sops.yaml`, the inventory
(`cp ansible/hosts.example ansible/hosts`), and the domain, which goes into
the encrypted root settings rather than a plaintext `.env`:

```bash
printf '%s' example.org | bash scripts/set-app-secret.sh --root DOMAIN
```

## Structure

```
server-myserver/
├── scaffold/                    ← vps-scaffold submodule
├── apps/
│   └── myapp/
│       ├── docker-compose.yml   ← pulls image from Docker Hub
│       ├── .env.example         ← committed: lists required vars (no values)
│       └── myapp.caddy          ← Caddy routing snippet
├── Caddyfile                    ← base Caddy config
├── .generated/caddy/            ← rendered bundle (committed, CI-checked)
│   ├── apps.caddy               ← all app routes, mounted into Caddy
│   ├── networks.yml             ← per-app proxy-network wiring
│   ├── route-access.tsv         ← each site's access rules, for the auth service
│   ├── app-roles.tsv            ← each app's roles and paths, for the auth service
│   └── member-readers.tsv       ← the groups each app may read, for the auth service
├── Caddyfile.local              ← local dev (self-signed certs)
├── docker-compose.yml           ← includes scaffold base + each app
├── docker-compose.override.yml.example
├── .env.example                 ← committed: DOMAIN, ACME_EMAIL
├── .sops.yaml                   ← SOPS recipients (docs/13)
├── secrets/                     ← SOPS-encrypted env files, rendered at deploy
├── .gitignore
└── ansible/
    └── hosts.example
```

## Adding an app

Each app gets a folder in `apps/`. There are two conventions: the three files —
compose, env, and caddy snippet — and the web-facing service being named after
the app folder (`apps/myapp/` → service `myapp`). Services, volumes, and
environment variables are otherwise specific to each app and written by hand.

Networking is generated, not hand-written: the scaffold gives every app its own
private proxy network (`myapp_proxy`), attaches Caddy to all of them, and each
app only to its own. Apps can never reach each other's backends or forge the
`Remote-*` auth headers. Don't add proxy networks to app compose files; private
backend networks (app ↔ its own db) are yours to define as usual.

**`apps/myapp/docker-compose.yml`** — pull image and apply the CIS Docker §5
runtime hardening block (see below):
```yaml
services:
  myapp:
    image: yourorg/myapp:1.2.3@sha256:…   # pin a digest, never :latest
    restart: unless-stopped
    env_file: apps/myapp/.env
    # --- CIS Docker §5 runtime hardening ---
    user: "1000:1000"            # run non-root (match your image's user)
    cap_drop: [ALL]              # drop all caps, add back only what you need
    security_opt:
      - no-new-privileges:true
    read_only: true              # immutable root fs; writable paths via tmpfs/volumes
    tmpfs: [/tmp]
    mem_limit: 256m              # bound memory (2 GB host)
    pids_limit: 256              # fork-bomb guard
    healthcheck:
      test: ["CMD", "…"]
      interval: 15s
      timeout: 5s
      retries: 3
    # ----------------------------------------
```

If the app keeps data in a named volume, add a backup service for the volume
([03-provisioning-a-server.md](03-provisioning-a-server.md), step 9). If the
volume holds nothing worth keeping, list it in `backup/exempt-volumes.txt`
with the reason. `check-server-files.sh` warns about a volume that has
neither ([14-server-tooling.md](14-server-tooling.md), "Backup coverage").

### Container hardening (CIS Docker §5)

Every app container should carry the block above. These controls are verified on
the running stack by `scaffold/ansible/audit-compose.yml` and linted in CI, so a
container that skips them shows up as a finding. The rules:

| Control | Why |
|---------|-----|
| `image: …@sha256:` digest, never `:latest` | reproducible, tamper-evident pulls (weekly digest-freshness check flags drift; Renovate, run by the fleet's self-hosted runner, opens the bump pull requests) |
| `user:` non-root | a container escape lands as an unprivileged user |
| `cap_drop: [ALL]` (+ minimal `cap_add`) | remove kernel capabilities the app never uses |
| `security_opt: [no-new-privileges:true]` | block setuid privilege escalation (also a daemon default) |
| `read_only: true` + `tmpfs`/named volumes | tamper-resistant root filesystem |
| `mem_limit` + `pids_limit` | contain a single app from exhausting the 2 GB host |
| `healthcheck` | the deploy waits for health; surfaces crash-loops |
| never set `privileged: true`, never mount `/var/run/docker.sock` | both hand the host to the container |

The base `caddy` service and the bundled `auth` app already follow this pattern —
copy from them. Caddy is the one documented exception that keeps a single
capability (`NET_BIND_SERVICE`) so it can bind ports 80/443 as non-root.

**`apps/myapp/.env.example`** — commit this, listing every variable:
```bash
DATABASE_URL=
SECRET_KEY=
```

**`apps/myapp/myapp.caddy`** — routing snippet, uses `{$DOMAIN}` from server `.env`:
```
myapp.{$DOMAIN} {
    reverse_proxy myapp:3000
}
```

Then add one line to the root `docker-compose.yml`:
```yaml
include:
  - scaffold/docker/caddy.base.yml
  - .generated/caddy/networks.yml
  - apps/myapp/docker-compose.yml   ← add this
```

and re-render the committed bundle:
```bash
bash scaffold/docker/render-caddy-routes.sh
git add .generated
```

The renderer regenerates `.generated/caddy/apps.caddy` (every app's routes —
Caddy mounts this file instead of the deploy repo, keeping `.env` and backup
secrets off the reverse proxy), `.generated/caddy/networks.yml` (the per-app
proxy networks), `.generated/caddy/route-access.tsv` (who can reach each
site, described below), `.generated/caddy/app-roles.tsv` (the roles and
paths of every app guarded by role, which the auth service reads as
`APP_ROLES_FILE`; docs/07 "Protecting an app") and
`.generated/caddy/member-readers.tsv` (the groups each app may read from the
gateway, described under "An app that reads group members" below). All five
are committed like lockfiles; CI fails if they drift from the
sources, and `audit-compose.yml` fails at runtime if two apps ever share a
proxy network.

The renderer also refuses a site that does not declare who may reach it.
Every site block must import a role guard (`role`, `role_gate`,
`role_gate_person`, `role_redir`, or `auth_gate_role` written out in a route) or use `forward_auth` to another
sign-in service, or carry a marker on a comment line just above its address
or inside the block:

```caddyfile
# scaffold-lint: public -- the feed checks its own token
rvg.{$DOMAIN} {
```

A forgotten gate on a new app therefore fails the render, and CI with it,
instead of reaching the server. The renderer refuses the older guards too
(`protected` and its forms, `auth_gate` and its variants, and the other
`*_gate` and `*_redir` snippets), naming the snippet, because the gateway no
longer accepts them. The markers and role guards are collected into
`.generated/caddy/route-access.tsv`, which the auth service shows to
administrators as a "who can reach what" table. Each row is `host`, a kind
(`roles` or `public`) and a value. The value of a `roles` row is the app and
the role its guard names.

A site that has a gate may still serve some paths without one: a public QR
view beside a gated editor, a webhook that checks its own signature, a
calendar feed that a calendar app fetches with a token in the URL. The renderer
requires each such path to be declared, so the table shows the open paths of
a gated site and not only its gate. Inside a site that has a guard, every
`handle`, `handle_path` or `route` block that serves something itself must
either be guarded or carry this marker. A `reverse_proxy`, `file_server` or
`respond` line serves, and so does an `import`, because a snippet can wrap a
proxy; only the role guards, the strip snippets and `error_pages` are known
to serve nothing. The same holds at the top level of the site. The marker is
written inside the block or on the comment line just above it (a named
matcher may sit between):

```caddyfile
	@public path / /Q/* /files/* /healthz /static/*
	handle @public {
		# scaffold-lint: open-path -- / /Q/* /files/* /healthz /static/*: the emergency view, read without signing in
		route {
			import strip_client_identity
			reverse_proxy air-db:8000 {
				import strip_auth_cookie
			}
		}
	}
```

The marker is listed in `route-access.tsv` as a `public` row whose value is
the text after `--`, so it must name the paths, then a colon, then the reason.
A block counts as guarded when a guard import or `forward_auth` appears inside
it, inside a `route` block nested in it, or in an enclosing block; a guard in
a sibling `handle` block covers only that block. A guard import in an
enclosing block covers a nested `handle` or `handle_path` only when the guard
sits inside a `route` block or the nested block sits inside one, because
Caddy otherwise runs the nested block before the guard. A `forward_auth`,
which Caddy runs before any `handle`, covers the blocks nested beside it. A comment line never counts
as code, a `handle_errors` block is not a door, and a site without any guard
is governed by the `public` marker alone. A block that serves without a guard
and without the marker fails the render with the file and line of the block.

The renderer reads each snippet on its own, so it cannot tell whether a
snippet that a route imports is defined anywhere. Server CI therefore loads
the assembled routes in the pinned Caddy, with no network and no secrets,
and fails if Caddy would refuse them; an import of a snippet that no file
defines is the usual cause, such as `error_pages` without the site builder
or `role_gate_person` with an older gateway catalogue. On the box the same
fault would stop Caddy and every site with it. Run the check locally after
rendering, with Docker running:

```bash
bash scaffold/scripts/server/check-caddy-adapt.sh
```

### Push to deploy for a first-party app

Once an app is on a server, each push to the app's `main` reaches the server
in about fifteen minutes, with no one merging by hand:

1. The app's CI publishes the image and starts a Renovate "servers pass" on
   the fleet's Renovate runner.
2. Renovate runs on the fleet's server repositories, which the runner's
   workflow lists, and updates the first-party digest pull request wherever
   the image is used.
3. When CI passes on that pull request, Renovate Automerge
   (`.github/workflows/renovate-automerge.yml`) merges it with this
   repository's own token and starts Deploy Ping, and the server deploys.

Renovate Automerge also merges the third-party digest and scaffold bumps
minutes after their checks pass, instead of at the next daily run. It merges
only what Renovate marked for automerge, so `renovate.json5` still decides.

Two things set this up, both once:

- **A server** is listed in the servers job's matrix in
  `uppertoe/renovate-runner`'s `renovate.yml` (one line), and its
  `renovate.json5` lists the app's image namespace in the first-party group.
  The list is the boundary: only those repositories get the servers job's
  token and its scaffold-bump command.
- **An app** holds the repository secret `RENOVATE_DISPATCH_TOKEN`, a
  fine-grained token with Actions read/write on the Renovate runner and
  nothing else (the runner's README describes it). Without it, new images
  wait for Renovate's daily run.

A static site built by the orchestrator does not use Renovate: its webhook
rebuilds the site on every push, as `docs/DEPLOYING.md` in
vps-static-site-template describes.

### An app that reads group members

Group membership is set in the gateway, and an app learns a signed-in
person's roles in it from `Remote-Roles` on each request. An app that must act
when nobody is signed in, such as a weekly email to a group, reads the group's
members from the gateway's members endpoint at the moment it needs them, and
keeps no copy.

Put the groups the app reads in a marker line in the app's snippet;
vps-app-kit writes it from the app's `app.yaml`:

    # scaffold-members: <groups> -- <why>

The groups are separated by spaces or commas, and the text after ` -- ` is
for the app and for people reading the snippet. An app may carry several
marker lines, and the renderer takes every group they name. A group name
follows the gateway's grammar, `^[a-z0-9][a-z0-9_-]*$`: lower case letters,
digits, hyphens and underscores, starting with a letter or digit. The
renderer refuses any other name, a marker that names no group, and the base
roles `admin`, `user` and `guest` in any case.

The renderer then gives the app an internal network, `<app>_members`, which
only the gateway and that app join. On that network the gateway answers as
`auth-members`, so the app reaches `http://auth-members:8081` and no other
app can. Never put an app on `auth_proxy`, and never publish
port 8081. The compose audit accepts the gateway on each `*_members` network
and fails a second app on one.

The renderer also writes `.generated/caddy/member-readers.tsv`, one
`<app><TAB><group>` line for each group an app may read, and writes it with
its header alone when no app has a marker. The gateway reads it as its list
of readers once `apps/auth/docker-compose.yml` mounts it:

```yaml
    environment:
      - MEMBER_READERS_FILE=/etc/vps-auth/member-readers.tsv
    volumes:
      - ../../.generated/caddy/member-readers.tsv:/etc/vps-auth/member-readers.tsv:ro
```

An app whose sites belong to a second gateway (docs/07, "A second gateway
for another domain") reads from that gateway instead: its row is written to
`.generated/caddy/<gateway>/member-readers.tsv`, its members network joins
that gateway, which answers there as `auth-members` too, and its token goes
in that gateway's `.env`.

The only secret for each app is its token. Put it in `apps/auth/.env`:

    MEMBER_READER_TOKEN_<APP>=<openssl rand -hex 32>   # the app's name upper-cased, - as _

and the same value in `apps/<app>/.env`:

    GATEWAY_MEMBERS_URL=http://auth-members:8081
    GATEWAY_MEMBERS_TOKEN=<the same token>

The gateway still accepts `MEMBER_READERS=<app>=<group>,<group>` in
`apps/auth/.env` and takes the union of it and the file, but a server whose
apps carry the marker no longer needs it.

After deploying, `docker compose exec <app> /app -members <group>` shows what
the app receives. The gateway's README ("Group members for apps") describes
the endpoint, and its access log lists each app's reads.

### What an app may declare

An app built with vps-app-kit carries a declaration in its image, as the
label `org.vps-app-kit.declaration`. The declaration records the app's data
class, the outside services and mail server it sends information to, its
roles, card roles and card pages, the groups whose members it reads, and the
paths it opens without a sign-in. Before each deploy, vps-deploy reads the
declaration of every image by digest, without running the image, and
compares it with what this server allows. The server CI makes the same
comparison on each pull request, so Renovate does not merge a digest that
fails it. The check is `scaffold/scripts/server/check-app-declarations.py`.

The server allows what its repo already records:

| What the image declares | What the server compares it with |
|---|---|
| Its data class | `provision_data_class` in `ansible/inventory.yml`, or the lower class in the app's `scaffold-data` marker |
| The hosts it sends information to, its mail server included | The app's `scaffold-egress` marker |
| Its card roles and card pages | The `scaffold-card-roles` and `scaffold-card-pages` markers in the app's snippet |
| Its roles, members groups and open paths | The `scaffold-roles`, `scaffold-members` and `scaffold-lint: open-path` markers in the app's snippet |

Two of these markers are the server owner's, and the kit never writes them.
Add them to the app's snippet, and keep them when you copy a newer snippet
from the app:

    # scaffold-data: personal -- <why>
    # scaffold-egress: api.example.org email-smtp.ap-southeast-2.amazonaws.com -- <why>

The `scaffold-data` marker keeps one app below the server's class, such as
an app that should hold personal information only, on a server set up for
health information. It takes `none`, `personal` or `health`, and a class
above the server's has no effect. The `scaffold-egress` marker lists every
host the app may send information to, separated by spaces. Both need the
text after ` -- `, and check-server-files fails on a marker it cannot read.

vps-deploy holds an image back in these cases:

- The image declares a data class above the server's, or above the app's
  `scaffold-data` marker.
- The app's snippet grants card roles or card pages that the image does not
  declare.
- The image sends information to a host that the app's `scaffold-egress`
  marker does not list, and `.scaffold-server.yml` sets
  `egress_enforced: true`.
- A first-party image carries no declaration, and `.scaffold-server.yml` sets
  `image_signing_enforced: true`.
- The image's declaration cannot be read.

When an image is held back, the services that run it keep the containers
they had, the app's `deploy.sh` is skipped, and the rest of the deploy goes
ahead. One alert names each app held back and the reason. If the new
declaration is intended, change the inventory or the app's markers and push,
and the deploy that follows brings the new image up. If it is not intended,
correct the app and publish a new image.

Anything else that differs is a warning, in the deploy log and in CI, and
holds nothing back. A new outside host is a warning while egress is not
enforced, and so is a first-party image with no declaration while signing is
not enforced. Roles or members groups that the snippet does not list, open
paths that differ in either direction, and an image that names itself
differently from its folder are warnings too, because each of them fails
closed: a page or group that the server has not set up is refused, never
opened. Images
built outside the kit, such as Postgres and Caddy, carry no declaration and
are only noted.

If the check cannot run at all, vps-deploy refuses the whole deploy with one
alert, and the running release does not change, as after a failed pull.

### Static-asset caching (fingerprint to cache forever)

The renderer stamps every site with a static-asset cache rule, so an app gets
long-lived caching for free — it just has to serve **fingerprinted** asset URLs.
A fingerprinted URL changes whenever the bytes change, so the browser may cache
it for a year and never revalidate: no round-trip, and on a gated app (behind
a role guard) no repeat hit on the gateway check either — a warm
asset never touches the network. That is the fix for the slow-navigation feel of
a gated app whose CSS/JS/fonts are re-fetched (or 304-revalidated) on every page
load. Prefer this over making `/static` public: the assets stay behind the login
wall, and invalidation is exact (by content), not a time-based guess.

These fingerprint conventions are honoured — use whichever your stack emits:

| Convention | Example | Emitted by |
|---|---|---|
| content hash in the filename | `app.9f3a1c2b.css` | Vite, webpack, esbuild, Django `ManifestStaticFilesStorage` / WhiteNoise, Rails digests, Hugo `fingerprint` |
| Hugo's processed-image name | `photo_hu_9f3a1c2b4d5e6f70.webp` | Hugo image processing (`.Resize`, `.Process`); the hash covers the source bytes and the options |
| a `?v=` build tag on the URL | `coffee.css?v=9f3a1c2b` | hand-rolled cache-busting (a template helper that appends a per-file hash) |

Matching any of them, the renderer sets `Cache-Control: private, max-age=31536000,
immutable`. `private` (not `public`) keeps gated assets out of any shared/CDN
cache. The rules are scoped to static file extensions, so a *document* URL that
carries `?v=` is never frozen, and the header is set only if the app didn't set
its own `Cache-Control` — so an app can still override. An app that serves
**un-fingerprinted** assets matches neither rule and keeps its existing ETag
revalidation, so this is a no-op until the app opts in by fingerprinting.

## Memory on a 2 GB host

These boxes are small and their swap is encrypted, so a page faulted back in
costs a decrypt on a single vCPU. An app that sits idle between visitors gets
its working set evicted and the next visitor waits seconds for it — measured
on prod-rch-vps, a first request took 3.9 s with the process mostly in swap
and 18 ms once resident. `vm.swappiness` is therefore 10 rather than the
distro's 60, so the kernel reclaims page cache (cheap to re-read) before it
pages out anonymous memory.

### Swap: zram first, the encrypted file as overflow

The host has two swap devices, and the kernel fills the one with the higher
priority before it touches the other:

| Device | Priority | What it is | Cost of a page |
|---|---|---|---|
| `/dev/zram0` | 100 (`host_swap_zram_priority`) | compressed pages held in RAM; half of RAM capped at 2 GB (`host_swap_zram_size: auto`), zstd | microseconds of CPU, no I/O, nothing leaves RAM |
| `/dev/mapper/cryptswap` | 10 (`host_swapfile_priority`) | the random-key dm-crypt mapping over `/swapfile` on the root filesystem | a loop device, a decrypt and a disk write on one vCPU |

The file is kept as overflow because zram's capacity is the uncompressed size
and its RAM cost when full is a third to a half of that; a workload that
genuinely exceeds RAM still needs somewhere to go, and a 4 GB file that is
rarely reached is cheaper than an OOM kill. The 2026-11-01 stop on
prod-rch-vps followed thirty seconds of writing about 200 MiB to that file
while the kernel was reclaiming hard; with zram in front, the same burst stays
in RAM. Encryption at rest is unaffected: zram never writes anywhere, and the
file is still re-keyed every boot.

`vm.swappiness` stays at 10. It decides how readily anonymous memory is
evicted at all, not which device receives it, and an idle app's working set
faulted back from zram is still a wait for the next visitor, so the no-swap
slice below remains the real protection for the user-facing tier. A higher
value would push the batch and data tiers into zram sooner and spend the
single vCPU on compression nobody is waiting on. earlyoom keeps `-m 5 -s 10`:
its percentages are of `SwapTotal`, which now includes the zram device, so it
still acts only when both memory and swap are nearly exhausted; the memory
tiers below are what bound the estate's swap use in practice.

Check it with `swapon --show` (both devices, zram with the higher priority)
and `zramctl` (algorithm, data and compressed sizes). The size and algorithm
are set in `/etc/systemd/zram-generator.conf`, which `systemd-zram-generator`
turns into `dev-zram0.swap`; a change there takes effect at the next boot
because the role never swaps a live device off.

### Memory tiers: every container in a slice

The docker role installs four systemd slices. `vps.slice` is the parent and
the one ceiling the whole estate shares; the other three are its children by
name (`vps-noswap.slice` is a child of `vps.slice` because systemd nests
`a-b.slice` under `a.slice`), so the parent's limits bind all of them: cgroup
v2 enforces the smallest limit found along the path.

| Slice | Default cap | Swap | Who goes here |
|---|---|---|---|
| `vps.slice` | `MemoryMax=1600M`, `MemorySwapMax=1024M` (`docker_slice_memory_max`, `docker_slice_swap_max`) | the allowance for the tiers below | nothing directly; the parent of the three tiers |
| `vps-noswap.slice` | `1100M` (`docker_noswap_memory_max`) | none (`MemorySwapMax=0`) | every container a visitor waits on |
| `vps-noswap-front.slice` | the no-swap tier's | none (inherited) | Caddy and the auth gateway only; adds CPU priority (below) |
| `vps-batch.slice` | `700M` (`docker_batch_memory_max`) | allowed | jobs nobody is waiting on: allocation runs, site builds, narration |
| `vps-data.slice` | `900M` (`docker_data_memory_max`) | allowed | Postgres, Redis, and the apps a deployment keeps out of the no-swap tier |

**Every long-running container must name one of the three tiers in
`cgroup_parent`.** A container that names none lands in `system.slice` beside
dockerd and sshd, beneath no collective cap, and its `mem_limit` is then the
only thing between a database vacuum and the host. The compose audit reports
that as `memory_tier` (WARN) for every container except one-shot init
containers; except it in `audit_compose_exceptions` only with a reason.

The arithmetic, for a 1967 MiB host: the parent's 1600 MiB leaves 367 MiB of
RAM outside the estate for dockerd, journald, auditd, the hourly backup (125
MiB peak) and a site play, as a ceiling rather than a reservation. The tier
caps sum to 2700 MiB, above the parent on purpose, in the same way that
`mem_limit`s sum above the tiers: each is what one tier may take while the
others are quiet. Three things have to hold. The no-swap cap must sit below
the parent by enough for the other tiers' resident minimum (1600 − 1100 = 500
MiB; batch and data sit near 115 MiB and 200 MiB at rest), because the
no-swap tier cannot be reclaimed. The parent plus its swap allowance (1600 +
1024 = 2624 MiB) must stay below the sum of the tier caps, so no tier can
reach its own ceiling while the others are full. And the swap allowance
should be about the zram device's size (983 MiB on this host), so the
estate's swap stays in RAM in the common case. When both parent limits are
exhausted the kernel OOM-kills inside `vps.slice` and compose restarts the
container, which is the failure we want instead of the host paging itself
into a wedge. All five values are role variables; change them together.

### CPU priority

The same slices set the order in which work gets the vCPU when more than one
thing wants it. A weight reserves nothing: when the vCPU is idle, any job may
use all of it.

| Slice | `CPUWeight` | Variable | What it ranks |
|---|---|---|---|
| `vps-noswap-front.slice` | 400 | `docker_front_cpu_weight` | Caddy and the auth gateway, ahead of the apps in `vps-noswap.slice` (100) |
| `vps-batch.slice` | 50 | `docker_batch_cpu_weight` | site builds and allocation runs, behind the other tiers (100) |
| `background.slice` | 20 | `common_background_cpu_weight` | backups, AIDE, unattended upgrades, log export and the other timers, behind the containers in `vps.slice` (100) |

Weights compare siblings only, so Caddy and the gateway rank ahead of the
apps in the no-swap tier but compete with the data tier as a whole, at 100
each; the databases there answer the apps' own queries, so they are not
ranked lower. A unit's own `CPUWeight` ranks it against the
other units in its slice, so a host job ranks below the apps only by sitting
in `background.slice`, which is at the top level beside `vps.slice`. Put a new
scheduled host job there with `Slice=background.slice`. Put nothing but Caddy
and the gateway in `vps-noswap-front.slice`: an app placed there would jump
the queue ahead of every other app.

**Anything Caddy can reach belongs in the no-swap slice.** By definition it is
something a person waits on, and the compose audit asserts it — a
Caddy-reachable app container outside that slice is a WARN (`web_no_swap`):

    cgroup_parent: vps-noswap.slice
    mem_limit: 256m

Caddy itself is already in it (`docker/caddy.base.yml`), since every request
including the `forward_auth` subrequest passes through it. A database or
cache belongs in `vps-data.slice`, and an app excepted from `web_no_swap`
belongs there too rather than nowhere.

These hosts are 1–2 GB, so pinning *everything* is not always affordable: a
container that cannot swap is OOM-killed rather than borrowing, and the pinned
set has to fit in RAM alongside the hourly backup and any build. Where a host
cannot afford it — or where nobody would notice the delay — record the
exception with its reason instead of leaving the omission silent:

    # ansible/audit-exceptions.yml
    audit_compose_exceptions:
      deploy-narrator-1: [web_no_swap]   # no real traffic yet; absorbs pressure

Check the enforcement, never the intent (see below), and check *every host
running the app*: the compose files are per-repo, so fixing one sibling leaves
the other slow. That is exactly how caffeine stayed slow on one host for a
fortnight after being fixed on the other.

Not `memswap_limit`. Docker records that field and the systemd cgroup driver
does not apply it (seen on 29.8.1): the scope ends up `MemorySwapMax=infinity`
and the container swaps anyway, while `docker inspect` reports `MemorySwap ==
Memory` and looks correct. The slice works because cgroup v2 enforces the
smallest limit along the path, so `memory.swap.max=0` on the parent governs
everything beneath it.

Check the enforcement, never the intent:

    systemctl show docker-<full-id>.scope -p MemorySwapMax   # not docker inspect
    cat /sys/fs/cgroup/vps.slice/vps-noswap.slice/<scope>/memory.swap.current
    systemctl show vps.slice -p MemoryMax -p MemorySwapMax -p MemoryCurrent -p MemorySwapCurrent
    systemd-cgls --no-pager -u vps.slice     # which container sits in which tier

Do that only where measured usage sits well under the limit, because the
container can no longer borrow swap under pressure: it gets OOM-killed
instead. Check with `docker stats` or the cgroup's `memory.current` before
committing to it — and note that `mem_limit` is a ceiling, not a reservation,
so the limits across a stack routinely total more than the host has.

Worth knowing when reading those numbers: a Python worker using a forked pool
costs a full interpreter per process. `celery worker -B --concurrency=1` is
three processes (main, forked child, beat), not one; `--pool=solo` makes it
two, which on a 2 GB host is worth roughly 90 MB.

## Gitignore conventions

```gitignore
.env              # server secrets
apps/**/.env      # app secrets — .env.example IS committed
ansible/hosts     # contains server IP
docker-compose.override.yml
```

## Where Secrets Live

Where secrets live depends on whether the server has adopted SOPS
([13-secrets.md](13-secrets.md)).

- On a SOPS server, every secret is an age-encrypted file in the repo:
  `secrets/.env.sops` becomes `.env`, `secrets/apps/<app>/.env.sops` becomes
  `apps/<app>/.env`, and `secrets/backup/` holds the restic configuration.
  Change a secret with `bash scripts/set-app-secret.sh <app> <KEY>` on your
  laptop (`--root <KEY>` for the root `.env`, `--backup-config <KEY>` for the
  shared restic settings) ([16-working-on-a-server.md](16-working-on-a-server.md)), commit it
  signed and push; the next deploy, including the automatic one,
  renders the `.env` files on the box, and any edit made on the box is
  overwritten. Under the release tree there is no writable checkout at all.
  The renderer also installs `secrets/backup/` into `/etc/restic/`, so the
  backup playbook is not needed for a change to the restic configuration.

- On a server that has not adopted SOPS, the runtime secrets (`.env` and
  `apps/*/.env`) are edited in `/opt/deploy` on the box, because Compose
  reads them from the deployed checkout, and the backup secrets
  (`backup/config.env`, `backup/services/*.env`) are edited in the server
  repo on your laptop and reach `/etc/restic/` through the backup playbook.

The deploy helper enforces the same split on every run: the `.env` set above
is locked to mode 600, and everything else containers consume from the
checkout (`apps/`, `scaffold/`, `.generated/`, `Caddyfile`) is normalised to
world-readable. The second half matters because containers run as dedicated
non-root uids: a file created under the host's hardened umask is otherwise
unreadable inside any container whose uid differs from the deploy user's, and
which files those are depends on who created them, not on what is in git. Put
secrets ONLY in the `.env` set — any other file in the checkout must be
assumed readable by every container that mounts it.

## Provisioning

See [03-provisioning-a-server.md](03-provisioning-a-server.md) for the full
walkthrough. The short version from the server repo root:

```bash
bash scripts/setup.sh                    # until every step is done
scripts/provision.sh --dry-run myserver  # every stage previewed, every failed gate listed
scripts/provision.sh myserver
```

## Local development

```bash
cp docker-compose.override.yml.example docker-compose.override.yml
docker compose up -d
docker compose exec caddy caddy trust   # once per machine
```

## Optional: in-browser editing of static sites

Servers that let editors change a Git-backed site in the browser run the Decap
commit broker from [uppertoe/cms-auth](https://github.com/uppertoe/cms-auth)
as `apps/cms-auth`, set up from that repository's instructions
(`server-instance-template` carries a ready copy).
