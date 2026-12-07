## 2026-12-08 — Docker numbers new networks from 10.200.0.0/16

Auto-apply: no — run the site play at a quiet time, because writing the new daemon.json restarts Docker and published ports can drop requests for a second or two

The Docker role now sets `default-address-pools` in `/etc/docker/daemon.json`
to `10.200.0.0/16`, split into /24s, which holds 256 networks where Docker's
built-in pools held about 31 (`docker_default_address_pools`, docs/08
"Docker networks"). Existing networks keep their `172.x` and `192.168.x`
subnets, and only networks created afterwards come from the new pool. The
route renderer now refuses an `egress_subnet_pool` that overlaps
`10.200.0.0/16`.

The new setting takes effect only when Docker restarts. With `live-restore`,
no container stops, but a drill on a Hetzner server measured two failed
requests out of 113 sent to a published port during the restart.

**Operator actions.**

1. Check that nothing on the server or its networks already uses
   `10.200.0.0/16`: `ip -4 route` and `ip -4 addr` on the server should name
   no `10.200.` address. Then check the ranges the server may need to reach
   but does not yet route: the provider's private network (in the
   provider's console), and any VPN or site-to-site link. If any of them
   overlaps, set `docker_default_address_pools` in the inventory to a free
   range before the play.
2. At a quiet time, once the scaffold bump has deployed, sign in as the
   administrator (on a restricted-mode server, the `-admin` SSH alias) and
   run `sudo vps-host-apply --notes-done`. The server then applies the host
   layer itself: it checks SSH, Docker, sudo and Caddy, runs the site play
   in check mode and then for real, which writes `daemon.json`, restarts
   Docker and reapplies the Docker firewall, and checks the four again.
   Running `site-quick.yml` from the server repository does the same.
   `--notes-done` stands for every note in the range, so first deal with
   any other note that says `Auto-apply: no`; `sudo vps-host-apply --status`
   names what the server is waiting for.
3. Confirm the pool and the stack:
   `sudo docker info | grep -A2 'Default Address Pools'` should show
   `Base: 10.200.0.0/16, Size: 24`, `sudo docker ps` should show every
   container still up, and `sudo vps-conformance` should pass.
