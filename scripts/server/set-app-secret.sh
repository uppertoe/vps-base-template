#!/usr/bin/env bash
# set-app-secret.sh -- set one setting in an app's encrypted settings file,
# without the value ever appearing on screen or in a command line.
#
#   printf '%s' "$TOKEN" | bash scripts/set-app-secret.sh <app> <KEY>
#   bash scripts/set-app-secret.sh --prompt <app> <KEY>      (typed, not echoed)
#   ... --backup <app> <KEY>    the app's backup settings instead
#
# Run from the server repo, on the laptop that holds the owner's age key. The
# value is read from stdin (or typed at --prompt) and written to
#   secrets/apps/<app>/.env.sops              (the app's .env), or
#   secrets/backup/services/<app>.env.sops    (with --backup),
# replacing KEY if it is already there. A missing file is created, encrypted
# to the recipients .sops.yaml names for that path. Commit the file and push;
# the next deploy renders it, and compose recreates the app because its
# environment changed. See docs/16-working-on-a-server.md.
set -euo pipefail

usage() {
  echo "usage: set-app-secret.sh [--backup] [--prompt] <app> <KEY>  (value on stdin)" >&2
  exit 2
}

backup=0 prompt=0
args=()
while (($#)); do
  case "$1" in
    --backup) backup=1 ;;
    -i|--prompt) prompt=1 ;;
    -h|--help) usage ;;
    -*) echo "set-app-secret: unknown option $1" >&2; usage ;;
    *) args+=("$1") ;;
  esac
  shift
done
((${#args[@]} == 2)) || usage
app="${args[0]}" key="${args[1]}"

[[ "$app" =~ ^[a-z0-9][a-z0-9-]*$ ]] || { echo "set-app-secret: '$app' is not an app name (lower case, digits and hyphens)" >&2; exit 2; }
[[ "$key" =~ ^[A-Z][A-Z0-9_]*$ ]] || { echo "set-app-secret: '$key' is not a setting name (upper case, digits and underscores)" >&2; exit 2; }
command -v sops >/dev/null || { echo "set-app-secret: sops is not installed" >&2; exit 2; }

root="${SERVER_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)}"
cd "$root"
[[ -f .sops.yaml ]] || { echo "set-app-secret: no .sops.yaml in $root; run this from a server repo that uses SOPS" >&2; exit 2; }
if ((backup)); then
  file="secrets/backup/services/$app.env.sops"
else
  file="secrets/apps/$app/.env.sops"
fi

# Read the value. A terminal on stdin without --prompt would echo what is
# typed, so that is refused.
if ((prompt)); then
  [[ -r /dev/tty ]] || { echo "set-app-secret: --prompt needs a terminal" >&2; exit 2; }
  printf 'Value for %s (not shown): ' "$key" > /dev/tty
  IFS= read -rs value < /dev/tty
  printf '\n' > /dev/tty
else
  [[ -t 0 ]] && { echo "set-app-secret: pipe the value in, or use --prompt to type it unseen" >&2; exit 2; }
  value="$(cat)"
fi
[[ -n "$value" ]] || { echo "set-app-secret: the value is empty; nothing written" >&2; exit 1; }
[[ "$value" != *$'\n'* ]] || { echo "set-app-secret: the value spans several lines, which a .env file cannot hold" >&2; exit 1; }

work="$(umask 077 && mktemp -d)"
trap 'rm -rf "$work"' EXIT

# The editor sops runs on the decrypted copy: drop any KEY= line and append
# the new one. The value reaches it through the environment, never argv.
cat > "$work/edit" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
f="$1"
grep -v -e "^${SET_KEY}=" "$f" > "$f.new" || true
[[ ! -s "$f.new" || -z "$(tail -c1 "$f.new")" ]] || printf '\n' >> "$f.new"
printf '%s=%s\n' "$SET_KEY" "$SET_VALUE" >> "$f.new"
cat "$f.new" > "$f"
rm -f "$f.new"
EOF
chmod 700 "$work/edit"

if [[ -f "$file" ]]; then
  rc=0
  SET_KEY="$key" SET_VALUE="$value" EDITOR="$work/edit" \
    sops --input-type dotenv --output-type dotenv "$file" || rc=$?
  # 200: the file already held this exact value.
  if ((rc == 200)); then
    echo "set-app-secret: $key in $file already had that value; nothing changed"
    exit 0
  fi
  ((rc == 0)) || { echo "set-app-secret: sops failed ($rc); $file is unchanged" >&2; exit "$rc"; }
  echo "set-app-secret: $key set in $file"
else
  mkdir -p "$(dirname "$file")"
  printf '%s=%s\n' "$key" "$value" > "$work/plain"
  sops --encrypt --input-type dotenv --output-type dotenv \
    --filename-override "$file" "$work/plain" > "$work/enc"
  mv "$work/enc" "$file"
  echo "set-app-secret: created $file with $key"
fi
echo "set-app-secret: commit $file and push; the next deploy applies it."
