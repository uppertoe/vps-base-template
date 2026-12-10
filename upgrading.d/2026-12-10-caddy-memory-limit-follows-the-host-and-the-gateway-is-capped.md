## 2026-12-10 — On hosts under 1800 MiB, Caddy's memory limit follows the host's memory and Caddy refuses excess gateway requests with a 503

Auto-apply: no — this change touches `vps-deploy.j2`, one of the files that enforce the deploy boundary, so the server asks a person before it applies it; run `sudo vps-host-apply --notes-done` once the scaffold bump has deployed

`vps-deploy` now works out Caddy's memory limit from the host's memory at each
deploy, and `docker/caddy.base.yml` uses it as `mem_limit`. A host with 1800 MiB
of memory or more keeps `256m` exactly, so a 2 GB server is unchanged. Below
that the limit is 40% of the host's memory, at least 256 MiB and at most 384
MiB (382 MiB on a 1 GB host). A compose file read without `vps-deploy`, as on a
laptop or in CI, keeps `256m`. On a smaller host the first deploy after the bump
therefore recreates Caddy once, with a few seconds of refused connections.

On those hosts `run-caddy.sh` also changes two things. Caddy's Go memory limit
(`GOMEMLIMIT`) is now 75% of `mem_limit` where it was 40%, and it applies below
1800 MiB where it applied below 1024 MiB. And Caddy caps the requests in flight
to the gateway (the guard's `/verify` call) at 48 for each CPU, and at most a
quarter of `mem_limit` in MiB: a request past the cap is refused at once with a
503, where before it queued until the browser gave up. Apps' own upstreams are
not capped, so a stream an app holds open is never counted. A host with 1800 MiB
or more has neither the Go limit nor the cap, and its generated Caddy
configuration is byte for byte what it was.

**Operator actions.**

1. Once the scaffold bump has deployed, sign in as the administrator (on a
   restricted-mode server, the `-admin` SSH alias) and run
   `sudo vps-host-apply --notes-done`, or leave the server waiting for a
   person. `--notes-done` stands for every note in the range, so first deal
   with any other note that says `Auto-apply: no`; `sudo vps-host-apply
   --status` names what the server is waiting for.
2. On a server with 1800 MiB or more, nothing else changes. On a smaller one,
   after the next deploy check that `sudo docker inspect -f '{{.HostConfig.Memory}}' deploy-caddy-1`
   shows 400556032 on a 1 GB host, and that `sudo docker ps` shows every container up.
