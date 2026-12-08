## 2026-12-06 — UFW no longer accepts multicast discovery or surplus ICMPv6

Auto-apply: yes

UFW's shipped `before.rules` and `before6.rules` accept mDNS (5353) and
UPnP/SSDP (1900) multicast inbound, and ICMPv6 types that only a router, a
multicast router, a mobile-IPv6 node or SEND needs. The firewall role now
comments those lines out, each under a note giving the reason
(`firewall_ufw_drop_default_lines`), and reloads ufw. ICMP errors, echo, DHCP
replies, neighbour discovery, router advertisements and multicast listener
queries stay. The SSH, HTTP and HTTPS rules are not touched, and a reload
keeps established connections. The live-state checks gain a firewall check.

**Operator actions.** Run the site play with a second SSH session open. When
it finishes, check that both sessions still respond, that a new SSH session
opens, and that `sudo ufw status verbose` shows the firewall active with deny
in, out and routed. If the server uses IPv6, check that it still answers on
its IPv6 address.

**Update, 2026-12-08.** The server now applies this itself, in the nightly window, under the access guard (docs/12, "The access guard"), which restores the old settings if SSH, sudo or the firewall stop working. The operator action above is no longer needed.
