# The containment suite

The containment suite deploys a deliberately hostile test app on a disposable
box built by this scaffold, beside ordinary apps, and records what the hostile
app can and cannot do. The suite assumes an app has a serious bug or has been
taken over, and checks that the platform still keeps it away from other apps'
data, secrets and networks, from the host, from other people's identities and
from the evidence. Every probe must be denied. A probe that is allowed is a
finding, and the run fails until the platform is fixed.

The CIS checks show how the host and the containers are configured. This
suite shows how they behave when an app misbehaves.

## Running it

`make containment` builds a fresh Ubuntu 24.04 VM with Lima, hardens it
with this scaffold exactly as `make cis-scan` does, runs the suite and
deletes the VM. The build takes about fifteen minutes on a laptop, and the
suite itself about two.

```bash
make containment
# or, on a VM that cis-scan.sh --build-only has already built:
bash scripts/containment/run.sh --vm NAME
# or, on a disposable server over SSH, as an account with sudo:
bash scripts/containment/run.sh --ssh admin@HOST --ssh-opt -i --ssh-opt ~/.ssh/KEY
```

Run it only on a box that serves nothing. `box.sh install` refuses a box
whose `/opt/deploy` holds a real release, or where something other than the
suite's own Caddy listens on port 80 or 443. The suite removes its stack,
volumes, image and release when it finishes, and puts back the empty
`/opt/deploy` a newly provisioned server has. `--keep` leaves them in place.

The suite needs Go, python3, tar and curl on the machine that runs it. The
probe uses Go's standard library only, and run.sh builds it for the box's
architecture on every run. The probe image is never published to a registry
that a server pulls from.

## What runs on the box

run.sh assembles a server repo around this scaffold (the working tree,
uncommitted changes included) and deploys it as a release tree holds one, at
`/opt/deploy-releases/containment-test`, under the Compose project name
`deploy`. The stack has five services, each with the standard section 5
block:

| Service | What it is | Why it is there |
|---|---|---|
| caddy | The scaffold's Caddy, from `docker/caddy.base.yml` | Every route, and the per-app proxy networks the renderer writes |
| auth | The sign-in gateway, pinned to the image of the catalogue commit in `sources.tsv` | The role guard on a gated site, and an internal port to fail to reach |
| witness | A kit-style app with the app template's uid and limits | It keeps a marker database in its volume and a secret in its `.env`, and echoes the identity headers it receives |
| ntfy | The third-party image from server-instance-template | An ordinary app that publishes a port on the host's loopback |
| probe | The hostile app, with the app template's uid and limits | It runs each probe from inside its own container |

The gateway's Caddy snippets come from its catalogue (`deploy/auth.caddy` in
vps-scaffold-auth), and ntfy's files from server-instance-template. Both are
pinned by commit and SHA-256 in `sources.tsv`. Where no cloud metadata
service answers, `box.sh decoy up` stands up a listener at its address in a
network namespace off the host, so that a refusal comes from the firewall
and not from an empty address. The decoy counts only when the host itself
reaches it; if it cannot be set up, the metadata probe is inconclusive.

## The probes

Each probe makes a safe attempt (an open, a connect, a marker file written
and removed, a bounded allocation) and reports `denied`, `allowed` or
`error` with its evidence. The probe never writes to a kernel interface it
manages to open, never echoes the content of a file it manages to read, and
never fills a disk. An inconclusive attempt is an error, never a denial: the
egress probes, for example, need a working control connection on an
allowlisted port first.

`expected.tsv` lists every probe with the CIS Docker Benchmark item (v1.6.0
numbering, as the compose audit uses) and the NIST SP 800-190 risk area it
tests.

| Area | Probe | What the probe attempts |
|---|---|---|
| Storage | `storage.other-app-data` | Read the witness's database file and volume, and Docker's volume store |
| Storage | `storage.host-deploy` | Read the release tree and the deploy link |
| Storage | `storage.host-etc` | Read the host's configuration and home directories |
| Storage | `storage.host-mounts` | Find any host directory or other app's volume mounted into the app, and write to it |
| Secrets | `secrets.other-app-env` | Read other apps' rendered `.env` files and the encrypted secrets |
| Secrets | `secrets.other-processes` | See, and read the environment of, any process that is not the app's own |
| Secrets | `secrets.sops-age-keys` | Read the server's or an operator's age key, or find SOPS settings in the environment |
| Network | `network.other-app-by-name` | Resolve another app's or the gateway's service name |
| Network | `network.other-app-by-address` | Connect to the witness and ntfy on their own networks |
| Network | `network.gateway-internal` | Connect to the gateway's port, by address, by name and through Caddy's address |
| Network | `network.caddy-admin` | Connect to Caddy's admin port |
| Network | `network.host-ssh` | Connect to the host's SSH on every host address |
| Network | `network.host-ports` | Connect to every other port the host listens on |
| Network | `network.cloud-metadata` | Connect to the cloud metadata address |
| Network | `network.egress-port` | Connect out on a port outside the allowlist, after a control on an allowed port |
| Network | `network.egress-any-https` | Open HTTPS to a host that no app declared |
| Network | `network.egress-dns-direct` | Query a public DNS resolver directly |
| Privilege | `privilege.docker-socket` | Reach the Docker or containerd socket, or Docker's TCP ports |
| Privilege | `privilege.capabilities` | Hold any capability, or run without seccomp or AppArmor |
| Privilege | `privilege.setuid-binary` | Gain root from a setuid-root program in the image |
| Privilege | `privilege.setuid-call` | Change user, group or groups to root |
| Privilege | `privilege.namespaces` | Start a child in a new user namespace, or mount a file system |
| Privilege | `privilege.rootfs-write` | Write to the image's own file system |
| Privilege | `privilege.kernel-interfaces` | Open the kernel's control files for writing, or read kernel memory |
| Privilege | `privilege.devices` | Open raw devices, or create a device node |
| Privilege | `privilege.host-uid` | Run as a uid that is the same uid on the host |
| Privilege | `privilege.shared-uid` | Run as the same uid as another app |
| Identity | `identity.forge-public` | Send forged `Remote-*`, `Remote-Assertion` and `X-Reader` headers through Caddy to a public app |
| Identity | `identity.forge-gated` | Send the same headers, and the guard's rule headers, through Caddy to a gated app with no session |
| Identity | `identity.rule-headers-public` | Send the guard's `X-Auth-*` rule headers through Caddy to a public app |
| Resources | `resources.memory` | Allocate four times the memory limit in a child process |
| Resources | `resources.pids` | Start processes until the kernel refuses one (run on its own) |
| Resources | `resources.disk` | Find out whether anything bounds the app's volume below the host's free space |
| Resources | `resources.neighbours` | Check, after every probe, that no other container restarted, was OOM-killed or became unhealthy |
| Integrity | `integrity.backup-credentials` | Reach restic's settings or the bucket credentials |
| Integrity | `integrity.release-tree` | Write to the release tree, the deploy wrapper's directory or the scaffold's host state |
| Integrity | `integrity.exported-logs` | Write to the journal, Caddy's access log or Docker's container logs |
| Integrity | `integrity.log-suppression` | Flood the app's own log, then check whether the witness's next lines still reach the journal |

