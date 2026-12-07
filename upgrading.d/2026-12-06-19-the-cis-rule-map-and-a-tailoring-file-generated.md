## 2026-12-06 — The CIS rule map, and a tailoring file generated from it

Auto-apply: yes

Reclassified on 2026-12-07; it said "no — run the site play; it changes
nothing on the server, but the hardening roles' task files are on the
needs-person list". The play changes nothing on a server, and the hardening
roles are now on the transaction's list.

`ansible/cis/rule-map.tsv` now records how the scaffold answers each of the
510 rules in the CIS Level 2 Server profile: implemented by a role, met by
Ubuntu's defaults, excepted, not applicable, or open. Every hardening task
that implements a rule carries the tag `cis:<rule>`. CI fails when a selected
rule is missing from the map, when a tag names a rule the map does not list,
or when an implemented rule has no tagged task. The OpenSCAP tailoring file
and the exceptions in docs/08 are now generated from the map
(`python3 scripts/cis/rule-map.py write`) and must not be edited by hand.

The Level 2 tailoring deselects the same 17 rules as before. The Level 1
profile no longer deselects ten mount-option rules for partitions the servers
do not have, nor three stand-alone nftables rules; a Level 1 scan now reports
them as not applicable (or, for `set_nftables_base_chain`, as a scanner
error) rather than as deselected. No rule changes from pass to fail.

**Operator actions.** Run the site play when convenient. The tags change
nothing that a play does, so it should report the same changes as any routine
run.
