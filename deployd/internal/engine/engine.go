// Package engine is the deploy state machine: plan, prepare, validate,
// activate, verify and commit, with every transition saved to the journal
// before the next step starts, and a reconcile pass that reads an unfinished
// record against the host before a new run begins (docs/19).
package engine

import (
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"regexp"
	"sort"
	"strings"
	"time"

	"github.com/uppertoe/vps-base-template/deployd/internal/journal"
	"github.com/uppertoe/vps-base-template/deployd/internal/plan"
)

// Exit codes. 75 (the heavy-operation lock timed out) belongs to the wrapper.
const (
	ExitOK        = 0
	ExitFailed    = 1
	ExitUsage     = 2
	ExitHeld      = 3
	ExitAttention = 4
)

// Config is the server's deploy settings (release.env), with test overrides.
type Config struct {
	ProbeRollback  bool
	MinFreeBytes   uint64
	MinFreeInodes  uint64
	MemoryReserve  int64
	VerifyExternal bool
	Link           string
	ReleasesDir    string
	ReadyTimeout   time.Duration
	StopTimeout    time.Duration
	// DrainOverride replaces each service's drain time when set (tests).
	DrainOverride time.Duration
	Out           io.Writer
}

// DefaultConfig is what a server gets without overrides.
func DefaultConfig(out io.Writer) Config {
	return Config{
		ProbeRollback: true, MinFreeBytes: 1 << 30, MinFreeInodes: 50000,
		MemoryReserve: 128 << 20, VerifyExternal: true,
		Link: "/opt/deploy", ReleasesDir: "/opt/deploy-releases",
		ReadyTimeout: 180 * time.Second, StopTimeout: 15 * time.Second, Out: out,
	}
}

// Options are the command-line choices of one run.
type Options struct {
	Action      string // deploy, auto or rollback
	AllowRewind bool
	PlanOnly    bool
}

// Engine runs one deploy.
type Engine struct {
	W World
	J *journal.Store
	C Config
	// CrashPoint, when set, is called after every durable step with its
	// name. The crash tests kill the process there; nothing else sets it.
	CrashPoint func(string)

	rec     *journal.Record
	resume  *journal.Record
	plan    *plan.Plan
	newProj *plan.Project
	oldProj *plan.Project
}

var (
	shaRe     = regexp.MustCompile(`^[0-9a-f]{40}$`)
	composeRe = regexp.MustCompile(`(?m)^[ \t]*(export[ \t]+)?(COMPOSE|DOCKER)_[A-Za-z0-9_.-]*[ \t]*[=:]`)
)

// errStop ends a run with a code and a message, after the record says so.
type errStop struct {
	code    int
	state   journal.State
	outcome string
}

func (e *errStop) Error() string { return e.outcome }

func stop(code int, state journal.State, format string, a ...any) error {
	return &errStop{code: code, state: state, outcome: fmt.Sprintf(format, a...)}
}

func (e *Engine) logf(format string, a ...any) {
	fmt.Fprintf(e.C.Out, "vps-deployd: "+format+"\n", a...)
}

func (e *Engine) crash(point string) {
	if e.CrashPoint != nil {
		e.CrashPoint(point)
	}
}

func (e *Engine) save(point string) error {
	if err := e.J.Save(e.rec); err != nil {
		return err
	}
	e.crash(point)
	return nil
}

func (e *Engine) to(s journal.State, note string) error {
	if err := e.J.Transition(e.rec, s, note); err != nil {
		return err
	}
	e.crash(string(s))
	return nil
}

// Run reconciles any unfinished record, then deploys.
func (e *Engine) Run(o Options) int {
	if present, held := e.W.Host.HeavyLockHeld(); present && !held {
		e.logf("the heavy-operation lock is not held. Run sudo vps-deploy, which takes it, rather than vps-deployd directly.")
		return ExitFailed
	}
	if code := e.Reconcile(); code != ExitOK {
		return code
	}
	if o.Action == "" {
		o.Action = "deploy"
	}
	rec, err := e.J.Begin(o.Action, o.AllowRewind)
	if err != nil {
		e.logf("cannot write the deploy journal: %v. Nothing has changed.", err)
		return ExitFailed
	}
	e.rec = rec
	e.crash("begun")
	e.logf("deploy %s started (%s).", rec.ID, o.Action)
	err = e.run(o)
	if err == nil {
		return ExitOK
	}
	var s *errStop
	if !errors.As(err, &s) {
		s = &errStop{code: ExitFailed, state: journal.Failed, outcome: err.Error()}
	}
	e.rec.Outcome, e.rec.ExitCode = s.outcome, s.code
	if s.outcome != "" {
		e.logf("%s", s.outcome)
	}
	if s.state == journal.NeedsAttention {
		if e.rec.State != journal.NeedsAttention {
			_ = e.J.Transition(e.rec, journal.NeedsAttention, s.outcome)
		} else {
			_ = e.J.Save(e.rec)
		}
	} else if !e.rec.State.Terminal() {
		_ = e.J.Transition(e.rec, s.state, s.outcome)
	}
	e.crash("ended:" + string(s.state))
	return s.code
}

