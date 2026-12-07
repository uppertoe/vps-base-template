#!/usr/bin/env bash
# The renderer and the deploy checks against the shapes of the production
# server repos (docker/tests/fixtures/server-shapes/, exported with
# scripts/tests/export-server-shape.py, names made generic). Each shape is
# copied with this scaffold in place, its settings stubbed as the server CI
# stubs them, rendered, resolved with docker compose config, and checked by
# render-egress.py --verify (and render-app-uids.py --verify where that
# exists). Every shape must pass: a check that refuses a production shape
# would refuse that server's every deploy.
#
#   bash docker/tests/test-server-shapes.sh
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
if ! command -v docker >/dev/null || ! docker compose version >/dev/null 2>&1; then
  echo "SKIP: needs docker compose"
  exit 0
fi
fails=0
for shape in "$REPO"/docker/tests/fixtures/server-shapes/*/; do
  name=$(basename "$shape")
  d="$WORK/$name"
  mkdir -p "$d/scaffold"
  cp -R "$shape." "$d/"
  (cd "$REPO" && git ls-files -z --cached --others --exclude-standard | tar --null -T - -cf -) | tar -xf - -C "$d/scaffold"
  if (
    cd "$d"
    grep -rhoE '\$\{[A-Za-z_][A-Za-z0-9_]*' docker-compose.yml apps/*/docker-compose.yml 2>/dev/null \
      | sed 's/^..//' | sort -u | while read -r v; do echo "$v=cidummy0" >>.env; done
    echo "DOMAIN=example.org" >>.env
    for ex in apps/*/.env.example; do [[ -f $ex ]] && cp "$ex" "${ex%.example}"; done
    bash scaffold/docker/render-caddy-routes.sh >render.log 2>&1 || { echo "render failed:"; tail -5 render.log; exit 1; }
    docker compose config --format json >full.json 2>config.err || { echo "config failed: $(head -c 300 config.err)"; exit 1; }
    python3 -I scaffold/docker/render-egress.py --verify . 29.0 <full.json
    if [[ $name == template ]]; then
      # A new server starts with outbound access enforced: an app added with
      # no marker at all is enforced, with no route out.
      grep -qx 'egress_enforced: true' .scaffold-server.yml
      mkdir -p apps/newapp
      printf 'services:\n  newapp:\n    image: registry.example/newapp:1\n    user: "65532:65532"\n    volumes:\n      - newapp_data:/data\nvolumes:\n  newapp_data: {}\n' \
        >apps/newapp/docker-compose.yml
      # shellcheck disable=SC2016  # a literal Caddy placeholder
      printf '# scaffold-lint: public -- the test app\nnewapp.{$DOMAIN} {\n\trespond "ok" 200\n}\n' >apps/newapp/newapp.caddy
      printf '  - apps/newapp/docker-compose.yml\n' >>docker-compose.yml
      bash scaffold/docker/render-caddy-routes.sh >render.log 2>&1 || { echo "render with a new app failed:"; tail -5 render.log; exit 1; }
      grep -qx 'egress: newapp is enforced' render.log || { echo "a new app on a new server is not enforced"; exit 1; }
      grep -q 'egress.yml' .generated/caddy/networks.yml
      docker compose config --format json >full.json 2>config.err || { echo "config failed: $(head -c 300 config.err)"; exit 1; }
      python3 -c 'import json,sys; c=json.load(open("full.json")); n=c["networks"]; sys.exit(0 if n["newapp_proxy"].get("internal") else 1)' \
        || { echo "the new app's network is not internal"; exit 1; }
      python3 -I scaffold/docker/render-egress.py --verify . 29.0 <full.json
    fi
    if [[ -f scaffold/docker/render-app-uids.py ]]; then
      python3 -I scaffold/docker/render-app-uids.py --verify . <full.json
    fi
  ); then
    echo "ok: $name renders and passes the deploy checks"
  else
    echo "FAIL: $name"
    fails=$((fails + 1))
  fi
done
if [[ $fails -ne 0 ]]; then
  echo "$fails server shape(s) failed"
  exit 1
fi
echo "all server shapes pass"
