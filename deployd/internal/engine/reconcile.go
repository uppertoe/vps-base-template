package engine

import (
	"fmt"
	"strings"

	"github.com/uppertoe/vps-base-template/deployd/internal/journal"
)

// Reconcile reads an unfinished record against the host and brings the host
// to a safe state before a new run. It repairs routing (Caddy never left on
// a candidate when the service container can serve), removes candidates, and
// replays the idempotent bookkeeping that follows a switch (the hold). It
// never moves the /opt/deploy link and never touches data: the run that
// follows converges the containers to whatever the link points at.
//
// It returns ExitOK when the host is safe, and ExitAttention when it is not
// and a person must look; the record then stays current, and the next run
// tries again.
func (e *Engine) Reconcile() int {
	rec, err := e.J.Current()
	if err != nil {
		e.logf("cannot read the deploy journal: %v. Nothing has changed; a person must look at /var/lib/vps-deploy/journal.", err)
		return ExitAttention
	}
	var found []string
	if rec != nil {
		e.rec = rec
		e.plan = nil
		e.logf("deploy %s did not finish: it stopped at %s. Reconciling before anything else.", rec.ID, rec.State)
	}
	live, _ := e.W.Releases.LiveDir()
	if rec != nil {
		switch {
		case rec.Release == "" || !rec.Switched && live != rec.Release:
			found = append(found, fmt.Sprintf("the live release is still %s", liveName(live)))
		case live == rec.Release:
			found = append(found, fmt.Sprintf("%s points at the new release %s", e.C.Link, short(rec.NewHead)))
		default:
			found = append(found, fmt.Sprintf("%s points at %s", e.C.Link, liveName(live)))
		}
	}
	dials, err := e.W.Router.Dials()
	if err != nil {
		// Without Caddy's configuration nothing can be said about where
		// traffic goes. That matters only if a relay had moved it.
		moved := false
		if rec != nil {
			for _, x := range rec.Relays {
				if x.ToCandidate && !x.BackToService && !x.CandidateGone {
					moved = true
				}
			}
		}
		if moved {
			return e.attention(rec, found, "Caddy's configuration could not be read ("+err.Error()+"), and the interrupted deploy had moved traffic to a candidate")
		}
		e.logf("Caddy's configuration could not be read (%v); no relay had moved traffic, so the deploy goes on.", err)
		dials = nil
	}
	cands, err := e.W.Stack.Candidates()
	if err != nil {
		return e.attention(rec, found, "the candidate containers could not be listed: "+err.Error())
	}
	// Every candidate the host has, and every candidate Caddy routes to.
	names := map[string]string{} // candidate -> service
	for _, c := range cands {
		names[c.Name] = c.CandidateOf
	}
	for _, d := range dials {
		h, _, _ := strings.Cut(d, ":")
		if strings.HasSuffix(h, "-candidate") {
			names[h] = strings.TrimSuffix(h, "-candidate")
		}
	}
	if rec != nil {
		for _, svc := range rec.RelayNames() {
			if x := rec.Relays[svc]; x.Candidate != "" && !x.CandidateGone {
				names[x.Candidate] = svc
			}
		}
	}
	var blocked []string
	for _, cand := range sortedKeysS(names) {
		svc := names[cand]
		routed, port := false, ""
		for _, d := range dials {
			h, p, _ := strings.Cut(d, ":")
			if h == cand {
				routed, port = true, p
			}
		}
		if routed {
			c, ok, _ := e.W.Stack.ServiceContainer(svc)
			ready := ok && c.Running && e.W.Prober.Ready(svc, port, e.readinessFor(rec, svc)).Status == 200
			if !ready {
				// The candidate holds the traffic, so the service container
				// can be brought up again without anyone noticing: that is
				// the relay's second half, finished here.
				e.logf("Caddy sends %s to %s and the service container is not ready; bringing the service up again from %s.", svc, cand, e.C.Link)
				if err := e.W.Stack.Up(e.C.Link, UpOptions{Services: []string{svc}, NoDeps: true, ForceRecreate: true}); err == nil {
					if _, err := e.waitReadyAs("", svc, port, e.readinessFor(rec, svc)); err == nil {
						ready = true
					}
				}
			}
			if !ready {
				blocked = append(blocked, fmt.Sprintf("Caddy sends %s to %s, and the service container is not ready to take it back", svc, cand))
				continue
			}
			if err := e.W.Router.Retarget(cand, svc); err != nil {
				blocked = append(blocked, fmt.Sprintf("Caddy refused the move of %s back from %s: %v", svc, cand, err))
				continue
			}
			found = append(found, fmt.Sprintf("Caddy was sending %s to %s; the service container is ready, so Caddy sends it there again", svc, cand))
		}
		if _, exists, _ := e.W.Stack.Container(cand); exists {
			if err := e.W.Stack.Remove(cand, e.C.StopTimeout); err != nil {
				blocked = append(blocked, fmt.Sprintf("%s could not be removed: %v", cand, err))
				continue
			}
			found = append(found, fmt.Sprintf("%s was removed", cand))
		}
		if rec != nil {
			if x, ok := rec.Relays[svc]; ok {
				x.CandidateGone, x.ToCandidate = true, false
			}
		}
	}
	if len(blocked) > 0 {
		return e.attention(rec, found, strings.Join(blocked, "; "))
	}
	if rec == nil {
		if len(found) > 0 {
			e.logf("tidied without an unfinished record: %s.", strings.Join(found, "; "))
		}
		return ExitOK
	}
	// The bookkeeping that follows a switch is idempotent: replay it.
	if rec.Release != "" && live == rec.Release {
		// The run that follows finishes this one, so it plans against the
		// release this one started from (and applies the same rollback rule).
		// The link is the truth: a run killed between the switch and saving
		// it has switched too.
		if rec.State != journal.Commit {
			e.resume = rec
		}
		if rec.Action == "rollback" && shaRe.MatchString(rec.OldHead) {
			if err := e.W.Releases.Hold(rec.OldHead); err == nil && !rec.HoldDone {
				found = append(found, fmt.Sprintf("the hold on %s was recorded", short(rec.OldHead)))
			}
		}
	}
	summary := strings.Join(found, "; ")
	rec.Outcome = "interrupted at " + string(rec.State) + ": " + summary
	if err := e.J.Transition(rec, journal.Interrupted, summary); err != nil {
		e.logf("cannot close the unfinished record: %v", err)
		return ExitAttention
	}
	e.logf("reconciled %s: %s. The deploy that follows brings the containers to the release %s points at.", rec.ID, summary, e.C.Link)
	e.W.Host.Notify("Deploy interrupted and reconciled",
		fmt.Sprintf("Deploy %s stopped at %s without finishing. The next run found that %s. It then deploys as usual.", rec.ID, rec.State, summary),
		"default", "warning")
	e.rec = nil
	return ExitOK
}

func (e *Engine) attention(rec *journal.Record, found []string, why string) int {
	msg := fmt.Sprintf("A deploy cannot start, because %s. Nothing else has changed.", why)
	if len(found) > 0 {
		msg += " Found: " + strings.Join(found, "; ") + "."
	}
	e.logf("%s", msg)
	if rec != nil {
		rec.Outcome = msg
		if rec.State != journal.NeedsAttention {
			_ = e.J.Transition(rec, journal.NeedsAttention, msg)
		} else {
			_ = e.J.Save(rec)
		}
	}
	e.W.Host.Notify("Deploy needs attention", msg, "high", "warning")
	return ExitAttention
}

func (e *Engine) readinessFor(rec *journal.Record, svc string) string {
	if rec != nil {
		return e.readiness(svc)
	}
	return "/readyz"
}

func liveName(dir string) string {
	if dir == "" {
		return "not a release"
	}
	i := strings.LastIndex(dir, "/")
	return short(dir[i+1:])
}

func sortedKeysS(m map[string]string) []string {
	b := map[string]bool{}
	for k := range m {
		b[k] = true
	}
	return sortedKeys(b)
}