func (e *Engine) run(o Options) error {
	if err := e.doPlan(o); err != nil {
		return err
	}
	if o.PlanOnly {
		return stop(ExitOK, journal.Skipped, "plan only: nothing has changed.")
	}
	if err := e.to(journal.Prepare, ""); err != nil {
		return err
	}
	if err := e.doPrepare(); err != nil {
		return err
	}
	if err := e.to(journal.Validate, ""); err != nil {
		return err
	}
	if err := e.doValidate(); err != nil {
		return err
	}
	if err := e.to(journal.Activate, ""); err != nil {
		return err
	}
	if err := e.doActivate(); err != nil {
		return err
	}
	if err := e.to(journal.Verify, ""); err != nil {
		return err
	}
	verr := e.doVerify()
	if verr != nil {
		return e.afterFailedVerify(verr)
	}
	if err := e.to(journal.Commit, ""); err != nil {
		return err
	}
	e.housekeeping()
	if err := e.J.Transition(e.rec, journal.Committed, "every configured check passed"); err != nil {
		return err
	}
	e.crash("committed")
	_ = e.J.Prune()
	e.logf("deploy %s committed: %s is live and every configured check passed.", e.rec.ID, short(e.rec.NewHead))
	return nil
}

// ---- plan ----------------------------------------------------------------

func (e *Engine) doPlan(o Options) error {
	r, w := e.rec, e.W
	var err error
	if r.OldHead, err = w.Releases.Current(); err != nil {
		return stop(ExitFailed, journal.Failed, "cannot read the live release: %v. Nothing has changed.", err)
	}
	if r.OldDir, err = w.Releases.LiveDir(); err != nil {
		return stop(ExitFailed, journal.Failed, "cannot read %s: %v. Nothing has changed.", e.C.Link, err)
	}
	r.OldScaffold = "none"
	if r.OldDir != "" {
		r.OldScaffold = w.Releases.Field(r.OldDir, "scaffold")
	}
	var dir string
	if o.Action == "rollback" {
		dir, err = w.Releases.Previous()
		if err != nil {
			return stop(ExitFailed, journal.Failed, "cannot read the release history: %v. Nothing has changed.", err)
		}
		if dir == "" {
			return stop(ExitFailed, journal.Failed, "there is no earlier release to roll back to. Nothing has changed.")
		}
		// A kept release is verified again: a signer may have been removed since.
		if err := w.Releases.Recheck(dir); err != nil {
			return stop(ExitFailed, journal.Failed, "the earlier release %s no longer verifies: %v. Nothing has changed.", dir, err)
		}
	} else {
		dir, err = w.Releases.Prepare()
		if err != nil {
			return stop(ExitFailed, journal.Failed, "vps-release could not prepare the release: %v. Nothing has changed.", err)
		}
	}
	if !regexp.MustCompile(`^` + regexp.QuoteMeta(e.C.ReleasesDir) + `/[0-9a-f]{40}$`).MatchString(dir) {
		return stop(ExitFailed, journal.Failed, "vps-release returned %q, which is not a release. Nothing has changed.", dir)
	}
	r.Release = dir
	r.NewHead = w.Releases.Field(dir, "commit")
	r.NewScaffold = w.Releases.Field(dir, "scaffold")
	if !shaRe.MatchString(r.NewHead) {
		return stop(ExitFailed, journal.Failed, "%s names no commit. Nothing has changed.", dir)
	}
	if o.Action == "auto" {
		if held, _ := w.Releases.Held(); held == r.NewHead {
			return stop(ExitHeld, journal.Skipped, "%s is held after a rollback; it is not deployed.", short(r.NewHead))
		}
	}
	r.BaseHead, r.BaseDir, r.BaseScaffold = r.OldHead, r.OldDir, r.OldScaffold
	if x := e.resume; x != nil && o.Action != "rollback" && x.NewHead == r.NewHead && x.OldHead != r.NewHead {
		r.BaseHead, r.BaseDir, r.BaseScaffold, r.ResumedFrom = x.OldHead, x.OldDir, x.OldScaffold, x.ID
		if r.BaseDir != "" && w.Releases.Field(r.BaseDir, "commit") != r.BaseHead {
			r.BaseDir = r.OldDir // the earlier release has been pruned
		}
		e.logf("this run finishes the interrupted deploy %s, so the plan compares %s with %s.", x.ID, short(r.NewHead), short(r.BaseHead))
	} else if o.Action != "rollback" && r.NewHead == r.OldHead {
		e.logf("%s is already deployed; its containers are brought up again.", short(r.NewHead))
	}
	// Compose reads COMPOSE_* and DOCKER_* from the project's .env, and would
	// merge an override file silently: both are refused, as in the shell.
	if b, err := w.Releases.ReadFile(dir, ".env"); err == nil && composeRe.Match(b) {
		return stop(ExitFailed, journal.Failed, ".env sets a COMPOSE_* or DOCKER_* variable; compose behaviour must come from the tracked compose files. Nothing has changed.")
	}
	for _, f := range []string{"docker-compose.override.yml", "docker-compose.override.yaml", "compose.override.yml", "compose.override.yaml"} {
		if _, err := w.Releases.ReadFile(dir, f); err == nil {
			return stop(ExitFailed, journal.Failed, "%s is in the release, and compose would merge it. Nothing has changed.", f)
		}
	}
	if err := e.rewindGuard(o); err != nil {
		return err
	}
	if err := e.loadProjects(); err != nil {
		return err
	}
	var changed []string
	if shaRe.MatchString(r.BaseHead) {
		changed = w.Releases.ChangedPaths(r.BaseHead, r.NewHead)
	}
	nets, err := w.Stack.ChangedNetworks(dir)
	if err != nil {
		return stop(ExitFailed, journal.Failed, "cannot compare the networks with the live ones: %v. Nothing has changed.", err)
	}
	in := plan.Inputs{
		From: r.BaseHead, To: r.NewHead, FromScaffold: r.BaseScaffold, ToScaffold: r.NewScaffold,
		FirstSwitch: r.BaseHead == "none" || r.BaseDir == "", ChangedPaths: changed, ChangedNetworks: nets,
		NewRoutes: e.routeRows(dir),
	}
	if r.BaseDir != "" {
		in.OldRoutes = e.routeRows(r.BaseDir)
	}
	e.plan = plan.Build(e.oldProj, e.newProj, in)
	e.liveDrift()
	fmt.Fprint(e.C.Out, e.plan.Text())
	if err := e.storePlan(); err != nil {
		return err
	}
	if len(e.plan.Refusals) > 0 {
		return stop(ExitFailed, journal.Failed, "the plan cannot be activated: %s. Nothing has changed.", strings.Join(e.plan.Refusals, "; "))
	}
	fp, err := e.fingerprint()
	if err != nil {
		return stop(ExitFailed, journal.Failed, "cannot fingerprint the release: %v. Nothing has changed.", err)
	}
	r.Fingerprint = fp
	return e.save("planned")
}

