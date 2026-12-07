## 2026-12-07 — The deploy engine (opt-in, off by default)

Auto-apply: no — choose deploy_engine: deployd per server in the inventory, after the staging server has run it, then run the site play and watch the first deploy

`vps-deployd` (docs/19) can now take over the deploy from the shell wrapper
on a release-tree server. It keeps a journal that it reconciles after a
crash, prints and stores a plan of each deploy and refuses one whose
inputs changed after planning, checks disk and inodes before the pull,
moves blue/green apps through a candidate container without dropping a
request, and verifies each deploy in five layers. `vps-deploy` stays the
entry point; on an opted-in server it takes the heavy-operation lock and
waits for apt as before, then hands the run to the engine.

Nothing changes until a server sets `deploy_engine: deployd`. Such a
server also gains `vps-deploy-resume.service`, which finishes an
interrupted deploy at boot; `auto-deploy` does the same at its next run.
An administrator can send every deploy back through the shell wrapper by
creating `/etc/vps-scaffold/deploy-engine-off`, and the engine a play
replaces is kept as `/usr/local/sbin/vps-deployd.prev`. The play then
downloads the engine and installs it only if it matches
`deployd/SHA256SUMS` in this scaffold commit. The release-tree settings
gain four `DEPLOY_*` lines in `/etc/vps-scaffold/release.env`, which the
shell wrapper ignores.

**Operator actions.** None for a server that stays on the shell. To switch
a server over: run the engine on the staging server first, then set
`deploy_engine: deployd` in that server's inventory, run the site play,
and watch the first deploy (`sudo journalctl -u auto-deploy.service`, then
`sudo vps-deployd status`). Caddy must already run with the admin socket
(the entry "Caddy's admin API listens only on a unix socket"). To opt an
app into blue/green, add `vps-scaffold.deploy.strategy: blue-green` to its
service's labels in the server repo; the app must be on vps-app-kit
v0.11.1 or later. To go back, set `deploy_engine: shell` and run the play.
