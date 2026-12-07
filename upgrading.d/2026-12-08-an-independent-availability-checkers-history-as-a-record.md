## 2026-12-08: An independent availability checker's history becomes an evidence record

Auto-apply: yes

The new `availability-fetch` role is off unless the inventory sets
`availability_fetch_enabled: true`. When it is on, a timer reads an
independent Gatus checker's results for the public pages every five
minutes, keeps a 30-day copy in `/var/lib/availability-fetch` (excluded
from AIDE), and writes
one evidence record to `/var/lib/backbar-monitor/external-records/`, which
Monitor's collector publishes. The fetch runs as its own unprivileged user
and cannot reach the server's own or private addresses. The checker is never
named, and its URL and token stay in `secrets/host/vars.env.sops`. Monitor's
collector role adds that folder to the collector's configuration
only when the fetcher is on.

**Operator actions.** A server that does not use an availability checker
needs none. To turn it on, follow `ansible/roles/availability-fetch/README.md`.

Monitor's collector moves to v0.4.1, which also accepts the cost bases
`billing` and `list-price`, an amortised line from a billing page, and a monitoring line run on hardware already owned.
