## 2026-12-08 — The version manifest drops credentials from an image's source address

Auto-apply: yes

`vps-version-manifest` now removes any user name or password from an
image's `org.opencontainers.image.source` address before it writes the
manifest, which anyone on the server can read. The next site play installs
the new script. No operator action is needed.
