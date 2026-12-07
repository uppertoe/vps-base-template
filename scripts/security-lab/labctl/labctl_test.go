package main

import (
	"encoding/base32"
	"testing"
	"time"
)

// RFC 6238, appendix B: the SHA-1 secret "12345678901234567890" at
// 59 seconds gives 94287082, of which the six-digit code is the last six.
func TestTOTPCode(t *testing.T) {
	secret := base32.StdEncoding.EncodeToString([]byte("12345678901234567890"))
	got, err := totpCode(secret, time.Unix(59, 0))
	if err != nil {
		t.Fatal(err)
	}
	if got != "287082" {
		t.Errorf("totpCode at 59 s = %s, want 287082", got)
	}
	if _, err := totpCode("not base32!", time.Unix(59, 0)); err == nil {
		t.Error("a key that is not base32 was accepted")
	}
}

func TestHidden(t *testing.T) {
	v := hidden(`<form><input type="hidden" name="csrf" value="a&amp;b"><input type="hidden" name="rd" value="https://x/"></form>`)
	if v.Get("csrf") != "a&b" || v.Get("rd") != "https://x/" {
		t.Errorf("hidden = %v", v)
	}
}

func TestCodeSubject(t *testing.T) {
	if m := reCode.FindStringSubmatch("12345678 is your sign-in code"); m == nil || m[1] != "12345678" {
		t.Errorf("the code was not read from the subject: %v", m)
	}
	if reCode.MatchString("Your authenticator was set up") {
		t.Error("a subject without a code was read as one")
	}
}

func TestRefusedByGateway(t *testing.T) {
	l := &lab{domain: "lab.example.invalid", port: 8443}
	for _, c := range []struct {
		r    reply
		want bool
	}{
		{reply{status: 403}, true},
		{reply{status: 302, location: "https://auth.lab.example.invalid:8443/denied"}, true},
		{reply{status: 302, location: "https://drafts.lab.example.invalid:8443/"}, false},
		{reply{status: 200}, false},
	} {
		if got := l.refusedByGateway(c.r); got != c.want {
			t.Errorf("refusedByGateway(%v) = %v, want %v", c.r, got, c.want)
		}
	}
}
