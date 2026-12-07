#!/usr/bin/env bash
# install.sh: install or update the Renovate updater on this machine.
#
#   sudo ./install.sh --conf updater.conf --config-js config.js [--enable-timers]
#
# Run it again after changing either file; it is safe to repeat. It never
# reads, writes or prints a secret: it only creates the empty secret files,
# root-owned and 0600, for the owner to fill (README.md, "Secrets").
set -euo pipefail
umask 022

GH_VERSION=2.105.0
declare -A GH_SHA256=(
  [arm64]=b1278c75107423d818f1937fd92cafc9e5e9b606631568f68d7fb816f5885a02
  [amd64]=79e7ab5db738c48777b696e374f8b428f0647debfb424f44d2f426370407fe2f
)

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
conf="" configjs="" enable=0
while (($#)); do
  case "$1" in
    --conf) conf="$2"; shift ;;
    --config-js) configjs="$2"; shift ;;
    --enable-timers) enable=1 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
  shift
done
[[ $EUID -eq 0 ]] || { echo "run as root (sudo)" >&2; exit 1; }
[[ -r "$conf" && -r "$configjs" ]] || { echo "usage: $0 --conf FILE --config-js FILE [--enable-timers]" >&2; exit 2; }
for c in docker curl jq openssl tar sha256sum; do
  command -v "$c" >/dev/null || { echo "missing $c" >&2; exit 1; }
done

# shellcheck source=/dev/null
. "$conf"
: "${RENOVATE_IMAGE:?}" "${UPDATER_SCHEDULE:?}"
[[ "$RENOVATE_IMAGE" == *@sha256:* ]] || { echo "RENOVATE_IMAGE must be pinned by digest" >&2; exit 1; }

app=/opt/renovate-updater
install -d -m 0755 "$app" "$app/bin" "$app/vendor"
install -m 0755 "$here"/bin/renovate-updater "$here"/bin/renovate-freshness "$here"/bin/alert \
  "$here"/bin/freshness-in-container.sh "$app/bin/"
install -m 0644 "$here/bin/lib.sh" "$app/bin/lib.sh"
install -m 0644 "$here/README.md" "$app/README.md"
install -m 0644 "$configjs" "$app/config.js"

install -d -m 0755 /etc/renovate-updater
install -m 0644 "$conf" /etc/renovate-updater/updater.conf
install -d -m 0700 /etc/renovate-updater/secrets
for f in app-key.pem registry-token ntfy-topic ntfy-token; do
  [[ -e /etc/renovate-updater/secrets/$f ]] || install -m 0600 /dev/null "/etc/renovate-updater/secrets/$f"
  chown root:root "/etc/renovate-updater/secrets/$f"
  chmod 0600 "/etc/renovate-updater/secrets/$f"
done

# Renovate's cache, owned by the image's non-root user.
install -d -m 0700 -o "${RENOVATE_UID:-12021}" -g 0 /var/cache/renovate-updater
install -d -m 0700 /var/lib/renovate-updater

# gh, pinned and checked, for the freshness check (mounted read-only into the
# container; never on the host's PATH).
arch="$(dpkg --print-architecture 2>/dev/null || uname -m)"
case "$arch" in aarch64) arch=arm64 ;; x86_64) arch=amd64 ;; esac
if [[ "$("$app/vendor/gh" --version 2>/dev/null | head -n1)" != *"$GH_VERSION"* ]]; then
  tmp="$(mktemp -d)"
  trap 'rm -rf "$tmp"' EXIT
  curl -fsSL -o "$tmp/gh.tgz" "https://github.com/cli/cli/releases/download/v$GH_VERSION/gh_${GH_VERSION}_linux_$arch.tar.gz"
  echo "${GH_SHA256[$arch]}  $tmp/gh.tgz" | sha256sum -c --quiet -
  tar -xzf "$tmp/gh.tgz" -C "$tmp"
  install -m 0755 "$tmp/gh_${GH_VERSION}_linux_$arch/bin/gh" "$app/vendor/gh"
fi

nice -n 19 docker pull -q "$RENOVATE_IMAGE" >/dev/null

for u in renovate-updater.service renovate-freshness.service renovate-updater-alert@.service; do
  install -m 0644 "$here/systemd/$u" "/etc/systemd/system/$u"
done
sed "s|@UPDATER_SCHEDULE@|$UPDATER_SCHEDULE|" "$here/systemd/renovate-updater.timer" \
  >/etc/systemd/system/renovate-updater.timer
sed "s|@FRESHNESS_SCHEDULE@|${FRESHNESS_SCHEDULE:-Mon *-*-* 05:07}|" "$here/systemd/renovate-freshness.timer" \
  >/etc/systemd/system/renovate-freshness.timer
chmod 0644 /etc/systemd/system/renovate-updater.timer /etc/systemd/system/renovate-freshness.timer
systemd-analyze calendar "$UPDATER_SCHEDULE" >/dev/null
systemd-analyze calendar "${FRESHNESS_SCHEDULE:-Mon *-*-* 05:07}" >/dev/null
systemctl daemon-reload

if ((enable)); then
  systemctl enable --now renovate-updater.timer renovate-freshness.timer
fi

missing=()
for f in app-key.pem ntfy-topic; do
  [[ -s /etc/renovate-updater/secrets/$f ]] || missing+=("$f")
done
[[ -n "${REGISTRY_HOST:-}" && ! -s /etc/renovate-updater/secrets/registry-token ]] && missing+=(registry-token)
echo "installed. timers: $(systemctl is-enabled renovate-updater.timer 2>/dev/null || true)"
((${#missing[@]})) && echo "secret files still empty: ${missing[*]} (see README.md, Secrets)"
exit 0
