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
check-app-declarations.py|deployd/internal/system/gates.go|check-app-declarations.py
vps-deploy-precheck|deployd/cmd/vps-deployd/main.go|/usr/local/sbin/vps-deploy-precheck
vps-container-logs save|deployd/internal/system/host.go|vps-container-logs
vps-release prepare|deployd/internal/system/releases.go|"prepare"
vps-release recheck|deployd/internal/system/releases.go|"recheck"
vps-deploy-probes|deployd/cmd/vps-deployd/main.go|/usr/local/sbin/vps-deploy-probes
vps-secrets-render|deployd/internal/system/releases.go|vps-release
docker image prune -af|deployd/internal/system/stack.go|"image", "prune", "-af"
ROWS
exit "$fail"
