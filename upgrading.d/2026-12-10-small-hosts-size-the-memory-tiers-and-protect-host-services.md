## 2026-12-10 — Small hosts size the memory tiers from their memory, and host services are kept off the OOM killer's list

Auto-apply: yes

The docker role's five memory ceilings (`docker_slice_memory_max`,
`docker_slice_swap_max`, `docker_noswap_memory_max`, `docker_batch_memory_max`
and `docker_data_memory_max`) were fixed figures for a 2 GB host. Below 1800 MiB
of memory they are now scaled by the host's memory over 1967 MiB, with a floor
of 32 MiB. A host with 1800 MiB or more renders exactly the figures it had
before, so a 2 GB server is unchanged. A figure set explicitly in an inventory
still wins.

sshd, fail2ban, unattended-upgrades and the three deploy units now run with
`OOMScoreAdjust=-900`, below Caddy's -800, so that under memory pressure the
kernel chooses an app container before any of them. The setting reaches a
running service the next time it restarts or the host reboots. It changes
nothing while memory is free.

On a host with under 1024 MiB of memory, `run-caddy.sh` also sets a Go memory
limit for Caddy of 40% of its `mem_limit` (`CADDY_GOMEMLIMIT_PERCENT`, and
`CADDY_GOMEMLIMIT_BELOW_MB` for the line). It is not applied on a 2 GB host:
measured there at 400 requests a second it failed two runs in two, so the
default leaves such a host alone.

No operator action is needed.
