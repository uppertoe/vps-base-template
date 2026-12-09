## 2026-12-06 — CloudFormation templates for the AWS buckets, users and SES

Auto-apply: yes

`cloudformation/` now holds the templates for each server's backup bucket and
log bucket and for an organisation's SES sending, with `scripts/cfn/plan.sh`
to plan a change and CI checks that run offline (docs/external-services.md). Nothing on a
server changes, and nothing in AWS changes until the owner plans and executes
a change set. `aws-backup-setup.py` and `aws-logs-setup.py` are marked as
superseded and keep working until the existing buckets and users have been
imported into stacks, which docs/external-services.md describes ("Adopting the existing buckets
and users").
