# shellcheck shell=bash
# Shared helpers for the updater: settings, GitHub App installation tokens,
# and the ntfy alert. Sourced by the other scripts; never run directly.
#
# Secrets are never placed in a command line. They are read from files under
# $SECRETS_DIR, passed to curl on stdin (-H @- / -K -), and written only to
# 0600 files in the service's runtime directory, which systemd removes when
# the run ends.

set -euo pipefail
umask 077

# shellcheck disable=SC2034 # these are used by the scripts that source this file
{ CONF_FILE="${UPDATER_CONF:-/etc/renovate-updater/updater.conf}"
SECRETS_DIR="${UPDATER_SECRETS:-/etc/renovate-updater/secrets}"
INSTALL_DIR="${UPDATER_HOME:-/opt/renovate-updater}"
STATE_DIR="${UPDATER_STATE:-/var/lib/renovate-updater}"
CACHE_DIR="${UPDATER_CACHE:-/var/cache/renovate-updater}"
RUN_DIR="${RUNTIME_DIRECTORY:-/run/renovate-updater}"
GITHUB_API="${GITHUB_API:-https://api.github.com}"; }

log() { printf '%s\n' "$*" >&2; }
die() { log "error: $*"; exit 1; }

load_conf() {
  [[ -r "$CONF_FILE" ]] || die "cannot read $CONF_FILE"
  # shellcheck source=/dev/null
  . "$CONF_FILE"
  : "${APP_ID:?APP_ID is not set in $CONF_FILE}"
  : "${RENOVATE_IMAGE:?RENOVATE_IMAGE is not set in $CONF_FILE}"
  [[ "$RENOVATE_IMAGE" == *@sha256:* ]] || die "RENOVATE_IMAGE must be pinned by digest"
  MEMORY_LIMIT="${MEMORY_LIMIT:-640m}"
  NODE_HEAP_MB="${NODE_HEAP_MB:-448}"
  CPU_LIMIT="${CPU_LIMIT:-1.5}"
  TOKEN_PERMISSIONS="${TOKEN_PERMISSIONS:-}"
  [[ -n "$TOKEN_PERMISSIONS" ]] || TOKEN_PERMISSIONS='{"contents":"write","pull_requests":"write","issues":"write","workflows":"write","statuses":"write","checks":"read"}'
  FRESHNESS_PERMISSIONS="${FRESHNESS_PERMISSIONS:-}"
  [[ -n "$FRESHNESS_PERMISSIONS" ]] || FRESHNESS_PERMISSIONS='{"contents":"read","actions":"read","issues":"write","pull_requests":"read"}'
}

# One job at a time on this machine: the daily passes and the weekly check
# share this lock, so their containers never hold memory together.
take_lock() {
  exec 9>/run/lock/renovate-updater.lock
  flock -w 21600 9 || die "another updater job held the lock for six hours"
}

b64url() { openssl base64 -A | tr '+/' '-_' | tr -d '='; }

# A GitHub App JWT, valid for nine minutes (GitHub allows ten).
app_jwt() {
  local key="$SECRETS_DIR/app-key.pem" now header payload sig
  [[ -s "$key" ]] || { log "the GitHub App private key is missing: $key"; return 1; }
  now="$(date +%s)"
  header="$(printf '{"alg":"RS256","typ":"JWT"}' | b64url)"
  payload="$(printf '{"iat":%d,"exp":%d,"iss":"%s"}' "$((now - 60))" "$((now + 540))" "$APP_ID" | b64url)"
  sig="$(printf '%s.%s' "$header" "$payload" | openssl dgst -sha256 -sign "$key" -binary | b64url)" || return 1
  printf '%s.%s.%s' "$header" "$payload" "$sig"
}

# gh_api_app METHOD PATH [JSON-BODY-FILE]: call the API as the app (JWT).
# The Authorization header goes to curl on stdin, never in argv.
gh_api_app() {
  local method="$1" path="$2" body="${3:-}" jwt
  jwt="$(app_jwt)" || return 1
  local args=(-fsS --retry 3 --retry-all-errors -X "$method"
    -H "Accept: application/vnd.github+json"
    -H "X-GitHub-Api-Version: 2022-11-28" -H @-)
  [[ -n "$body" ]] && args+=(--data-binary "@$body")
  printf 'Authorization: Bearer %s\n' "$jwt" | curl "${args[@]}" "$GITHUB_API$path"
}

# installation_token OWNER REPOS PERMISSIONS-JSON
# Prints a one-hour installation token for OWNER. REPOS is a comma list of
# repository names, or "*" for the whole installation.
installation_token() {
  local owner="$1" repos="$2" perms="$3" inst body
  # Each step is checked: callers may run this where set -e does not apply.
  local list
  list="$(gh_api_app GET "/app/installations?per_page=100")" || { log "cannot list the app's installations"; return 1; }
  inst="$(jq -r --arg o "$owner" '.[] | select(.account.login == $o) | .id' <<<"$list" | head -n1)"
  [[ -n "$inst" ]] || { log "the app is not installed on $owner"; return 1; }
  body="$(mktemp -p "$RUN_DIR")"
  jq -n --arg repos "$repos" --argjson perms "$perms" '
    {permissions: $perms}
    + (if $repos == "*" then {} else {repositories: ($repos | split(",") | map(select(length > 0)))} end)
  ' >"$body"
  local resp
  resp="$(gh_api_app POST "/app/installations/$inst/access_tokens" "$body")" || { rm -f "$body"; log "GitHub refused the installation token for $owner"; return 1; }
  rm -f "$body"
  jq -er .token <<<"$resp"
}

# alert TITLE MESSAGE: one ntfy message. The topic and the optional token are
# secrets read from files; curl reads the URL and header from stdin (-K -).
alert() {
  local title="$1" msg="$2" topic server token=""
  server="${NTFY_SERVER:-https://ntfy.sh}"
  if [[ ! -s "$SECRETS_DIR/ntfy-topic" ]]; then
    log "no ntfy topic in $SECRETS_DIR/ntfy-topic; alert not sent: $title"
    return 0
  fi
  topic="$(tr -d "[:space:]\"'" <"$SECRETS_DIR/ntfy-topic")"
  [[ -s "$SECRETS_DIR/ntfy-token" ]] && token="$(tr -d '[:space:]' <"$SECRETS_DIR/ntfy-token")"
  {
    printf 'url = "%s/%s"\n' "${server%/}" "$topic"
    printf 'header = "Title: %s"\n' "$title"
    printf 'header = "Tags: warning"\n'
    [[ -n "$token" ]] && printf 'header = "Authorization: Bearer %s"\n' "$token"
    true
  } | curl -fsS --retry 3 -o /dev/null -K - --data-binary "$msg"
}
