# availability-fetch

This role brings an independent availability checker's history onto the
server as one evidence record, so Monitor's "Checked from outside the
server" page can show it. The Monitor collector never reaches the network:
this role's own small job does the fetching, and the collector reads the
record it leaves.

The role is off by default. When it is on, `availability-fetch.timer` runs
`/usr/local/lib/availability-fetch/availability_fetch.py` every five
minutes. The job runs as the unprivileged system user `availability-fetch`,
in a sandbox that cannot reach the server itself, its containers or any
private address. It fetches the checker's history over HTTPS, builds one
`backbar.evidence/1` record with the topic `availability`, checks it with a
pinned copy of the examples repository's `validate.py`, and writes
`/var/lib/backbar-monitor/external-records/availability.json`.

The checker is never named. Its URL and token are kept in
`secrets/host/vars.env.sops` and reach the job only as a systemd credential,
so they never appear in the inventory, a command line, the environment, a
log line or the record. When a fetch fails, the previous record stays as it
was, the job prints one fixed sentence, and the record goes out of date on
Monitor once its freshness limit passes.

## Turning it on

1. Set the checker's URL, and its token if it needs one, in
   `secrets/host/vars.env.sops`:

       availability_fetch_endpoint_secret=https://checker.example/history.json
       availability_fetch_bearer_token=<a read-only token, or leave it unset>

2. Set `availability_fetch_enabled: true` in the inventory, and give
   `availability_fetch_scope_name` the name the record should use for what
   was checked, such as `the club's server`.
3. Run the site play. The monitor-collector role then adds the folder to the
   collector's configuration, which needs monitor-collector v0.4.0 or later.

## What the checker must provide

The checker's configuration belongs to its owner. For this role it must do
the following.

- Probe the server's public pages from outside the server, at a fixed
  interval of between 300 and 900 seconds. A check passes only when every
  probed page answered.
- Publish its history at one stable `https://` URL on port 443, with no
  query string, answering `200` with `Content-Type: application/json`,
  uncompressed, in at most 1 MiB. Redirects are refused. A read-only bearer
  token of at least 16 characters is optional.
- Answer in this format, `backbar.availability-history/1`:

      {"schema": "backbar.availability-history/1",
       "interval_seconds": 300,
       "checks": [{"at": "2026-12-08T10:00:00Z", "ok": true},
                  {"at": "2026-12-08T10:05:00Z", "ok": false}]}

  `at` is UTC to the second, ending in `Z`. `ok` is `true` or `false`, never
  a string or a number. The history should cover the last 30 days, with at
  most 20,000 checks. Other fields are ignored; leaving them out keeps the
  answer small.
- Hold nothing about visitors and no internal addresses.

## How the record is judged

The figures cover the checks in the last 30 days, or the shorter period the
history covers, which the record states.

- **Missing checks.** A check missing from the history counts as not
  checked, never as answered.
- **Duplicates.** Checks closer together than half the interval count as
  one, which fails if any of them failed.
- **Interval.** If the spacing between checks does not match the stated
  interval, the history is refused.
- **Outcome.** The record is a pass only when no check failed and at least
  95 per cent of the expected checks were made over at least seven days, so
  a truncated history is never a pass. It is a fail when any check
  failed. Otherwise the result is unknown, with a reason.
- **Copied fields.** Only `at`, `ok` and `interval_seconds` are copied into
  the figures. Latency and any other field are never copied, because they
  could identify the checker.

The measure labels in the record are placeholders until the owner approves
the wording.