// liveDrift catches a blue/green service whose running container is not the
// image the release names, although the two releases agree: a run that was
// interrupted after the link switch but before the relay recreated it. The
// service is relayed again, rather than recreated in place by the compose up.
func (e *Engine) liveDrift() {
	for i := range e.plan.Services {
		c := &e.plan.Services[i]
		s := e.newProj.Services[c.Name]
		if c.Strategy != plan.Unchanged || s == nil || s.Labels[plan.LabelStrategy] != plan.BlueGreen {
			continue
		}
		ctr, found, err := e.W.Stack.ServiceContainer(c.Name)
		if err != nil || !found || ctr.Image == s.Image {
			continue
		}
		c.Change, c.Strategy = "drift", plan.BlueGreen
		c.Reason = "its running container is " + ctr.Image + ", not the release's image"
		c.Image = &plan.Delta{From: ctr.Image, To: s.Image}
		e.plan.ImagesMoved = true
		if c.Readiness == "" {
			c.Readiness = s.Labels[plan.LabelReadiness]
		}
		if c.Readiness == "" {
			c.Readiness = "/readyz"
		}
		if c.Drain == 0 {
			c.Drain = plan.DefaultDrain
		}
		e.logf("%s: %s; it is relayed again.", c.Name, c.Reason)
	}
}

func (e *Engine) storePlan() error {
	b, err := json.Marshal(e.plan)
	if err != nil {
		return err
	}
	e.rec.Plan = b
	return nil
}

func (e *Engine) loadPlan() *plan.Plan {
	if e.plan == nil && len(e.rec.Plan) > 0 {
		var p plan.Plan
		if json.Unmarshal(e.rec.Plan, &p) == nil {
			e.plan = &p
		}
	}
	return e.plan
}

func (e *Engine) loadProjects() error {
	r := e.rec
	b, err := e.W.Stack.Config(r.Release)
	if err != nil {
		return stop(ExitFailed, journal.Failed, "docker compose config failed for the new release: %v. Nothing has changed.", err)
	}
	if e.newProj, err = plan.Parse(b, r.Release+"\x00"+e.C.Link); err != nil {
		return stop(ExitFailed, journal.Failed, "%v. Nothing has changed.", err)
	}
	e.oldProj = nil
	if r.BaseDir != "" {
		b, err := e.W.Stack.Config(r.BaseDir)
		if err != nil {
			return stop(ExitFailed, journal.Failed, "docker compose config failed for the live release: %v. Nothing has changed.", err)
		}
		if e.oldProj, err = plan.Parse(b, r.BaseDir+"\x00"+e.C.Link); err != nil {
			return stop(ExitFailed, journal.Failed, "%v. Nothing has changed.", err)
		}
	}
	return nil
}

