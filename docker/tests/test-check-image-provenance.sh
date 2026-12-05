#!/usr/bin/env bash
# shellcheck disable=SC2015  # ok never fails, so A && ok || bad is if-then-else here
# Tests for how scripts/server/check-image-provenance.sh chooses the
# first-party namespaces. A stub docker reports every image unreadable, so
# each first-party image the script picks shows up as one "cannot read" line
# and nothing reaches the network.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
fails=0
ok() { echo "ok   $*"; }
bad() { echo "FAIL $*"; fails=$((fails + 1)); }

mkdir -p "$TMP/bin" "$TMP/srv/apps/one" "$TMP/srv/apps/two"
printf '#!/bin/sh\nexit 1\n' > "$TMP/bin/docker"
chmod +x "$TMP/bin/docker"
cat > "$TMP/srv/apps/one/docker-compose.yml" <<'EOF'
services:
  one:
    image: ghcr.io/example-org/one:1@sha256:1111111111111111111111111111111111111111111111111111111111111111
EOF
cat > "$TMP/srv/apps/two/docker-compose.yml" <<'EOF'
services:
  two:
    image: ghcr.io/other-org/two:1@sha256:2222222222222222222222222222222222222222222222222222222222222222
  three:
    image: docker.io/library/postgres:18@sha256:3333333333333333333333333333333333333333333333333333333333333333
EOF

# run <label> [env...]: runs the check in the fake server repo, output in $out.
run() {
  out="$(cd "$TMP/srv" && env -u GITHUB_STEP_SUMMARY PATH="$TMP/bin:$PATH" "$@" \
    bash "$REPO/scripts/server/check-image-provenance.sh" 2>&1)" || true
}
picked() { grep -oE 'cannot read ghcr\.io/[^ ]+' <<<"$out" | sed 's/cannot read //' | sort | paste -sd' ' -; }

run GITHUB_REPOSITORY_OWNER=example-org
[[ "$(picked)" == "ghcr.io/example-org/one:1" ]] && grep -q "first_party_owners is not set" <<<"$out" \
  && ok "unset: the repository owner's images only, with a note naming the setting" \
  || { bad "unset: the repository owner's images only"; echo "$out"; }

printf 'image_provenance: true\nfirst_party_owners: example-org other-org  # both\n' > "$TMP/srv/.scaffold-server.yml"
run GITHUB_REPOSITORY_OWNER=example-org
[[ "$(picked)" == "ghcr.io/example-org/one:1 ghcr.io/other-org/two:1" ]] && ! grep -q "is not set" <<<"$out" \
  && ok ".scaffold-server.yml: both owners' images, never a third party's" \
  || { bad ".scaffold-server.yml: both owners' images"; echo "$out"; }

run FIRST_PARTY_OWNERS=other-org
[[ "$(picked)" == "ghcr.io/other-org/two:1" ]] && ok "FIRST_PARTY_OWNERS overrides the file" \
  || { bad "FIRST_PARTY_OWNERS overrides the file"; echo "$out"; }

printf 'first_party_owners: "bad owner/name"\n' > "$TMP/srv/.scaffold-server.yml"
run
grep -q "not a GitHub owner name" <<<"$out" && ok "an invalid owner fails with the fix" \
  || { bad "an invalid owner fails with the fix"; echo "$out"; }

(( fails == 0 )) || { echo "$fails failure(s)"; exit 1; }
echo "all image provenance tests passed"
