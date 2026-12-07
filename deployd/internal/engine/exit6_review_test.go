package engine_test

import (
	"testing"

	"github.com/uppertoe/vps-base-template/deployd/internal/fake"
)

// The local probes fail (sites do not answer as declared), and the rollback is
// blocked because api's image change is undeclared: the deploy stays live and
// broken. This is not "a non-local check failed".
func TestReviewLocalFailureNoRollbackExitCode(t *testing.T) {
	r := newRig(t)
	r.h.S.Fail["probes:"+fake.Dir(B)] = true
	r.h.Save()
	code := r.run("auto")
	t.Logf("exit %d link %s hold %s notes %v", code, r.h.S.Link, r.h.S.Hold, r.h.S.Notifications)
	if code == 6 {
		t.Errorf("FINDING: local probes failed and nothing was rolled back, yet the exit is 6, which auto-deploy and the resume unit treat as success")
	}
	if code != 1 {
		t.Errorf("exit %d, want 1: a live deploy whose local probes failed must fail the run", code)
	}
}
