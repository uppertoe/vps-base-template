#!/usr/bin/env bash
# The vps-deployd end-to-end run on a laptop (docs/deploy-engine.md, "Testing"): a Lima VM,
# the rig (setup.sh), N deploys under continuous traffic, then K deploys
# killed at random points and reconciled, then the VM is deleted.
#
#   bash deployd/e2e/run.sh <scaffold-commit> [N=100] [K=10]
#
# Needs limactl and docker on the laptop. The scaffold commit must be on a
# branch of uppertoe/vps-base-template on GitHub and carry the admin-socket
# Caddy. Results are copied to deployd/e2e/results/ (gitignored).
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
base="$(cd "$here/../.." && pwd)"
commit="$1" n="${2:-100}" k="${3:-10}"
vm=deployd-e2e
arch="$(uname -m | sed 's/x86_64/amd64/; s/aarch64/arm64/')"
GO_IMAGE="$(sed -n 's/^GO_IMAGE="\(.*\)"$/\1/p' "$base/deployd/build.sh")"

mkdir -p "$base/deployd/dist" "$here/results"
docker run --rm -v "$base/deployd":/src -w /src -e CGO_ENABLED=0 -e GOOS=linux -e GOARCH="$arch" "$GO_IMAGE" \
  sh -c 'go build -trimpath -o dist/vps-deployd-e2e ./cmd/vps-deployd && go build -trimpath -o dist/loadgen ./e2e/loadgen'

limactl start --name="$vm" --cpus=2 --memory=4 --disk=30 --tty=false template://ubuntu-24.04
trap 'limactl delete -f "$vm" >/dev/null 2>&1 || true' EXIT
limactl shell "$vm" sudo bash "$here/setup.sh" "$commit" "$base" "$base/deployd/dist/vps-deployd-e2e"
limactl shell "$vm" sudo cp "$base/deployd/dist/loadgen" /root/e2e/loadgen
limactl shell "$vm" sudo bash "$here/deploy-loop.sh" /root/e2e/loadgen "$n"
limactl shell "$vm" sudo bash "$here/deploy-loop.sh" /root/e2e/loadgen "$k" --kill
limactl shell "$vm" sudo tar -C /root/e2e -czf - --exclude tpl --exclude server . >"$here/results/e2e-$(date -u +%Y%m%dT%H%M%SZ).tar.gz"
