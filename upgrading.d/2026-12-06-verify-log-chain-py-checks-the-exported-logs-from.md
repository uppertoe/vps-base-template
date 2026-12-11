## 2026-12-06 — verify-log-chain.py checks the exported logs from your laptop

Auto-apply: yes

`scripts/server/verify-log-chain.py` checks a server's exported logs in the
Object-Locked log bucket against the log export's hash chain (docs/06). It
runs from your laptop with an administrator profile and changes nothing on
the server or in AWS. Run it once against each server's `log_export_s3_uri`
to confirm the chain checks out, and then once a quarter.
