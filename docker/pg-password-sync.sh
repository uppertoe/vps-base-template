#!/usr/bin/env bash
# pg-password-sync.sh -- make a Postgres role's password the one compose will
# give the app, before the app is recreated with it.
#
#   bash scaffold/docker/pg-password-sync.sh <db-service> <role> <database> [<VAR>]
#   bash scaffold/docker/pg-password-sync.sh --check <db-service> <role> <database>
#
# Called from an app's deploy.sh, which vps-deploy runs from the release root
# after the switch and before `docker compose up` (docs/15 §3, step 8):
#
#   bash scaffold/docker/pg-password-sync.sh planka-db planka planka
#
# The password is the database service's VAR (default POSTGRES_PASSWORD) in
# the resolved compose configuration, which is the same interpolated value
# the app's DATABASE_URL is built from. When the role already accepts it over
# the container's network address, nothing is done. Otherwise the script sets
# it with ALTER ROLE over the container's local socket, which the official
# image trusts, and checks again. The statement carries a SCRAM-SHA-256
# verifier computed here, never the password itself, so a statement log
# holds nothing that signs in.
#
# Rotation (docs/credential-rotation.md) depends on this hook: a new password in the settings
# reaches the database at the deploy that renders it, and an automatic
# rollback, which runs the hooks again, puts the old one back.
#
# --check reads a password on stdin and prints one word: accepted, refused or
# unknown (the network check could not run). rotate-box.sh uses it.
#
# No password is ever printed or placed in an argument list: it reaches psql
# through stdin and the environment of a process inside the container.
set -euo pipefail

die() { echo "pg-password-sync: $*" >&2; exit 1; }

check_only=0
if [[ "${1:-}" == --check ]]; then check_only=1; shift; fi
(( $# >= 3 && $# <= 4 )) || die "usage: pg-password-sync.sh [--check] <db-service> <role> <database> [<VAR>]"
service="$1" role="$2" database="$3" var="${4:-POSTGRES_PASSWORD}"
[[ "$service" =~ ^[a-z0-9][a-z0-9_.-]*$ ]] || die "'$service' is not a compose service name"
[[ "$role" =~ ^[a-z_][a-z0-9_]*$ ]] || die "'$role' is not a plain Postgres role name"
[[ "$database" =~ ^[a-z_][a-z0-9_]*$ ]] || die "'$database' is not a plain database name"
[[ "$var" =~ ^[A-Z][A-Z0-9_]*$ ]] || die "'$var' is not a setting name"

project="${COMPOSE_PROJECT_NAME:-deploy}"
container="$(docker ps -q --filter "label=com.docker.compose.project=$project" \
  --filter "label=com.docker.compose.service=$service" | head -n1)"
[[ -n "$container" ]] || die "no running container for the service $service"

# check PASSWORD-ON-STDIN: one word. The address is the container's own on its
# network, because the image's pg_hba trusts loopback and the socket, so only
# a network connection asks for the password.
check() {
  docker exec -i "$container" sh -c '
    IFS= read -r p || [ -n "$p" ]
    addr="$(hostname -i 2>/dev/null | tr " " "\n" | grep -v "^127\." | grep -v ":" | head -n1)"
    [ -n "$addr" ] || { echo unknown; exit 0; }
    if out="$(PGPASSWORD="$p" PGCONNECT_TIMEOUT=5 psql -X -h "$addr" -U "$1" -d "$2" -tAqc "select 1" 2>&1)"; then
      echo accepted
    elif printf "%s" "$out" | grep -q "password authentication failed"; then
      echo refused
    else
      echo unknown
    fi' sh "$role" "$database"
}

if (( check_only )); then
  check
  exit 0
fi

# The value compose will give the database service, read from the resolved
# configuration in the release (the working directory).
password="$(docker compose config --format json 2>/dev/null | python3 -I -c '
import json, sys
svc, var = sys.argv[1], sys.argv[2]
env = (json.load(sys.stdin).get("services", {}).get(svc) or {}).get("environment") or {}
if isinstance(env, list):
    env = dict(e.split("=", 1) if "=" in e else (e, "") for e in env)
v = env.get(var)
sys.stdout.write("" if v is None else str(v))
' "$service" "$var")" || die "could not read the compose configuration"
[[ -n "$password" ]] || die "$var is empty or missing for $service in the compose configuration; nothing changed"
[[ "$password" =~ ^[[:print:]]+$ && "$password" != *$'\n'* ]] || die "$var for $service holds characters other than printable ASCII; set the password by hand"

state="$(printf '%s\n' "$password" | check)"
if [[ "$state" == accepted ]]; then
  echo "pg-password-sync: $role on $service already accepts the configured password."
  exit 0
fi

# SCRAM-SHA-256 verifier (RFC 7677, as Postgres stores it), from the password
# on stdin. Printable ASCII is unchanged by SASLprep, which Postgres applies.
# shellcheck disable=SC2016  # Python, not shell
verifier="$(printf '%s' "$password" | python3 -I -c '
import base64, hashlib, hmac, os, sys
pw = sys.stdin.buffer.read()
salt, it = os.urandom(16), 4096
salted = hashlib.pbkdf2_hmac("sha256", pw, salt, it)
ck = hmac.new(salted, b"Client Key", "sha256").digest()
sk = hmac.new(salted, b"Server Key", "sha256").digest()
b = lambda x: base64.b64encode(x).decode()
print(f"SCRAM-SHA-256${it}:{b(salt)}${b(hashlib.sha256(ck).digest())}:{b(sk)}")
')"
[[ "$verifier" =~ ^SCRAM-SHA-256\$4096:[A-Za-z0-9+/=]+\$[A-Za-z0-9+/=]+:[A-Za-z0-9+/=]+$ ]] || die "could not compute the password verifier"

printf 'ALTER ROLE "%s" PASSWORD '"'"'%s'"'"';\n' "$role" "$verifier" \
  | docker exec -i "$container" psql -X -q -v ON_ERROR_STOP=1 -U "$role" -d "$database" >/dev/null 2>&1 \
  || die "ALTER ROLE failed for $role on $service (psql's message is withheld, because it can quote the statement); the password is unchanged"

state="$(printf '%s\n' "$password" | check)"
case "$state" in
  accepted) echo "pg-password-sync: $role on $service now accepts the configured password." ;;
  unknown)  echo "pg-password-sync: set the password for $role on $service; the network check could not run to confirm it." ;;
  *) die "$role on $service still refuses the configured password after ALTER ROLE" ;;
esac
