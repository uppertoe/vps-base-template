#!/usr/bin/env bash
# Validate the CloudFormation templates offline: cfn-lint, the cfn-guard
# security rules and their own test cases, and the unit test of the IAM
# policies. Makes no AWS call and needs no credentials. CI's CloudFormation
# job runs it; locally it needs the pinned cfn-lint and PyYAML on the path
# (pip install -r scripts/cfn/requirements.txt) and cfn-guard (docs/external-services.md).
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$root"

templates=(cloudformation/backup.yaml cloudformation/audit.yaml cloudformation/email.yaml)

echo "== cfn-lint"
cfn-lint --version
cfn-lint --regions ap-southeast-2 us-east-1 -- "${templates[@]}"

echo "== cfn-guard rule tests"
cfn-guard --version
cfn-guard test --rules-file cloudformation/rules/security.guard \
  --test-data cloudformation/rules/security_tests.yaml

echo "== cfn-guard validate"
data=()
for t in "${templates[@]}"; do data+=(--data "$t"); done
cfn-guard validate --rules cloudformation/rules/security.guard "${data[@]}" --show-summary fail

echo "== policy unit test"
python3 cloudformation/tests/test_templates.py

echo "CloudFormation checks passed."
