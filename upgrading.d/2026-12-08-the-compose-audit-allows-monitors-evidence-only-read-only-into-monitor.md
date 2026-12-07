## 2026-12-08 — The compose audit allows Monitor's evidence only read-only into Monitor

Auto-apply: yes

The compose audit (control 5.31, sensitive host mounts) now refuses any bind
of the monitor-collector role's folders (`/var/lib/backbar-monitor`,
`/etc/backbar-monitor`) except one: `/var/lib/backbar-monitor/public`,
read-only, into the service named `monitor`. A container that bound the
collector's state, its configuration, the whole folder, or the public folder
writable or into another service would fail the audit. This changes the
audit only; nothing on a server changes.

**Operator actions.** None for a server whose `apps/monitor` binds
`/var/lib/backbar-monitor/public:/evidence:ro`, as Monitor's bundle does.
