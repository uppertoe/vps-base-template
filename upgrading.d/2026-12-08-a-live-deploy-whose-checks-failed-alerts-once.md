## 2026-12-08 — A live deploy whose checks failed alerts once

Auto-apply: yes

When a check after a deploy fails and the engine leaves the deploy live
rather than roll it back, `vps-deployd` now exits 6 instead of 1, after
sending its "Deploy checks failed" alert as before. `auto-deploy` reads 6 as
it reads 4: the deploy is live and has been alerted, so the unit does not
fail and send a second alert, and the commits applied are announced with a
line that points to that alert. `vps-deploy-resume.service` counts 6 as
success. The engine's version moves to 0.1.1.

A server on the shell path is not affected; only the engine exits 6.

**Operator actions.** None. The change touches `deploy-user/tasks`, which
`host-apply-needs-person.tsv` lists, so `vps-host-apply` may ask a person to
run the play.