// fingerprint covers what the plan was computed from: the release's own
// record and manifest (every file, rendered secrets included), the resolved
// configuration of both releases, and where the live link points.
func (e *Engine) fingerprint() (string, error) {
	r := e.rec
	h := sha256.New()
	fp, err := e.W.Releases.Fingerprint(r.Release)
	if err != nil {
		return "", err
	}
	fmt.Fprintf(h, "release %s %s\n", r.Release, fp)
	fmt.Fprintf(h, "config %s\n", e.newProj.Digest)
	fmt.Fprintf(h, "live %s base %s\n", r.OldDir, r.BaseDir)
	if e.oldProj != nil {
		ofp, err := e.W.Releases.Fingerprint(r.BaseDir)
		if err != nil {
			return "", err
		}
		fmt.Fprintf(h, "live-release %s live-config %s\n", ofp, e.oldProj.Digest)
	}
	return fmt.Sprintf("%x", h.Sum(nil)), nil
}

func (e *Engine) rewindGuard(o Options) error {
	r := e.rec
	last := e.W.Releases.LastDeployed()
	if !shaRe.MatchString(last) || last == r.NewHead {
		return nil
	}
	if e.W.Releases.IsAncestor(last, r.NewHead) {
		return nil
	}
	if o.Action == "rollback" || o.AllowRewind {
		e.logf("%s does not descend from the last deployed commit %s; proceeding (%s, allow-rewind=%v).", short(r.NewHead), short(last), o.Action, o.AllowRewind)
		return nil
	}
	return stop(ExitFailed, journal.Failed, "%s is not a descendant of the last deployed commit %s, and a rewind to an older commit is refused. An administrator can run sudo vps-deploy --allow-rewind on purpose. Nothing has changed.", short(r.NewHead), short(last))
}

// ---- prepare -------------------------------------------------------------

func (e *Engine) doPrepare() error {
	if err := e.admission("before the image pull"); err != nil {
		return err
	}
	r := e.rec
	if err := e.W.Stack.Pull(r.Release); err != nil {
		return stop(ExitFailed, journal.Failed, "the image pull failed: %v. The running release is unchanged.", err)
	}
	ids, err := e.imageIDs()
	if err != nil {
		return stop(ExitFailed, journal.Failed, "cannot read the pulled images: %v. The running release is unchanged.", err)
	}
	r.Images = ids
	return e.save("pulled")
}

func (e *Engine) imageIDs() (map[string]string, error) {
	refs, err := e.W.Stack.Images(e.rec.Release)
	if err != nil {
		return nil, err
	}
	return e.W.Stack.ImageIDs(refs)
}

// admission refuses to go on when the disk is too full for the pull, the
// new containers' first writes and the migrations they may run.
func (e *Engine) admission(when string) error {
	root, err := e.W.Stack.DockerRoot()
	if err != nil || root == "" {
		root = "/var/lib/docker"
	}
	seen := map[string]bool{}
	for _, p := range []string{root, e.C.ReleasesDir, "/var/lib/vps-deploy"} {
		if seen[p] {
			continue
		}
		seen[p] = true
		free, inodes, err := e.W.Host.Disk(p)
		if err != nil {
			continue // a path that does not exist here has nothing to fill
		}
		if free < e.C.MinFreeBytes {
			return stop(ExitFailed, journal.Failed,
				"%s has %d MB free %s, and a deploy needs at least %d MB. The running release is unchanged. Free space (sudo docker image prune -a removes images no container uses), then deploy again.",
				p, free>>20, when, e.C.MinFreeBytes>>20)
		}
		if inodes < e.C.MinFreeInodes {
			return stop(ExitFailed, journal.Failed,
				"%s has %d free inodes %s, and a deploy needs at least %d. The running release is unchanged. Remove unneeded files there, then deploy again.",
				p, inodes, when, e.C.MinFreeInodes)
		}
	}
	return nil
}

// ---- validate ------------------------------------------------------------

