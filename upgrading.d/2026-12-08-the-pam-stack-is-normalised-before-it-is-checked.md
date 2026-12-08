## 2026-12-08 — The PAM stack is normalised before it is checked

Auto-apply: yes

The baseline-hardening role now puts `/etc/pam.d/common-auth` right before it
checks it. A second `pam_faillock.so authfail` line, left behind by the late-November
faillock jump fault, no longer stops the host play at "Check that pam_faillock
sits around pam_unix in the stack". The role removes the duplicate, counts
pam_unix's `success=` jump from the file so that it lands on `pam_permit`, and
walks the result for a correct password, a wrong password and a locked account
before it replaces the file. The previous file is kept as
`/var/backups/vps-scaffold/common-auth.previous`. A stack the role does not
understand is left untouched, and the existing checks still stop the play.

**Operator actions.** None.
