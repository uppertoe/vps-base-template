# availability-fetch

This role brings an independent availability checker's history onto the
server as one evidence record, so Monitor's "Checked from outside the
server" page can show it. The Monitor collector never reaches the network:
this role's own small job does the fetching, and the collector reads the
record it leaves. The checker is a [Gatus](https://github.com/TwiN/gatus)
instance run away from the server; the job reads Gatus's own status API.

The role is off by default. When it is on, `availability-fetch.timer` runs
`/usr/local/lib/availability-fetch/availability_fetch.py` every five
minutes. The job runs as the unprivileged system user `availability-fetch`,
in a sandbox that cannot reach the server itself, its containers or any
private address. It fetches each public page's results from Gatus over HTTPS, keeps its own
30-day copy of them in `/var/lib/availability-fetch` (so a failure that
Gatus later drops from its storage is still counted), builds one
`backbar.evidence/1` record with the topic `availability`, checks it with a
pinned copy of the examples repository's `validate.py`, and writes
`/var/lib/backbar-monitor/external-records/availability.json`.

The checker is never named. Its URL, token and endpoint keys are kept in
`secrets/host/vars.env.sops` and reach the job only as a systemd credential,
so they never appear in the inventory, a command line, the environment, a
log line or the record. When a fetch fails, the previous record stays as it
was, the job prints one fixed sentence, and the record goes out of date on
Monitor once its freshness limit passes.

## Turning it on

1. Set the checker's base URL (everything before `/api/v1`) and its token
   in `secrets/host/vars.env.sops`:

       availability_fetch_endpoint_secret=https://status.example.org
       availability_fetch_bearer_token=<a read-only token of at least 16 characters, or leave it unset>

2. In the inventory, set `availability_fetch_enabled: true`, list the Gatus
   endpoint keys in `availability_fetch_gatus_keys`, set
   `availability_fetch_interval_seconds` to the endpoints' interval, and
   give `availability_fetch_scope_name` the name the record should use for
   what was checked, such as `the club's server`.
3. Run the site play. The monitor-collector role then adds the folder to the
   collector's configuration, which needs monitor-collector v0.4.0 or later.

## What the Gatus instance must provide

The Gatus configuration belongs to its owner. For this role it needs three
things.

**Endpoints for the public pages.** One endpoint for each public page, one
to five of them, all in one group and at one interval of between 5 and 15
minutes. A check passes only when the page answers 200:

```yaml
endpoints:
  - name: club-site
    group: backbar
    url: "https://southbay.backbar.run/"
    interval: 5m
    conditions:
      - "[STATUS] == 200"
  - name: observatory
    group: backbar
    url: "https://monitor.backbar.run/monitor/"
    interval: 5m
    conditions:
      - "[STATUS] == 200"
  - name: backbar
    group: backbar
    url: "https://backbar.run/"
    interval: 5m
    conditions:
      - "[STATUS] == 200"
```

Gatus forms each key as `<group>_<name>`, so these are `backbar_club-site`,
`backbar_observatory` and `backbar_backbar`, and
`availability_fetch_interval_seconds` is `300`.

**Enough stored results.** Gatus keeps only the newest
`storage.maximum-number-of-results` results for each endpoint (100 by
default, which is about eight hours at five minutes). A pass needs at least
seven days of results, and the record covers up to 30, so keep at least
8,640 at five minutes, in storage that survives a restart:

```yaml
storage:
  type: sqlite
  path: /data/data.db
  maximum-number-of-results: 10000
```

**One read path, reachable over HTTPS.** The job calls only

    GET <base>/api/v1/endpoints/<key>/statuses?page=<n>&pageSize=500

for the listed keys, with `Authorization: Bearer <token>` when a token is
set. That path must answer at a public `https://` address on port 443 with
a certificate for its name, uncompressed, `application/json`, each answer
at most 1 MiB, and no redirect. The job will not connect to a private address, so the
URL must resolve to a public one: a Tailscale or carrier-grade NAT address
(100.64.0.0/10), a home network address or the Pi's local name is refused. The simplest arrangement is a reverse proxy
or tunnel in front of Gatus that:

- forwards only `GET /api/v1/endpoints/<key>/statuses` for the listed keys
  (here `backbar_club-site`, `backbar_observatory` and `backbar_backbar`),
  and refuses every other path;
- requires the bearer token and removes it before forwarding; and
- leaves Gatus's dashboard, `/api/v1/endpoints/statuses` (every endpoint),
  `/api/v1/config`, `/metrics`, the badge paths and the external-endpoint
  push path private.

Gatus's answer for a key carries each result's status, hostname, duration,
condition results, errors, success and timestamp. The job reads only
`timestamp` and `success`; nothing else is kept, copied or printed, and the
hostname and errors never leave the job.

## How the record is judged

The figures cover the checks in the last 30 days, or the shorter period the
history covers, which the record states. Each page is judged on its own and
the record takes the worst.

- **Missing checks.** A check missing from the history counts as not
  checked, never as answered.
- **Duplicates.** Checks closer together than half the interval count as
  one, which fails if any of them failed.
- **Interval.** If the spacing between checks does not match the configured
  interval, the history is refused.
- **Outcome.** The record is a pass only when no check failed and, for every
  page, at least seven days of history hold at least 95 per cent of the
  expected checks, so a truncated history is never a pass. It is a fail
  when any check failed. Otherwise the result is unknown, with a reason.
- **Copied fields.** Only each result's time and success are kept. Latency,
  hostnames, errors and condition text are never copied, because they could
  identify the checker.

The record's subject, method and measure labels were approved by the owner
on 2026-12-08; the reasons given for an unknown result are placeholders
awaiting approval.