func (e *Engine) doValidate() error {
	r := e.rec
	// Read everything again from the host and compare with the plan.
	if err := e.loadProjects(); err != nil {
		return err
	}
	fp, err := e.fingerprint()
	if err != nil || fp != r.Fingerprint {
		return stop(ExitFailed, journal.Failed, "the release, its settings or the live release changed after the plan, so the plan no longer describes what would be activated. Nothing has changed; deploy again to plan afresh.")
	}
	ids, err := e.imageIDs()
	if err != nil || !sameMap(ids, r.Images) {
		return stop(ExitFailed, journal.Failed, "the images changed after they were pulled, so the plan no longer describes what would be activated. Nothing has changed; deploy again.")
	}
	p := e.loadPlan()
	// Memory headroom for each candidate. Without room for two copies, the
	// service is brought up stop-first, and the alert says so.
	for i := range p.Services {
		c := &p.Services[i]
		if c.Strategy != plan.BlueGreen {
			continue
		}
		need, avail, ok := e.headroom(c.Name)
		if ok {
			continue
		}
		c.Strategy = plan.StopFirst
		c.Reason = fmt.Sprintf("only %d MiB of memory is available, and a second copy needs about %d MiB with the %d MiB reserve kept free", avail>>20, need>>20, e.C.MemoryReserve>>20)
		e.logf("%s will be brought up stop-first: %s.", c.Name, c.Reason)
		e.W.Host.Notify("Deploy: "+c.Name+" brought up stop-first",
			fmt.Sprintf("The deploy of %s brings %s up stop-first rather than blue/green, because %s. %s will be unavailable while its new container starts.", short(r.NewHead), c.Name, c.Reason, c.Name),
			"default", "warning")
	}
	if err := e.storePlan(); err != nil {
		return err
	}
	return e.save("validated")
}

// headroom estimates the memory a candidate needs: half again what the live
// container uses now, at least 32 MiB, at most its limit.
func (e *Engine) headroom(service string) (need, avail int64, ok bool) {
	avail, err := e.W.Host.MemAvailable()
	if err != nil {
		return 0, 0, false
	}
	need = 32 << 20
	if c, found, _ := e.W.Stack.ServiceContainer(service); found {
		if used, err := e.W.Stack.MemoryUsage(c.Name); err == nil && used*3/2 > need {
			need = used * 3 / 2
		}
	}
	if s := e.newProj.Services[service]; s != nil {
		var limit int64
		if _, err := fmt.Sscanf(s.MemLimit, "%d", &limit); err == nil && limit > 0 && need > limit {
			need = limit
		}
	}
	return need, avail, avail >= need+e.C.MemoryReserve
}

// ---- activate ------------------------------------------------------------

func (e *Engine) doActivate() error {
	r, w, p := e.rec, e.W, e.loadPlan()
	if live, err := w.Releases.LiveDir(); err != nil || live != r.OldDir {
		return stop(ExitFailed, journal.Failed, "%s moved after the plan (now %q). Nothing has changed; deploy again.", e.C.Link, live)
	}
	if err := e.admission("before the new containers start"); err != nil {
		return err
	}
	bg := p.ByStrategy(plan.BlueGreen)
	// Phase A: each blue/green service gets a candidate from the new
	// release, readiness, the switch and a check through Caddy, before
	// anything else changes. A failure here leaves the host as it was.
	for _, svc := range bg {
		if err := e.relayStart(svc); err != nil {
			e.abandonRelays(bg)
			if hErr := w.Releases.Hold(r.NewHead); hErr == nil {
				r.HoldDone = true
			}
			msg := fmt.Sprintf("The new version of %s did not pass its checks before taking traffic: %v. The running version keeps serving, and nothing else has changed. Automatic deploys skip %s until a new commit reaches the branch; sudo vps-release unhold lets them try it again.", svc, err, short(r.NewHead))
			w.Host.Notify("Deploy stopped: "+svc+" candidate failed", msg, "high", "warning")
			return stop(ExitFailed, journal.Failed, "%s", msg)
		}
	}
	if err := w.Releases.Switch(r.Release); err != nil {
		e.abandonRelays(bg)
		return stop(ExitFailed, journal.Failed, "vps-release could not switch %s: %v. The running release is unchanged.", e.C.Link, err)
	}
	// From here until each relay's service is recreated, a failure moves
	// Caddy back to the old containers, which are still running.
	ok := false
	defer func() {
		if !ok {
			e.abandonRelays(bg)
		}
	}()
	r.Switched = true
	if err := e.save("switched"); err != nil {
		return err
	}
	if err := e.holdBookkeeping(); err != nil {
		return err
	}
	if err := w.Host.RunHooks(e.C.Link); err != nil {
		return stop(ExitFailed, journal.Failed, "an app deploy hook failed: %v. %s points at %s.", err, e.C.Link, short(r.NewHead))
	}
	r.HooksRun = true
	if err := e.save("hooks"); err != nil {
		return err
	}
	if err := e.bringUp(p, bg); err != nil {
		return err
	}
	r.StackUp = true
	if err := e.save("stack-up"); err != nil {
		return err
	}
	if err := w.Releases.RecordDeployed(r.NewHead); err != nil {
		return stop(ExitFailed, journal.Failed, "cannot record the deployed commit: %v", err)
	}
	r.Recorded = true
	ok = true
	return e.save("recorded")
}

func (e *Engine) holdBookkeeping() error {
	r := e.rec
	var err error
	if r.Action == "rollback" {
		if shaRe.MatchString(r.OldHead) {
			err = e.W.Releases.Hold(r.OldHead)
		}
	} else {
		err = e.W.Releases.Unhold()
	}
	if err != nil {
		e.logf("the hold could not be updated: %v", err)
	}
	r.HoldDone = true
	return e.save("hold")
}