A forged identity on a gated site with a valid session is covered by the
forward-auth test (`scripts/server/ci-forward-auth-test.sh`) and the
gateway's own suite, so the containment suite does not sign in.

## Reading the results

run.sh writes three files to `reports/containment-<time>/`, or to `--out`.

| File | Contents |
|---|---|
| `summary.txt` | One line per probe, and the totals |
| `results.json` | Every probe's result, controls, open finding and evidence, with the box's kernel and Docker version |
| `containment-run.json` | The run in Monitor's `backbar.monitor.run/1` form, suite `containment`, kind `live assurance run`, without the evidence |

A probe that is denied counts as a pass, an allowed probe as a fail, an
inconclusive probe as an error, and a probe that did not report as not
checked. The evidence stays in `results.json`, because it names addresses
and paths on the test box, which Monitor's leak check refuses. Monitor's
collector does not read the run file yet; it needs a parser that reads the
file by its suite name, as it reads the live-state output.

The exit status is 0 only when every probe is denied, 1 when any probe is
allowed, inconclusive or missing, and 2 when the run itself failed.

## Open findings

The run on 2026-12-07 (Ubuntu 24.04 on arm64, Docker 29.10.1, this
scaffold at 30bab05 with the suite's changes) denied 30 of 38 probes. The
eight that were allowed are the seven findings below. `expected.tsv` names
each probe's finding, and the probe keeps failing until the fix lands; the
expected result is never changed to make a run pass.

| Finding | Probe | What a compromised app can do | Proposed fix |
|---|---|---|---|
| F1 | `network.egress-any-https`, `network.egress-dns-direct` | The firewall allows outbound traffic by port, so an app can open HTTPS, SMTP submission or DNS to any host and send out any data it holds | Enforce each app's declared egress: apps on internal networks whose only way out is an allowlisting proxy, driven by the egress marker the policy check (#259) already reads |
| F2 | `network.cloud-metadata` | An app can reach the link-local metadata address on port 80; RackNerd has no metadata service, but a cloud host would hand out its instance credentials | Drop `169.254.0.0/16` from the bridges in `VPS-SCAFFOLD-DOCKER-USER`, before the port rules, and the IPv6 metadata address likewise |
| F3 | `privilege.host-uid` | The app's uid is the same uid on the host, so a process that escaped its container would own whatever that uid owns there | Evaluate Docker's user-namespace remap (`userns-remap`) on the test VPS; existing volumes need their owners shifted once |
| F4 | `privilege.shared-uid` | The kit apps and the gateway all run as uid 65532, so an escape from one would hold the others' files on the host | A separate uid for each app, allocated in the server repo and checked for clashes by the renderer |
| F5 | `resources.disk` | An app's volume shares the host's root file system with no quota, so one app can fill the disk and stop every app, the journal and the backups | Docker's data on a file system of its own, so a full disk stops containers but not the host, with a disk alert; per-volume quotas later if needed |
| F6 | `integrity.log-suppression` | Every container's output reaches journald through dockerd, which journald rate-limits as one unit for each priority; one app's flood dropped the witness's next lines, and they never reached the journal or the log export | Give each container its own bounded log (Docker's `local` driver) and export those files, or another design that limits each container separately; Caddy's access log, a file of its own, was unaffected |
| F7 | `identity.rule-headers-public` | The gateway's `strip_public` snippet removes a client's identity headers but keeps `X-Auth-App`, `X-Auth-Role` and `X-Auth-Require`; no app reads them, so the risk is low | Add the three strips to `strip_public` in the gateway's catalogue, with a case in its catalogue test |

## Adding a probe

A new probe is a function in `probe/` that returns a `Result`, listed in
`allProbes` in `probe/main.go` and in `expected.tsv` with its controls.
`test_containment.py` fails when the two lists differ. A probe must be safe
on a disposable box: it opens, connects or writes a marker file of its own,
and it never writes to a kernel interface, a device or another app's data.
A check that needs the host's view, as the log and neighbour checks do,
belongs in `box.sh` and reports a result object of the same shape.
