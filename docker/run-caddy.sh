#!/bin/sh
set -eu

generated_config="/tmp/Caddyfile"

# The Caddy global options block goes FIRST (it must precede all site blocks;
# comments may precede it). If ACME_EMAIL is set it carries the Let's Encrypt
# contact email: without a valid email Caddy registers the ACME account with a
# bogus "default" contact, which Let's Encrypt rejects (invalidContact).
#
# It always carries the token filter on the default logger, the one Caddy's
# own messages and the HTTP error log write to: an error entry dumps the whole
# request, so a failed request for a magic link, an unsubscribe link or a guest
# pass would otherwise put that bearer token on stdout, into journald and into
# the shipped logs. Same rule as the access log (render-caddy-routes.sh): a
# 16+ character URL-safe base64 path segment or query value becomes REDACTED,
# as does a 32+ character one carrying a file extension (a calendar feed, a
# signed file URL), in the request line, the Referer, htmx's Hx-Current-Url
# and the Location header of a redirect. The delimiters around the token may
# be percent-encoded (%2F %3D before, %2F %3F %26 after), which is how the
# login redirect carries the asked-for URL inside its rd= value. The offline
# test in docker/tests/test-render-caddy-routes.sh keeps this block and the
# renderer's identical.
: > "$generated_config"

