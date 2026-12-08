## 2026-12-07 — No container reaches the cloud metadata address

Auto-apply: yes

The Docker-aware firewall chain (`VPS-SCAFFOLD-DOCKER-USER`) now drops
traffic from every container bridge to `169.254.0.0/16`, and over IPv6 to
`fe80::/10` and `fd00:ec2::254`, ahead of the outbound port allowlist. Before
this, any container could reach a cloud metadata service on port 80. RackNerd
serves none, so nothing changes for a running app there; on a cloud host, an
app that read the metadata service would stop working, and none of the
scaffold's apps does. The firewall role is on the list that always waits for a
person (`ansible/host-apply-needs-person.tsv`), so run the site play by hand.
Afterwards, `sudo iptables -S VPS-SCAFFOLD-DOCKER-USER` lists the new DROP
lines before the port rules, and the live-state checks pass (docs/08, "Host
firewall").

**Update, 2026-12-08.** The server now applies this itself, in the nightly window, under the access guard (docs/12, "The access guard"), which restores the old settings if SSH, sudo or the firewall stop working. The operator action above is no longer needed.
