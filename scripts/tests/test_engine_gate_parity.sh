#!/usr/bin/env bash
# Every gate the shell deploy wrapper runs must also run in the deploy engine
# (docs/deploy-engine.md, "Admission and the per-app gates"): a server that opts into
# vps-deployd must not lose a check the shell would have made. Each row pairs
# what the wrapper calls with where the engine calls the same helper. A row
# whose shell side is absent (its pull request not merged yet) is skipped.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
wrapper=ansible/roles/deploy-user/templates/vps-deploy.j2
fail=0
while IFS='|' read -r shell_token engine_file engine_token; do
  [[ -n "$shell_token" ]] || continue
  if ! grep -qF -- "$shell_token" "$wrapper"; then
    echo "skip: the wrapper does not run $shell_token"
    continue
  fi
  if grep -qF -- "$engine_token" "$engine_file"; then
    echo "ok:   $shell_token runs in the wrapper and in $engine_file"
  else
    echo "FAIL: the wrapper runs $shell_token, but $engine_file does not ($engine_token)"
    fail=1
  fi
done <<'ROWS'
vps-deploy-stack-gate|deployd/cmd/vps-deployd/main.go|/usr/local/sbin/vps-deploy-stack-gate
check-app-declarations.py|deployd/internal/system/gates.go|check-app-declarations.py
vps-deploy-precheck|deployd/cmd/vps-deployd/main.go|/usr/local/sbin/vps-deploy-precheck
vps-container-logs save|deployd/internal/system/host.go|vps-container-logs
vps-release prepare|deployd/internal/system/releases.go|"prepare"
vps-release recheck|deployd/internal/system/releases.go|"recheck"
vps-deploy-probes|deployd/cmd/vps-deployd/main.go|/usr/local/sbin/vps-deploy-probes
vps-secrets-render|deployd/internal/system/releases.go|vps-release
docker image prune -af|deployd/internal/system/stack.go|"image", "prune", "-af"
ROWS
# The stack gate's checks live in one script both paths run; neither may
# call them on its own, or the two would drift again.
for token in render-egress.py render-app-uids.py check-generated-sync.sh; do
  for f in "$wrapper" deployd/internal/system/*.go deployd/internal/engine/*.go; do
    case "$f" in *_test.go) continue ;; esac
    if grep -vE '^[[:space:]]*(#|//)' "$f" | grep -qF -- "$token"; then
      echo "FAIL: $f calls $token itself; it belongs in vps-deploy-stack-gate"
      fail=1
    fi
  done
done
exit "$fail"
