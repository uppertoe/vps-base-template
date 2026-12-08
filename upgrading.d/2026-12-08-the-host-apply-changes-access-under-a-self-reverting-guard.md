## 2026-12-08 — The host apply changes access under a self-reverting guard

Auto-apply: yes

A server no longer waits for a person to apply a change to SSH, sudo, PAM,
the deploy and admin accounts, the firewall or Docker, or to its inventory.
The real run of `vps-host-apply` is now made under `vps-access-guard` (docs/12,
"The access guard"). Before the run, the guard snapshots those settings and
the `authorized_keys` of both accounts, and arms a transient revert timer that
survives the apply, its play and a reboot. After the run it proves access from
the box itself: fresh SSH logins as admin and deploy with a root-only probe
key that can run only `id -un`, `sudo -n true` for admin, the deploy wrapper's
restricted sudo, the firewall's rules for the SSH port, 80 and 443, and Caddy.
It disarms only when nothing that worked before has stopped working.
Otherwise it restores the snapshot, restarts what changed, sends an urgent
"Host apply reverted to protect access" alert, and records the failure where
`vps-conformance` (an "access guard" row) and the version manifest
(`machine.access_guard`) report it. A reboot while armed restores the snapshot
before SSH, the firewall and Docker start.

`ansible/host-apply-needs-person.tsv` is now empty, and a changed inventory or
host secrets no longer asks for a person. The notes of 2026-12-06 and
2026-12-07 whose only operator action was "run the site play with a second
session open" or "by hand" are reclassified `Auto-apply: yes`. A note still
says `no` for a decision or a prerequisite only a person can supply (the Docker
network note keeps one, for the address-range check). `--notes-done` remains
as the break-glass override and runs under the guard too.

A change to `ansible/inventory.yml` or `secrets/host/` alone, with the scaffold
unchanged, used to be ignored: the apply exited quietly because the scaffold
was already applied, so a new admin key never reached the host. It now plans a
play (it compares the server repo commit the last play recorded with the
deployed one) and applies it under the guard.

**Operator actions.** None. The host-apply role installs the guard, its
boot unit and the new settings (`host_apply_guard_minutes`, 15 by default).
A server that is waiting for a person only because of the retired gates
applies the pending scaffold in its next window. A site play run from a
laptop is not under the guard; keep a second session open for it.
