## 2026-12-06 — Containers can no longer reach the host's SSH

Auto-apply: yes

Any container could open the host's sshd through its bridge gateway address,
because UFW's rule for port 22 accepts every source, the Docker bridges
included. The firewall role now refuses connections from `docker0` and the
compose networks (`br+`) to the host itself, except on the ports the host
publishes to the internet, less SSH (80 and 443 over TCP, 443 over UDP by
default). SSH from the internet, published ports, DNS inside containers and
container egress are unchanged. The live-state checks report a server
without the rule, and `make cis-scan` tests it from two containers.

**Operator actions.** Run the site play with a second SSH session open. Then
open a new SSH session and check that each site still answers. If an app
reaches a service on the host other than through Caddy's published ports,
tell the owner before applying: that connection will now be refused.

**Update, 2026-12-08.** The server now applies this itself, in the nightly window, under the access guard (docs/12, "The access guard"), which restores the old settings if SSH, sudo or the firewall stop working. The operator action above is no longer needed.