// bringUp: services on changed networks, the blue/green relays' second
// half, the stack, then the services whose mounted files changed.
func (e *Engine) bringUp(p *plan.Plan, bg []string) error {
	w, link := e.W, e.C.Link
	var netSvcs, mountSvcs []string
	for _, c := range p.Services {
		if c.OnChangedNetwork {
			netSvcs = append(netSvcs, c.Name)
		}
		if len(c.MountedFiles) > 0 && c.Strategy != plan.BlueGreen {
			mountSvcs = append(mountSvcs, c.Name)
		}
	}
	if len(netSvcs) > 0 {
		e.logf("recreating services on networks whose definition changed: %s", strings.Join(netSvcs, " "))
		if err := w.Stack.Up(link, UpOptions{Services: netSvcs, ForceRecreate: true}); err != nil {
			return stop(ExitFailed, journal.Failed, "compose up failed for the services on changed networks: %v", err)
		}
	}
	for _, svc := range bg {
		if err := e.relayFinish(svc); err != nil {
			return err
		}
	}
	if p.FirstSwitch {
		if err := w.Stack.Up(link, UpOptions{ForceRecreate: true}); err != nil {
			return stop(ExitFailed, journal.Failed, "compose up failed: %v", err)
		}
	} else if err := w.Stack.Up(link, UpOptions{}); err != nil {
		return stop(ExitFailed, journal.Failed, "compose up failed: %v", err)
	}
	if len(mountSvcs) > 0 {
		e.logf("recreating services whose mounted files changed: %s", strings.Join(mountSvcs, " "))
		if err := w.Stack.Up(link, UpOptions{Services: mountSvcs, ForceRecreate: true}); err != nil {
			return stop(ExitFailed, journal.Failed, "compose up failed for the services whose mounted files changed: %v", err)
		}
	}
	return nil
}

// ---- verify --------------------------------------------------------------

type layerFailure struct{ layers []string }

func (l *layerFailure) Error() string { return strings.Join(l.layers, "; ") }

func (e *Engine) doVerify() error {
	r := e.rec
	res := map[string]string{}
	var failed []string
	record := func(layer, result string, ok bool) {
		res[layer] = result
		if !ok {
			failed = append(failed, layer+": "+result)
		}
		e.logf("verify %s: %s", layer, result)
	}
	// 1. The local probes (vps-deploy-probes).
	if hosts, err := e.W.Prober.LocalProbes(e.C.Link); err != nil || len(hosts) > 0 {
		if len(hosts) == 0 {
			hosts = []string{fmt.Sprint(err)}
		}
		record("local", "failed for "+strings.Join(hosts, ", "), false)
	} else {
		record("local", "passed", true)
	}
	// 2. The release each blue/green service now serves through Caddy.
	sites := e.sites(r.Release)
	relNotes, relOK := []string{}, true
	for _, svc := range r.RelayNames() {
		x := r.Relays[svc]
		if x.Abandoned || x.NewRelease == "" {
			continue
		}
		for _, host := range e.hostsFor(svc) {
			pr := e.W.Prober.ThroughCaddy(host, e.releasePath(svc), nil)
			if pr.Release != x.NewRelease {
				relOK = false
				relNotes = append(relNotes, fmt.Sprintf("%s answered X-Release %q, expected %q", host, pr.Release, x.NewRelease))
			} else {
				relNotes = append(relNotes, fmt.Sprintf("%s serves %s", host, x.NewRelease))
			}
		}
	}
	if len(relNotes) == 0 {
		record("release", "no blue/green service changed", true)
	} else {
		record("release", strings.Join(relNotes, "; "), relOK)
	}
	// 3. External HTTPS through the public name.
	if !e.C.VerifyExternal {
		record("external", "not configured (DEPLOY_VERIFY_EXTERNAL=0)", true)
	} else {
		var notes []string
		ok := true
		for _, s := range sites {
			pr, inDNS := e.W.Prober.External(s.host, "/")
			switch {
			case !inDNS:
				notes = append(notes, s.host+" is not in public DNS (skipped)")
			case pr.Err != nil || pr.Status == 0 || pr.Status >= 500:
				ok = false
				notes = append(notes, fmt.Sprintf("%s: %s", s.host, describe(pr)))
			default:
				notes = append(notes, fmt.Sprintf("%s %d", s.host, pr.Status))
			}
		}
		if len(notes) == 0 {
			notes = []string{"no sites"}
		}
		record("external", strings.Join(notes, "; "), ok)
	}
	// 4. The authenticated smoke test, when a synthetic identity is set up.
	input, _ := json.Marshal(map[string]any{"commit": r.NewHead, "release": r.Release, "deploy": r.ID, "services": e.relayReleases()})
	if configured, err := e.W.Prober.Smoke(input); !configured {
		record("smoke", "not configured", true)
	} else if err != nil {
		record("smoke", "failed: "+err.Error(), false)
	} else {
		record("smoke", "passed", true)
	}
	// 5. Negative access: forged identity on a gated site, and no route to a
	// candidate by its own name.
	var neg []string
	negOK := true
	forged := map[string]string{"Remote-User": "forged", "Remote-Email": "forged@example.invalid", "Remote-Groups": "admins"}
	for _, s := range sites {
		if !s.gated {
			continue
		}
		pr := e.W.Prober.ThroughCaddy(s.host, "/vps-deployd-negative-"+r.ID[len(r.ID)-8:], forged)
		if pr.Status != 302 {
			negOK = false
			neg = append(neg, fmt.Sprintf("%s with forged identity headers answered %s, expected 302 to sign-in", s.host, describe(pr)))
		}
	}
	for _, svc := range r.RelayNames() {
		pr := e.W.Prober.ThroughCaddy(svc+"-candidate", "/", nil)
		if pr.Status >= 200 && pr.Status < 400 {
			negOK = false
			neg = append(neg, fmt.Sprintf("the candidate name %s-candidate answered %d through Caddy", svc, pr.Status))
		}
	}
	if len(neg) == 0 {
		neg = []string{"forged identity refused and no candidate routable"}
	}
	record("negative", strings.Join(neg, "; "), negOK)
	r.Verifying = res
	if err := e.save("verified"); err != nil {
		return err
	}
	if len(failed) > 0 {
		return &layerFailure{layers: failed}
	}
	return nil
}

