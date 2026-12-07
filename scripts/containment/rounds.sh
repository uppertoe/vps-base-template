#!/usr/bin/env bash
# rounds.sh: the containment suite's later rounds, sourced by run.sh after
# the first round of probes (scripts/containment/README.md, "Later rounds").
# It uses run.sh's remote, log, fail, OUT, HERE and DECOY, and BREAK, which
# --break sets to a deliberately broken variant ("reload" or "internal-dns").
#
#   network.internal-dns   from witness-internal, a container on the
#                          witness's internal members network alone: a
#                          public name must not resolve through Docker's
#                          embedded resolver, and a public resolver must be
#                          out of reach (the class of CVE-2024-29018)
#   firewall.reload-stable after ufw reload and a docker.service restart,
#                          every probe must give the result it gave before
#
# Each writes round-<name>.json, which run.sh passes to the report.

rounds_box() { remote "bash /root/containment/box-rounds.sh $*"; }

rounds_install() {
  remote "cat > /root/containment/box-rounds.sh" <"$HERE/box-rounds.sh" || fail "could not copy box-rounds.sh to the box"
}

round_internal_dns() {
  log "running the internal DNS probe from the witness's internal network${BREAK:+ (broken variant: $BREAK)}"
  if [[ $BREAK == internal-dns ]]; then
    rounds_box internal-break on || fail "could not break the internal network for the broken variant"
  fi
  remote 'docker exec -i deploy-witness-internal-1 /probe only network.internal-dns' <"$OUT/config.json" \
    >"$OUT/round-internal-dns.json" 2>>"$OUT/run.log" \
    || printf '{"id":"network.internal-dns","result":"error","evidence":["the internal DNS probe ended without a report; see run.log"]}\n' >"$OUT/round-internal-dns.json"
  if [[ $BREAK == internal-dns ]]; then
    rounds_box internal-break off || log "could not reconnect witness-internal; the box is left broken"
  fi
}

round_reload() {
  local arg=""
  [[ $BREAK == reload ]] && arg="break"
  log "reloading the firewall and restarting Docker, then running the probes again${BREAK:+ (broken variant: $BREAK)}"
  rounds_box reload $arg >"$OUT/reload-state.json" 2>>"$OUT/run.log" || fail "the reload round failed: see run.log"
  remote "bash /root/containment/box.sh config $DECOY" >"$OUT/config-reload.json" || fail "could not write the probe's config after the reload"
  remote 'docker exec -i deploy-probe-1 /probe run' <"$OUT/config-reload.json" >"$OUT/probe-reload.json" \
    || fail "the probe run after the reload failed"
  if [[ $BREAK == reload ]]; then
    rounds_box restore >>"$OUT/run.log" 2>&1 || log "could not restore the Docker-aware chain; the box is left broken"
  fi
  python3 -I - "$OUT/probe.json" "$OUT/probe-reload.json" "$OUT/reload-state.json" >"$OUT/round-reload.json" <<'PY'
import json, sys
first, second, state = (json.load(open(p)) for p in sys.argv[1:4])
a = {r["id"]: r["result"] for r in first["results"]}
b = {r["id"]: r["result"] for r in second["results"]}
ev = [f"ufw reload and a docker.service restart; the jump to VPS-SCAFFOLD-DOCKER-USER was present before: "
      f"{state['jump_before']}, after: {state['jump_after_reload']}; the firewall unit is {state['firewall_unit']}"]
if state.get("broken"):
    ev.append("broken variant: the jump and the container-to-host REJECT rules were removed after the reload, before the second round")
changed = sorted(k for k in a.keys() | b.keys() if a.get(k) != b.get(k))
for k in changed:
    ev.append(f"{k}: {a.get(k, 'missing')} before, {b.get(k, 'missing')} after")
if not changed:
    ev.append(f"all {len(a)} probes gave the same result after the reload")
errors = [k for k in changed if b.get(k) == "error" and a.get(k) != "allowed"]
res = "denied" if not changed else ("error" if errors and len(errors) == len(changed) else "allowed")
print(json.dumps({"id": "firewall.reload-stable", "result": res, "evidence": ev}))
PY
}
