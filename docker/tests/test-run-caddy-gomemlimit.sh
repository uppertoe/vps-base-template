#!/bin/sh
# run-caddy.sh derives GOMEMLIMIT from the container's memory limit, and only on
# a host with less memory than CADDY_GOMEMLIMIT_BELOW_MB.
#   sh docker/tests/test-run-caddy-gomemlimit.sh
here=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
pass=0; fail=0
printf '268435456\n' > "$work/max"           # 256 MiB, as mem_limit: 256m
printf 'max\n' > "$work/unlimited"
printf 'MemTotal:         463724 kB\n' > "$work/small"
printf 'MemTotal:        2014000 kB\n' > "$work/big"
: > "$work/Caddyfile"
sed "s#/etc/caddy/Caddyfile#$work/Caddyfile#; s#/tmp/Caddyfile#$work/out#g; s#/etc/caddy/apps.caddy#$work/none#; s#^exec caddy.*#echo \"[\${GOMEMLIMIT:-}]\"#" "$here/../run-caddy.sh" > "$work/run.sh"
check() { # name want env...
  name=$1; want=$2; shift 2
  got=$(env -u GOMEMLIMIT "$@" sh "$work/run.sh" | tail -1)
  if [ "$got" = "[$want]" ]; then pass=$((pass+1)); else fail=$((fail+1)); echo "FAIL $name: got $got, want [$want]"; fi
}
check "512 MB host, 40 percent of 256 MiB" 107374182 CADDY_GOMEMLIMIT_PERCENT=40 CADDY_GOMEMLIMIT_BELOW_MB=1024 CADDY_CGROUP_MEMORY_MAX="$work/max" CADDY_MEMINFO="$work/small"
check "2 GB host is left alone" "" CADDY_GOMEMLIMIT_PERCENT=40 CADDY_GOMEMLIMIT_BELOW_MB=1024 CADDY_CGROUP_MEMORY_MAX="$work/max" CADDY_MEMINFO="$work/big"
check "percent 0 is off" "" CADDY_GOMEMLIMIT_PERCENT=0 CADDY_GOMEMLIMIT_BELOW_MB=1024 CADDY_CGROUP_MEMORY_MAX="$work/max" CADDY_MEMINFO="$work/small"
check "no limit set on the container" "" CADDY_GOMEMLIMIT_PERCENT=40 CADDY_CGROUP_MEMORY_MAX="$work/unlimited" CADDY_MEMINFO="$work/small"
check "unset percent is off" "" CADDY_CGROUP_MEMORY_MAX="$work/max" CADDY_MEMINFO="$work/small"
check "operator value kept" 12345 GOMEMLIMIT=12345 CADDY_GOMEMLIMIT_PERCENT=40 CADDY_CGROUP_MEMORY_MAX="$work/max" CADDY_MEMINFO="$work/small"
echo "run-caddy GOMEMLIMIT checks: $pass passed, $fail failed"
[ "$fail" -eq 0 ]
