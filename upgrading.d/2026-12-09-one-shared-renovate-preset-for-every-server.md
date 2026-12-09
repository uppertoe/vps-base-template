## 2026-12-09 — One shared Renovate preset for every server

Auto-apply: yes

`renovate/server.json5` holds the Renovate settings that every server
repository had copied by hand: no Postgres major updates, grouped image
digests, the verified command after a scaffold bump, staged GitHub Actions
updates, the gateway held for a reviewed pin, and the `ignorePaths` for the
managed workflow copies. A server extends it with
`"github>uppertoe/vps-base-template//renovate/server.json5"` and keeps only its
first-party image rule. `check-renovate-config.py` now reads the scaffold's
presets and judges the config as Renovate assembles it. Nothing changes on a
server until its `renovate.json5` is edited; docs/12 ("The shared Renovate
preset") lists the steps, to be taken with the server's next scaffold bump.
Renovate reads the preset from this repository's `main` branch at each run,
so a later change to it reaches every server without a scaffold bump.
