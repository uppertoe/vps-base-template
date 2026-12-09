## 2026-12-07 — A failed site play gives its lock back; new pin sets keep their collections

Auto-apply: no — this change touches vps-secrets-render, one of the files that always ask a person before a server applies a change; run `sudo vps-host-apply --notes-done` once the scaffold bump has deployed

A site play whose role fails now runs the handlers already notified, gives
back the site-play lock it took and then fails with the original error, so
nobody needs `sudo vps-site-lock release --force` afterwards. The shared site play (`site-common.yml`)
runs its roles inside one block for this (`import_role` in place of
`roles:`); tags and the order of the roles are unchanged. Only a play that is
killed or loses its connection still leaves the lock until it times out.

When the host-apply role installs a new pinned Ansible, `ansible-galaxy` now
runs with a clean environment and the new set's own collection path. Before,
it found the same versions on the running play's collection path, or in a
system Ansible's site-packages that the venv sees, and installed nothing, so
the next on-box apply could not resolve `community.general.timezone`. It now
also passes `--force`. The set is checked (every pinned version listed,
the site play's modules resolved) before `current` points at it, and a set
marked complete without its collections is installed again.

`vps-secrets-render --host-vars` writes `{}` when a server repo has no
`secrets/host/vars.env.sops`, instead of a file of comments that
`ansible-playbook -e @` refused. A server whose repo has no
`secrets/host/vars.env.sops` cannot apply this entry by itself, because its
installed render still writes the old file and the check pass fails there;
on such a server a person runs the site play once.

**Operator actions.** Once the scaffold bump has deployed, sign in as the administrator (on a restricted-mode server, the `-admin` SSH alias) and run `sudo vps-host-apply --notes-done`.