# The mounted Caddyfile may open with a global options block of its own
# (Caddyfile.local is exactly `{ local_certs }`, mounted over the production
# file by docker-compose.override.yml and the CI smoke test). Caddy accepts one
# key-less block, and ours has to be first, so a leading block is split off
# here and its options folded into ours; whatever follows it is appended as
# the site configuration. Brace depth is tracked so a nested block inside the
# global one (a `log { … }`) does not end it early.
mounted_config="/etc/caddy/Caddyfile"
mounted_globals="/tmp/Caddyfile.globals"
mounted_sites="/tmp/Caddyfile.sites"
# Start each run from empty files: /tmp can survive a container restart, and a
# globals file left by a previous Caddyfile must not outlive the global block
# that wrote it.
: > "$mounted_globals"
: > "$mounted_sites"
awk -v globals="$mounted_globals" -v sites="$mounted_sites" '
  state == 0 && /^[[:space:]]*(#|$)/ { print > sites; next }
  state == 0 && /^[[:space:]]*\{[[:space:]]*$/ { state = 1; depth = 1; next }
  state == 0 { state = 2 }
  state == 1 {
    line = $0
    opens = gsub(/\{/, "{", line); closes = gsub(/\}/, "}", line)
    # The admin endpoint belongs to the scaffold alone (written last, below): an
    # admin line in the repo own global block, with any block it opens, is
    # dropped, so it can neither reopen a TCP listener nor move the socket.
    if (skipping) {
      skipping += opens - closes; depth += opens - closes
      if (skipping <= 0) { skipping = 0 }
      next
    }
    if (depth == 1 && line ~ /^[[:space:]]*admin([[:space:]]|$)/) {
      depth += opens - closes
      if (opens > closes) { skipping = opens - closes }
      next
    }
    depth += opens - closes
    if (depth == 0) { state = 2; next }
    print > globals
    next
  }
  { print > sites }
' "$mounted_config"
[ -f "$mounted_globals" ] || : > "$mounted_globals"
[ -f "$mounted_sites" ] || : > "$mounted_sites"

# The admin API listens only on a unix socket, never on a TCP port: mode
# 0600, on the tmpfs caddy.base.yml mounts at /run/caddy-admin, owned by
# Caddy's own uid. The line is written last in the global block, and an
# admin line in the repo's own global block is dropped. The healthcheck asks it with curl, and the deploy engine
# reaches it from the host as root through /proc/<pid>/root
# (docs/deploy-engine.md, "Caddy's admin API"). Nothing else can.
{
  printf '{\n'
  if [ -n "${ACME_EMAIL:-}" ]; then
    printf '\temail %s\n' "$ACME_EMAIL"
  fi
  cat <<'GLOBAL'
	log {
		format filter {
			wrap json
			fields {
				request>uri regexp ([/=]|%2[Ff]|%3[Dd])(?:[A-Za-z0-9_-]{16,}([/?&]|%2[Ff]|%3[Ff]|%26|$)|[A-Za-z0-9_-]{32,}(\.[A-Za-z0-9]{1,8}(?:[/?&]|%2[Ff]|%3[Ff]|%26|$))) ${1}REDACTED${2}${3}
				request>headers>Referer regexp ([/=]|%2[Ff]|%3[Dd])(?:[A-Za-z0-9_-]{16,}([/?&]|%2[Ff]|%3[Ff]|%26|$)|[A-Za-z0-9_-]{32,}(\.[A-Za-z0-9]{1,8}(?:[/?&]|%2[Ff]|%3[Ff]|%26|$))) ${1}REDACTED${2}${3}
				request>headers>Hx-Current-Url regexp ([/=]|%2[Ff]|%3[Dd])(?:[A-Za-z0-9_-]{16,}([/?&]|%2[Ff]|%3[Ff]|%26|$)|[A-Za-z0-9_-]{32,}(\.[A-Za-z0-9]{1,8}(?:[/?&]|%2[Ff]|%3[Ff]|%26|$))) ${1}REDACTED${2}${3}
				resp_headers>Location regexp ([/=]|%2[Ff]|%3[Dd])(?:[A-Za-z0-9_-]{16,}([/?&]|%2[Ff]|%3[Ff]|%26|$)|[A-Za-z0-9_-]{32,}(\.[A-Za-z0-9]{1,8}(?:[/?&]|%2[Ff]|%3[Ff]|%26|$))) ${1}REDACTED${2}${3}
			}
		}
	}
GLOBAL
  cat "$mounted_globals"
  # Last, so that it is the admin setting Caddy keeps even if one slipped
  # through above.
  printf '\tadmin unix//run/caddy-admin/admin.sock|0600\n'
  printf '}\n\n'
} >> "$generated_config"
cat "$mounted_sites" >> "$generated_config"
if [ -f /etc/caddy/apps.caddy ]; then
  cat /etc/caddy/apps.caddy >> "$generated_config"
fi

# Go's garbage collector only works to stay under a memory ceiling if it is
# told one. On a small host Caddy's heap otherwise grows with the request rate
# (45 to 160 MiB in the 512 MB benchmark, 2026-12-09) until the host, not Caddy,
# runs out. The ceiling is derived from the container's own limit (the cgroup's
# memory.max, which is compose's mem_limit), as CADDY_GOMEMLIMIT_PERCENT of it,
# (default 40; the compose file sets neither knob, so nothing changes for a
# running Caddy) and is applied only on a host with less than CADDY_GOMEMLIMIT_BELOW_MB of
# memory, so a 2 GB host keeps the behaviour it has always had. A GOMEMLIMIT
# the operator has set already is left alone. It is a soft limit: Go collects
# harder as it nears it and never refuses a request.
percent="${CADDY_GOMEMLIMIT_PERCENT:-40}"
if [ -z "${GOMEMLIMIT:-}" ] && [ "$percent" -gt 0 ] 2>/dev/null; then
  limit_bytes=$(cat "${CADDY_CGROUP_MEMORY_MAX:-/sys/fs/cgroup/memory.max}" 2>/dev/null || true)
  host_kb=$(awk '/^MemTotal:/ { print $2 }' "${CADDY_MEMINFO:-/proc/meminfo}" 2>/dev/null || true)
  case "$limit_bytes$host_kb" in
    *[!0-9]*|"") ;;
    *)
      if [ "$((host_kb / 1024))" -lt "${CADDY_GOMEMLIMIT_BELOW_MB:-1024}" ]; then
        GOMEMLIMIT="$((limit_bytes * percent / 100))"
        export GOMEMLIMIT
      fi
      ;;
  esac
fi

exec caddy run --config "$generated_config" --adapter caddyfile
