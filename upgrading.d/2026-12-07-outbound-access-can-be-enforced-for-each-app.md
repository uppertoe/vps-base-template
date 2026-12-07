## 2026-12-07 — Outbound access can be enforced for each app

Auto-apply: yes

An app can open connections to any host on ports 443 and 587, because the
host firewall allows outbound traffic by port (containment finding F1). The
renderer can now enforce outbound access for each app: an enforced app joins
only internal networks, and reaches only the hosts its
`# scaffold-egress: <hosts> -- <why>` marker grants, through a new egress
proxy (nginx's stream module, which routes HTTPS by the name the app asks for
and decrypts nothing). An app opts in with
`# scaffold-egress-enforce -- <why>`, and `egress_enforced: true` in
`.scaffold-server.yml` enforces every app that does not carry
`# scaffold-egress-open -- <why>` (docs/04, "Outbound access").

Nothing changes on a server until an app opts in. Each render lists the apps
that are not yet enforced. Each enforced app with grants gets an egress proxy
of its own (`egress-<app>`, about 2.5 MiB). vps-deploy now checks the stack as
compose resolves it before the switch, and refuses a deploy, with one alert,
when a service of an enforced app could still reach the internet; the
server's CI makes the same check. The compose audit gains a control that an
enforced app's containers join internal networks alone. Caddy now runs with
`net.ipv4.ip_forward=0`, so the first deploy after the bump recreates it,
which drops its connections for a second or two. The host firewall and the
Docker daemon are not changed.

**Operator actions.** None for the bump: re-render and commit `.generated`
as usual. To move an app, follow "Moving an existing app" in docs/04. Leave
kit apps that call outside hosts open until the kit accepts the proxy's
address, and mark ntfy `scaffold-egress-open` before setting
`egress_enforced: true`.

