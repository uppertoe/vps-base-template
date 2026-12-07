## 2026-12-07 — Host changes apply as a transaction that rolls itself back

Auto-apply: no — run the site play by hand once, with a second SSH session open, then run `sudo vps-host-txn verify` and check that the access checks it names in docs/12 say PASS

Changes to SSH, PAM, sysctl and Docker's daemon used to wait for a person,
because a mistake there can lock everyone out. The nightly host apply now
runs them as a transaction (docs/12, "The host transaction"). Before the
play, the server copies its transaction tool into the transaction, saves
the files a lockout can come from to a root-only snapshot with its
checksum, records what the server lets people do and the running sysctl
values, and arms a rollback timer. After the play it opens a new SSH
session from the box to its own address as admin, runs `sudo -n` as admin,
checks PAM through `login`, `sudo` and `cron`, checks that SSH, UFW and the
boot-time restore start at the next boot and that `fstab` parses, and
checks that UFW allows SSH and that Docker, its containers and Caddy still
answer. Every access check must print PASS, and output that stops early
counts as failed. The transaction is committed only when every check passes
and nothing widened access. Otherwise the server restores the snapshot,
reloads what it belongs to, checks again and sends an urgent alert. If the
restore cannot finish, the transaction stays open and is retried every five
minutes and at boot. If the server restarts before the commit, it restores
the snapshot early in boot, before the local mounts, SSH, UFW and Docker
start.

A change that widens access (a new account, key, sudo rule, group member,
listening port, UFW or iptables ACCEPT rule, polkit rule, PAM grant, Docker
socket drop-in, `Match` section or relaxed sshd setting) is rolled back even
when every check passes, and waits for a person. When a role that can widen
access changed, the play must also leave every configuration file outside
the transaction's snapshot as it was; the transaction saves those files as
well, and a rollback puts them back. `sudo vps-host-apply --notes-done` is a
person's approval of exactly the widening and the files the refused run
recorded, and of nothing else. A release whose play installs, removes or upgrades a
package is never applied unattended: the configuration is rolled back, the
packages are left as the play left them, and the alert asks for a person. sshd now reads authorized keys from `.ssh/authorized_keys`
alone (`ssh_authorized_keys_file`), so a key in `authorized_keys2` no longer
signs anyone in. `ansible/host-apply-needs-person.tsv`
lists the deploy-user role, `ansible/group_vars/all.yml` (which names who may
sign in) and the trim's lists. The SSH, PAM, firewall, Docker and hardening
roles move to the new `ansible/host-apply-transaction.tsv`, and a server
applies them by itself only when its own `vps-host-apply` runs the
transaction. A firewall change, and a note naming the live-state firewall
check, applies unattended only on a server with an external witness, because
the box's own login does not pass through its firewall. Upgrade notes gain a
third form, `Auto-apply: verified — <steps>`; a `reboot` step keeps the
transaction open until the checks pass after the reboot, and the unattended
upgrade skips its run while a transaction is open. Nineteen earlier
notes that asked a person only to run the play, check access or reboot and
check `auditctl` are reclassified as `yes` or `verified`, and each says what
it said before.

The new-login check uses a probe key that the deploy-user role makes on the
box (`/etc/vps-scaffold/host-txn/probe_ed25519`, root only). Its line in
admin's `authorized_keys` can run only `/usr/bin/true`, with no terminal and
no forwarding, and only from the box's own addresses. The PAM check uses a
system account, `vps-pamprobe`, with no shell and no home, which is not in
`ssh_allow_users`; its password is locked except for the seconds the check
takes, and only root can read it. The role installs `pamtester` and
`openssl` for that check.

The external witness is optional: `host_transaction_external_check: gatus`
asks the operator's Gatus, and `pull` waits for an outside machine to sign
in through a `vps-witness` account whose key can run only the witness's
beat. Without a witness, or when it gives no verdict, the local checks
decide alone, firewall changes wait for a person, and the job record says
"external unverified".

This change needs a person once, because it changes the deploy-user role and
because the server's current `vps-host-apply` has no transaction: until the
new one is installed, changes on the transaction's list still wait for a
person. Set `host_apply_transaction: false` to keep the previous behaviour
on a server.

**Operator actions.** Run the site play once by hand, with a second SSH
session open. Then run `sudo vps-host-txn verify` on the box and check that
every access check says PASS (docs/12 lists them); `external` may say SKIP
when no witness is set.