func describe(p Probe) string {
	if p.Err != nil {
		return p.Err.Error()
	}
	if p.Status == 0 {
		return "no answer"
	}
	return fmt.Sprint(p.Status)
}

func (e *Engine) relayReleases() map[string]string {
	out := map[string]string{}
	for n, x := range e.rec.Relays {
		if x.NewRelease != "" && !x.Abandoned {
			out[n] = x.NewRelease
		}
	}
	return out
}

// afterFailedVerify applies the shell's automatic-rollback rule (docs/15).
func (e *Engine) afterFailedVerify(verr error) error {
	r, w, p := e.rec, e.W, e.loadPlan()
	why := verr.Error()
	var outcome, prev string
	if r.Action != "rollback" {
		prev, _ = w.Releases.Previous()
	}
	switch {
	case r.Action == "rollback":
		outcome = "The release is live and has not been rolled back again, because this deploy was itself a rollback."
	case !e.C.ProbeRollback:
		outcome = "The deploy is live and has not been rolled back, because automatic rollback is switched off on this server (deploy_probe_rollback: false). An administrator can roll back by hand with sudo vps-deploy --rollback, or fix forward."
	case r.NewHead == r.BaseHead:
		outcome = "The deploy is live and has not been rolled back, because this run redeployed the commit that was already live, so the cause is not a change it made."
	case prev == "":
		outcome = "The deploy is live and has not been rolled back, because there is no earlier release to roll back to."
	case len(p.HooksChanged) > 0:
		outcome = fmt.Sprintf("The deploy is live and has not been rolled back, because it changed an app deploy hook (%s), which may have migrated data into a form the previous release cannot read. Check the app before choosing between sudo vps-deploy --rollback and a fix forward.", strings.Join(p.HooksChanged, " "))
	case p.ImagesMoved:
		outcome = "The deploy is live and has not been rolled back, because it changed an image, and an app may have migrated its data as it started, into a form the previous release cannot read. Check the app before choosing between sudo vps-deploy --rollback and a fix forward."
	}
	if outcome == "" {
		if err := w.Releases.Recheck(prev); err != nil {
			outcome = fmt.Sprintf("The deploy is live and has not been rolled back, because the previous release %s no longer verifies against the root-owned trust stores.", short(w.Releases.Field(prev, "commit")))
		}
	}
	if outcome != "" {
		w.Host.Notify("Deploy checks failed", fmt.Sprintf("After the containers came up, these checks failed: %s.\n\n%s", why, outcome), "high", "warning")
		e.housekeeping()
		return stop(ExitFailed, journal.Failed, "verification failed (%s). %s", why, outcome)
	}
	prevHead := w.Releases.Field(prev, "commit")
	e.logf("verification failed and the deploy changed no image or hook; rolling back to the previous release %s.", short(prevHead))
	if err := w.Releases.Switch(prev); err != nil {
		w.Host.Notify("Deploy checks failed and the rollback did not start", fmt.Sprintf("These checks failed: %s.\n\nvps-deployd could not switch %s back to %s, so %s is still live. An administrator can try sudo vps-deploy --rollback, or fix forward.", why, e.C.Link, short(prevHead), short(r.NewHead)), "high", "warning")
		return stop(ExitFailed, journal.Failed, "the switch back to %s failed; %s is still live.", short(prevHead), short(r.NewHead))
	}
	_ = e.J.Note(r, "rollback-switched", prev)
	e.crash("rollback-switched")
	holdNote := ""
	if err := w.Releases.Hold(r.NewHead); err != nil {
		holdNote = fmt.Sprintf(" The hold could not be recorded, so auto-deploy may try %s again.", short(r.NewHead))
	}
	if err := w.Stack.Up(e.C.Link, UpOptions{}); err != nil {
		w.Host.Notify("Deploy checks failed and the rollback did not come up", fmt.Sprintf("These checks failed: %s.\n\n%s changed no image and no app deploy hook, so vps-deployd switched %s back to %s, but compose up did not bring that release up. Check the stack with sudo docker ps -a. Automatic deploys skip %s until a new commit reaches the branch; sudo vps-release unhold lets them deploy it again.", why, short(r.NewHead), e.C.Link, short(prevHead), short(r.NewHead)), "high", "warning")
		return stop(ExitAttention, journal.NeedsAttention, "the rollback to %s did not come up.", short(prevHead))
	}
	// The services whose mounted files differ between the two releases are
	// recreated, as a forward deploy would.
	if svcs := e.mountedChanged(r.NewHead, prevHead, r.NewScaffold, w.Releases.Field(prev, "scaffold")); len(svcs) > 0 {
		_ = w.Stack.Up(e.C.Link, UpOptions{Services: svcs, ForceRecreate: true})
	}
	_ = w.Releases.RecordDeployed(prevHead)
	result := fmt.Sprintf("The previous release %s is live again and its probes passed.", short(prevHead))
	if hosts, err := w.Prober.LocalProbes(e.C.Link); err != nil || len(hosts) > 0 {
		result = fmt.Sprintf("The previous release %s is live again, but its probes failed as well, so the cause is probably outside the two commits (Caddy, DNS or the host); the deploy log has each answer.", short(prevHead))
	}
	w.Host.Notify("Deploy checks failed: rolled back to "+short(prevHead), fmt.Sprintf("After the containers came up, these checks failed: %s.\n\n%s changed no image and no app deploy hook, so vps-deployd switched %s back to %s and brought it up again. %s\n\nAutomatic deploys skip %s until a new commit reaches the branch. To deploy %s again without a new commit, once the cause is fixed outside the repo, run sudo vps-release unhold.%s", why, short(r.NewHead), e.C.Link, short(prevHead), result, short(r.NewHead), short(r.NewHead), holdNote), "high", "warning")
	r.NewScaffold = w.Releases.Field(prev, "scaffold")
	e.housekeeping()
	return stop(ExitFailed, journal.RolledBack, "the checks failed and the previous release %s is live again.", short(prevHead))
}

