#!/usr/bin/env bash
# rotate.sh -- rotate this server's machine-made credentials (docs/credential-rotation.md).
#
#   bash scripts/rotate.sh                  finish any rotation left part-way,
#                                           then rotate everything due
#   bash scripts/rotate.sh <name>...        rotate these now
#   bash scripts/rotate.sh --suspect <name> rotate now, as a suspected exposure
#   bash scripts/rotate.sh --all            rotate every automatic credential
#   bash scripts/rotate.sh --list           the catalogue and what is due
#   bash scripts/rotate.sh --abandon <name> give up a rotation that was rolled back
#   ... --ssh <alias>                       connect through this SSH alias
#
# Run from the server repo on the laptop that holds the owner's age key and
# the commit-signing key. The catalogue is rotation.yaml at the repo root.
# The work is done by rotate.py beside this file; see its header.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVER_ROOT="${SERVER_ROOT:-$(cd "$SCRIPT_DIR/../../.." && pwd)}"
export SERVER_ROOT
command -v python3 >/dev/null || { echo "rotate: python3 is not installed" >&2; exit 2; }
exec python3 -I "$SCRIPT_DIR/rotate.py" "$@"
