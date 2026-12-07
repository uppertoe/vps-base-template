package main

import (
	"crypto/hmac"
	"crypto/sha1" //nolint:gosec // TOTP (RFC 6238) is defined over HMAC-SHA1, as the gateway uses it.
	"encoding/base32"
	"encoding/binary"
	"fmt"
	"net/http"
	"net/url"
	"regexp"
	"strings"
	"time"
)

// seed makes the lab's people and records through the gateway's and the
// apps' own pages, as an owner and the people would on a server.
func seed(l *lab, setupCode string) (state, error) {
	st := state{Domain: l.domain, Port: l.port, SeededAt: time.Now().UTC()}

	fmt.Println("labctl: signing the gateway's administrator in, through a captured code")
	admin := l.newBrowser()
	if err := admin.signIn("drafts", "/drafts", adminEmail); err != nil {
		return st, fmt.Errorf("signing the administrator in: %w", err)
	}
	secret, err := setUpAuthenticator(admin, setupCode)
	if err != nil {
		return st, fmt.Errorf("setting up the administrator's authenticator: %w", err)
	}
	st.TOTPSecret = secret

	fmt.Println("labctl: giving the seeded identities their roles")
	gives := map[string][]string{
		"drafts": {
			"give|user|person|" + memberEmail + "|0",
			"give|admin|person|" + adminEmail + "|0",
		},
		"handbook": {
			"give|user|person|" + memberEmail + "|0",
			"give|user|person|" + adminEmail + "|0",
		},
		// The public app: every guest who signs in holds its User role.
		"noticeboard": {"give|user|guests||0"},
	}
	for _, app := range []string{"drafts", "handbook", "noticeboard"} {
		if err := giveRoles(admin, app, gives[app]); err != nil {
			return st, err
		}
	}
	st.Identities = []identity{
		{adminEmail, "the gateway's administrator (email code, then the authenticator below); Drafts: Administrator; Lab handbook: User"},
		{memberEmail, "Drafts: User; Lab handbook: User; Noticeboard: User, as a guest"},
		{outsiderEmail, "no role anywhere; Noticeboard: User, as a guest"},
	}

	fmt.Println("labctl: adding the synthetic records")
	member := l.newBrowser()
	if err := member.signIn("drafts", "/drafts", memberEmail); err != nil {
		return st, fmt.Errorf("signing the member in: %w", err)
	}
	if err := addDraft(member, "Synthetic draft kept by member@example.invalid (lab-member-draft)"); err != nil {
		return st, err
	}
	if err := addDraft(admin, "Synthetic draft kept by admin@example.invalid (lab-admin-draft)"); err != nil {
		return st, err
	}
	page, err := admin.get(l.url("drafts", "/drafts"))
	if err != nil {
		return st, err
	}
	m := regexp.MustCompile(`action="/drafts/(\d+)/delete"`).FindStringSubmatch(page.body)
	if page.status != http.StatusOK || m == nil {
		return st, fmt.Errorf("the administrator's drafts page answered %s with no draft", page)
	}
	st.AdminDraft = m[1]
	if r, err := member.post("noticeboard", "/notes", url.Values{"body": {"Synthetic notice from the security lab (lab-notice)"}}); err != nil || r.status != http.StatusSeeOther {
		return st, fmt.Errorf("adding a notice: %v %s", err, r)
	}
	return st, nil
}

func addDraft(b *browser, body string) error {
	r, err := b.post("drafts", "/drafts", url.Values{"body": {body}})
	if err != nil {
		return err
	}
	if r.status != http.StatusSeeOther {
		return fmt.Errorf("saving a draft answered %s: %.300s", r, r.body)
	}
	return nil
}

// giveRoles saves changes on an app's page of the gateway's admin pages,
// as an administrator does there.
func giveRoles(admin *browser, app string, changes []string) error {
	page, err := admin.get(admin.lab.url("auth", "/admin/apps/"+app))
	if err != nil {
		return err
	}
	csrf := hidden(page.body).Get("csrf")
	if page.status != http.StatusOK || csrf == "" {
		return fmt.Errorf("the gateway's page for %s answered %s with no form token", app, page)
	}
	form := url.Values{"csrf": {csrf}, "c": changes}
	auth := admin.lab.origin("auth")
	r, err := admin.do(http.MethodPost, admin.lab.url("auth", "/admin/apps/"+app+"/save"), form,
		map[string]string{"Origin": auth, "Sec-Fetch-Site": "same-origin"})
	if err != nil {
		return err
	}
	if r.status != http.StatusFound {
		return fmt.Errorf("saving the roles of %s answered %s: %.300s", app, r, r.body)
	}
	return nil
}

// setUpAuthenticator takes the signed-in administrator through the gateway's
// admin door, as the first administrator on a server does, and returns the
// authenticator's key. It follows setUpAuthenticator in the kit's
// cmd/kitgate/totp.go.
func setUpAuthenticator(admin *browser, setupCode string) (string, error) {
	authURL := admin.lab.url("auth", "")
	r, err := admin.get(authURL + "/admin/")
	if err != nil {
		return "", err
	}
	if !strings.HasPrefix(r.location, authURL+"/totp?rd=") {
		return "", fmt.Errorf("the admin pages answered %s, not the authenticator door", r)
	}
	door := r.location
	page, err := admin.get(door)
	if err != nil {
		return "", err
	}
	form := hidden(page.body)
	form.Set("code", setupCode)
	if r, err := admin.submit("/totp/setup", form); err != nil || r.status != http.StatusSeeOther {
		return "", fmt.Errorf("entering the setup code: %v %s", err, r)
	}
	page, err = admin.get(door)
	if err != nil {
		return "", err
	}
	m := regexp.MustCompile(`<p class="setup-key">([A-Z2-7 ]+)</p>`).FindStringSubmatch(page.body)
	if m == nil {
		return "", fmt.Errorf("the door shows no authenticator key (%s)", page)
	}
	secret := strings.ReplaceAll(m[1], " ", "")
	code, err := totpCode(secret, time.Now())
	if err != nil {
		return "", err
	}
	form = hidden(page.body)
	form.Set("code", code)
	if r, err := admin.submit("/totp/setup/confirm", form); err != nil || (r.status != http.StatusFound && r.status != http.StatusOK) {
		return "", fmt.Errorf("entering the first authenticator code: %v %s", err, r)
	}
	if r, err := admin.get(authURL + "/admin/"); err != nil || r.status != http.StatusOK {
		return "", fmt.Errorf("the admin pages after the authenticator was saved: %v %s", err, r)
	}
	return secret, nil
}

// totpCode is the six-digit RFC 6238 code for a base32 secret at t:
// HMAC-SHA1 over 30-second steps, as the gateway checks it.
func totpCode(secret string, t time.Time) (string, error) {
	secret = strings.ToUpper(strings.ReplaceAll(strings.TrimSpace(secret), " ", ""))
	if n := len(secret) % 8; n != 0 {
		secret += strings.Repeat("=", 8-n)
	}
	key, err := base32.StdEncoding.DecodeString(secret)
	if err != nil {
		return "", fmt.Errorf("the authenticator key is not base32: %w", err)
	}
	var msg [8]byte
	binary.BigEndian.PutUint64(msg[:], uint64(t.Unix()/30))
	mac := hmac.New(sha1.New, key)
	mac.Write(msg[:])
	sum := mac.Sum(nil)
	off := sum[len(sum)-1] & 0xf
	v := binary.BigEndian.Uint32(sum[off:off+4]) & 0x7fffffff
	return fmt.Sprintf("%06d", v%1_000_000), nil
}
