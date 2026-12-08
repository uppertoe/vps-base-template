## 2026-12-08 — The deploy boundary checks every commit, the scaffold's source and each service's privilege

Auto-apply: no — this changes the files that enforce the deploy boundary
(`vps-release`, the stack gate, `vps-host-apply`), which a server never
applies by itself. Before the play, add `deploy_stack_exceptions` to the
inventory for any service the new stack gate would refuse (see below), then
run `sudo vps-host-apply --notes-done`, or the site play from a laptop.

The release tree and the host apply close five places where the deploy
engine's authority was wider than intended:

- `vps-release` verifies the signature of every commit from the last
  verified commit to the new tip, not only the tip. A server's first deploy
  trusts its tip and records it; a baseline the mirror cannot place stops the
  run until `sudo vps-release trust <commit>` names one.
- `vps-release` takes the scaffold only from Machine's canonical URL, and only
  at a commit that is an ancestor of Machine's `main`. A drill box may use
  any branch of that repository.
- The stack gate refuses `privileged: true`, capabilities outside a short
  allow-list, `devices`, a root `user`, an unconfined seccomp or AppArmor
  profile, and a missing `cap_drop: [ALL]`, from root-owned files. A service
  that must do one of these is named in the inventory's
  `deploy_stack_exceptions`, with its reason. Servers with services that lack
  a `user:` and whose image runs as root (the official Postgres and Redis
  images, for example) need `non_root` excepted for them.
- Root's Python no longer writes `__pycache__` into releases, so
  `vps-release verify` passes after a deploy.
- `vps-host-apply` decides whether a person is needed with the rules of the
  scaffold last applied, and always asks a person when a trust-enforcing file
  (`vps-release`, the stack gate, `vps-deploy.j2`, the signature and sudoers
  templates, `vps-host-apply` itself) changes.
