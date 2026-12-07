## 2026-12-06 — UFW no longer accepts multicast discovery or surplus ICMPv6

Auto-apply: verified — live-state firewall

Reclassified on 2026-12-07; it said "no — run the site play with a second SSH
session open, then check that both sessions still work and that `sudo ufw
status verbose` shows the firewall active". The host transaction now makes the
new-login and UFW checks, and live-state's firewall check confirms the loaded
rules.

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
