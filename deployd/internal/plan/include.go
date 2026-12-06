package plan

import (
	"regexp"
	"strings"
)

var includeLine = regexp.MustCompile(`^[ \t]*-[ \t]+apps/([^/\s]+)/docker-compose\.yml[ \t]*$`)

// IncludedApps returns the apps the root docker-compose.yml includes: each
// uncommented "- apps/<name>/docker-compose.yml" line, the rule
// render-caddy-routes.sh uses for enabled apps. An app whose line is removed
// or commented out is not included, and nothing per-app runs for it.
func IncludedApps(rootCompose []byte) map[string]bool {
	out := map[string]bool{}
	for _, l := range strings.Split(string(rootCompose), "\n") {
		if m := includeLine.FindStringSubmatch(strings.TrimRight(l, "\r")); m != nil {
			out[m[1]] = true
		}
	}
	return out
}

// Shared lists the services no per-app step may act on: Caddy and its
// one-shot initialiser belong to the whole stack, and several apps' compose
// files extend the caddy service (planka, cms-auth, orchestrator).
var Shared = map[string]bool{"caddy": true, "caddy-init": true}
