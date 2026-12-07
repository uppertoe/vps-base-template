## 2026-12-06 — One CIS rule map for v1.0.0 and v2.0.0, and the new v2.0.0 exceptions

Auto-apply: yes

Reclassified on 2026-12-07; it said "no — run the site play when convenient;
it changes nothing on a server, but it touches the hardening roles' task files
(tags only), which are on the needs-person list". The change touches task tags
only, and the hardening roles are now on the transaction's list rather than
the needs-person list.

`ansible/cis/rule-map.tsv` gains a fifth column, the CIS v2.0.0 numbers each
ComplianceAsCode rule answers, and rows named `v2:<number>` for the 46 v2.0.0
recommendations that no ComplianceAsCode rule covers. The tasks that
implement them carry `cisv2:<number>` tags, and CI checks that every one of
the 333 v2.0.0 recommendations (`ansible/cis/v2-recommendations.tsv`, numbers
only) is answered. docs/08 lists each exception's v2.0.0 numbers, and records
three new ones: **Single-address server** (5.1.24), **Off-host logs go by log
export** (6.1.2.5, 6.1.2.9, 6.1.2.10) and, under **Docker host requirements**,
the IPv4 forwarding recommendations 3.3.1.1 to 3.3.1.3.

**Operator actions.** None beyond the site play, which changes nothing.

**Markbot.** The markbot server loads only 19 audit rules and does not lock
them, because its inventory does not set `baseline_cis_l2_audit_rules: true`.
It needs that line in its inventory, then a site play and a reboot, before it
meets the CIS Level 2 audit rules this stack assumes. That rollout belongs to
the owner.
