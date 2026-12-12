#!/usr/bin/env bash
# Create a CloudFormation change set for one of the Backbar templates and print
# what it would do. It never executes the change set: the operator reads the
# plan, then runs the execute command it prints. See docs/external-services.md.
#
#   bash scaffold/scripts/cfn/plan.sh TEMPLATE --stack NAME [--param Key=Value ...]
#        [--import RESOURCES.json] [--profile PROFILE] [--region REGION]
#
#   TEMPLATE   backup, audit or email (cloudformation/<TEMPLATE>.yaml)
#   --import   adopt existing resources (an IMPORT change set); RESOURCES.json
#              is a filled copy of cloudformation/import/<TEMPLATE>.json
#
# It needs TEMPORARY administrator credentials (an SSO session or `aws login`),
# and refuses a long-lived IAM user's key. It is never run in CI. The change
# set it creates changes nothing until someone executes it; delete an unwanted
# one with the delete-change-set command it prints.
#
# Exit status: 0 when the plan is safe to read and execute, 3 when the plan
# replaces or removes a resource (read it with care; a named bucket cannot be
# replaced and the execute would fail), 1 on any other error.
set -euo pipefail

usage() { sed -n '2,21p' "$0" | sed 's/^# \{0,1\}//'; exit "${1:-2}"; }

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

[[ $# -ge 1 ]] || usage
template="$1"; shift
case "$template" in
  backup|audit|email) ;;
  -h|--help) usage 0 ;;
  *) echo "plan.sh: TEMPLATE must be backup, audit or email, not '$template'" >&2; exit 2 ;;
esac

stack="" import_file="" profile="" region="ap-southeast-2"
params=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --stack) stack="${2:?--stack needs a name}"; shift 2 ;;
    --param) params+=("${2:?--param needs Key=Value}"); shift 2 ;;
    --import) import_file="${2:?--import needs a file}"; shift 2 ;;
    --profile) profile="${2:?--profile needs a name}"; shift 2 ;;
    --region) region="${2:?--region needs a region}"; shift 2 ;;
    -h|--help) usage 0 ;;
    *) echo "plan.sh: unknown argument '$1'" >&2; usage ;;
  esac
done
[[ -n "$stack" ]] || { echo "plan.sh: --stack is required" >&2; exit 2; }
command -v aws >/dev/null || { echo "plan.sh: the AWS CLI (v2) is required" >&2; exit 1; }
command -v python3 >/dev/null || { echo "plan.sh: python3 is required" >&2; exit 1; }

aws_cfn() {
  local extra=()
  [[ -n "$profile" ]] && extra+=(--profile "$profile")
  aws --no-cli-pager --region "$region" ${extra[@]+"${extra[@]}"} "$@"
}

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

# Temporary credentials only: an assumed role (SSO or aws login), never an
# IAM user's long-lived key.
caller="$(aws_cfn sts get-caller-identity --query Arn --output text)"
case "$caller" in
  *:assumed-role/*|*:federated-user/*) ;;
  *) echo "plan.sh: refusing to plan as $caller; use temporary administrator credentials (SSO or 'aws login')" >&2
     exit 1 ;;
esac
account="$(aws_cfn sts get-caller-identity --query Account --output text)"
echo "Account: $account"
echo "Caller:  $caller"
echo "Region:  $region"
echo "Stack:   $stack"

body="$root/cloudformation/$template.yaml"
import_args=()
if [[ -n "$import_file" ]]; then
  [[ -f "$import_file" ]] || { echo "plan.sh: $import_file not found" >&2; exit 1; }
  if grep -q '<[a-z0-9-]*>' "$import_file"; then
    echo "plan.sh: $import_file still holds <placeholders>; fill in the existing names first" >&2
    exit 1
  fi
  python3 "$root/scripts/cfn/import-template.py" "$body" "$import_file" > "$work/import.json"
  body="$work/import.json"
  import_args=(--resources-to-import "file://$import_file")
  type=IMPORT
elif aws_cfn cloudformation describe-stacks --stack-name "$stack" >/dev/null 2>&1; then
  type=UPDATE
else
  type=CREATE
fi
echo "Type:    $type"

param_args=()
if [[ ${#params[@]} -gt 0 ]]; then
  param_args=(--parameters)
  for p in "${params[@]}"; do
    [[ "$p" == *=* ]] || { echo "plan.sh: --param '$p' is not Key=Value" >&2; exit 2; }
    param_args+=("ParameterKey=${p%%=*},ParameterValue=${p#*=}")
  done
fi

name="plan-$(date -u +%Y%m%dT%H%M%SZ)"
aws_cfn cloudformation create-change-set \
  --stack-name "$stack" --change-set-name "$name" --change-set-type "$type" \
  --template-body "file://$body" --capabilities CAPABILITY_NAMED_IAM \
  --description "Backbar $template plan" \
  ${param_args[@]+"${param_args[@]}"} ${import_args[@]+"${import_args[@]}"} >/dev/null

if ! aws_cfn cloudformation wait change-set-create-complete --stack-name "$stack" --change-set-name "$name"; then
  aws_cfn cloudformation describe-change-set --stack-name "$stack" --change-set-name "$name" \
    --query '[Status, StatusReason]' --output text >&2 || true
  echo "plan.sh: the change set was not created; the reason is above" >&2
  exit 1
fi

aws_cfn cloudformation describe-change-set --stack-name "$stack" --change-set-name "$name" \
  --output json > "$work/plan.json"

set +e
python3 - "$work/plan.json" <<'PY'
import json, sys
plan = json.load(open(sys.argv[1]))
risky = False
print(f"\n{'Action':<8} {'Resource':<22} {'Type':<28} {'Replacement':<12} Changes")
for change in plan.get("Changes", []):
    rc = change["ResourceChange"]
    replacement = rc.get("Replacement", "-") or "-"
    scope = ",".join(rc.get("Scope", [])) or "-"
    print(f"{rc['Action']:<8} {rc['LogicalResourceId']:<22} {rc['ResourceType']:<28} {replacement:<12} {scope}")
    for d in rc.get("Details", []):
        t = d.get("Target", {})
        print(f"{'':<8}   {t.get('Attribute', '')} {t.get('Name', '')} ({t.get('RequiresRecreation', '')})")
    if rc["Action"] == "Remove" or replacement in ("True", "Conditional"):
        risky = True
if not plan.get("Changes"):
    print("(no changes)")
if risky:
    print("\nWARNING: this plan replaces or removes a resource. Retain keeps the old one, "
          "but read every line above before executing it.")
sys.exit(3 if risky else 0)
PY
status=$?
set -e

profile_flag=""
[[ -n "$profile" ]] && profile_flag=" --profile $profile"
cat <<EOF

Nothing has changed yet. To apply this plan:
  aws cloudformation execute-change-set --region $region$profile_flag --stack-name $stack --change-set-name $name
To discard it:
  aws cloudformation delete-change-set --region $region$profile_flag --stack-name $stack --change-set-name $name
EOF
if [[ "$type" != UPDATE ]]; then
  cat <<EOF
Once a new stack has been created or imported, protect it:
  aws cloudformation update-termination-protection --region $region$profile_flag --stack-name $stack --enable-termination-protection
  aws cloudformation set-stack-policy --region $region$profile_flag --stack-name $stack --stack-policy-body file://$root/cloudformation/stack-policy.json
EOF
fi
exit "$status"
