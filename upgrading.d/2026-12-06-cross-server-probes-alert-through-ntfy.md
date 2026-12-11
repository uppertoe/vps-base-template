## 2026-12-06 — Cross-server probes alert through ntfy

Auto-apply: yes

The notify role adds `vps-peer-probe`, which lets each server watch the
others. List the other servers in the inventory as `notify_peers` (docs/03,
Step 10). Every five minutes the probe checks that each one answers over
HTTPS, that each certificate it meets has at least 14 days left
(`notify_peer_cert_days`), that the sign-in page answers 200, and that a
protected route redirects to the sign-in host, or refuses with 401 or 403,
rather than serving content. A failing check alerts through this server's
ntfy after two failed runs in a row, once, and again when it passes. Before
counting anything, the probe fetches `notify_peer_control_url`; if that fails
as well, the run counts nothing, because this server's own connection is the
likely fault. One run takes about a second and 25 MB.

Nothing runs until `notify_peers` is set. To start, give each of two servers the
other's entry in its inventory; the next site play installs the timer.
The dead-man's switch is unchanged.