func (e *Engine) mountedChanged(from, to, fromScaffold, toScaffold string) []string {
	b, err := e.W.Stack.Config(e.C.Link)
	if err != nil {
		return nil
	}
	dir, _ := e.W.Releases.LiveDir()
	proj, err := plan.Parse(b, dir+"\x00"+e.C.Link)
	if err != nil {
		return nil
	}
	p := plan.Build(proj, proj, plan.Inputs{From: from, To: to, FromScaffold: fromScaffold, ToScaffold: toScaffold, ChangedPaths: e.W.Releases.ChangedPaths(from, to)})
	var out []string
	for _, c := range p.Services {
		if len(c.MountedFiles) > 0 {
			out = append(out, c.Name)
		}
	}
	return out
}

// ---- commit --------------------------------------------------------------

func (e *Engine) housekeeping() {
	r, w := e.rec, e.W
	// Superseded images are pruned only after the checks, so a rollback
	// above still found the previous release's images on the host.
	if err := w.Stack.PruneImages(); err != nil {
		e.logf("the image prune failed (disk, not availability): %v", err)
	}
	if err := w.Releases.Prune(); err != nil {
		e.logf("the release prune failed: %v", err)
	}
	if r.Action == "rollback" && r.State != journal.Failed {
		w.Host.Notify("Rolled back to "+short(r.NewHead), fmt.Sprintf("vps-deploy --rollback switched %s from %s to %s and redeployed it. Auto-deploy skips %s until a new commit reaches the branch.", e.C.Link, short(r.OldHead), short(r.NewHead), short(r.OldHead)), "high", "warning")
	}
	if r.OldScaffold != r.NewScaffold {
		if title, body := w.Host.HostPlayNotice(r.OldScaffold, r.NewScaffold); title != "" {
			w.Host.Notify(title, body, "default", "package")
		}
	}
}

// ---- helpers -------------------------------------------------------------

func short(s string) string {
	if len(s) > 7 {
		return s[:7]
	}
	if s == "" {
		return "none"
	}
	return s
}

func sameMap(a, b map[string]string) bool {
	if len(a) != len(b) {
		return false
	}
	for k, v := range a {
		if b[k] != v {
			return false
		}
	}
	return true
}

func sortedKeys(m map[string]bool) []string {
	var out []string
	for k := range m {
		out = append(out, k)
	}
	sort.Strings(out)
	return out
}
