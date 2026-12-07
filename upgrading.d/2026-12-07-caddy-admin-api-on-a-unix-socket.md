## 2026-12-07 — Caddy's admin API listens only on a unix socket

Auto-apply: yes

Caddy's admin API listened on TCP `127.0.0.1:2019` inside its container.
It now listens only on a unix socket, `/run/caddy-admin/admin.sock`, mode
0600, on a tmpfs inside the Caddy container that only Caddy's uid can use.
No TCP listener remains. The healthcheck asks the socket with the image's
curl. The deploy engine (docs/19) uses the socket to move an app's traffic
between two containers through a validated graceful reload; nothing else
calls the API.

**Operator actions.** None. The change is in `caddy.base.yml` and
`run-caddy.sh`, so the deploy that brings the scaffold bump recreates Caddy
once, which interrupts every site for a few seconds, as any change to Caddy
does. A server repo whose own `Caddyfile` opens with a global block that
sets `admin` must remove that line, because Caddy accepts only one.

A `caddy` command that talks to the admin API now needs the socket's
address, because its default is `localhost:2019`. For local development
that means `docker compose exec caddy caddy trust --address
unix//run/caddy-admin/admin.sock`. The scaffold's docs and examples say so;
a server repo's own README, CLAUDE.md or `docker-compose.override.yml.example`
that gives the bare command should be updated the same way (RCH and Journal
Watch have one each).
