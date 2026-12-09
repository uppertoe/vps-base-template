## 2026-12-07 — An app's deploy hook runs only while the stack includes the app

Auto-apply: no — this change touches vps-deploy, one of the files that always ask a person before a server applies a change; run `sudo vps-host-apply --notes-done` once the scaffold bump has deployed

`vps-deploy` ran every executable `apps/*/deploy.sh`, including the hook of
an app whose line in the root `docker-compose.yml` include list had been
removed or commented out. Such a hook could recreate the container of an
app that had been taken out of service on purpose. A hook now runs only for
an app the include list names, by the rule the route renderer uses, and the
deploy log names each hook it did not run.

**Operator actions.** Once the scaffold bump has deployed, sign in as the administrator (on a restricted-mode server, the `-admin` SSH alias) and run `sudo vps-host-apply --notes-done`. A server repo that relied on the hook of an app
it does not include, which should not happen, would see that hook stop.
