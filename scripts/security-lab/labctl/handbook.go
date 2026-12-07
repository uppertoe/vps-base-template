package main

// Checks for the owner's reviewer handbook (backbar-dev/examples,
// docs/regression-handbook), mapped in the regression-mining register as
// HB-009, HB-011, HB-012 and HB-026. Each runs against the lab from this
// computer, through Caddy, and each has a negative control that lab.sh
// applies to a scratch copy of the lab's own configuration.

import (
	"fmt"
	"io"
	"math/rand"
	"net/http"
	"net/url"
	"regexp"
	"strings"
	"sync"
)

// --- HB-009: proxy connection isolation ------------------------------------

// isoTarget is one request whose answer must carry its own marker.
type isoTarget struct {
	who, sub, path string
	ok             func(r reply) bool
}

// isolation sends n requests, spread over concurrent workers that share
// each caller's connections, to the gateway and both apps as the member and
// the administrator, and returns the number whose answer did not come from
// the intended service for the intended person.
func isolation(l *lab, n, workers int) (int, error) {
	member, admin := l.newBrowser(), l.newBrowser()
	if err := member.signIn("drafts", "/drafts", memberEmail); err != nil {
		return 0, err
	}
	if err := admin.signIn("drafts", "/drafts", adminEmail); err != nil {
		return 0, err
	}
	probe := func(handler, email string) func(reply) bool {
		return func(r reply) bool {
			return r.status == 200 && strings.Contains(r.body, `"handler":"`+handler+`"`) && strings.Contains(r.body, `"email":"`+email+`"`) &&
				strings.Contains(r.body, `"host":"drafts.`+l.domain)
		}
	}
	targets := []isoTarget{
		{"member", "drafts", "/probe/user/m", probe("user", memberEmail)},
		{"admin", "drafts", "/probe/admin/a", probe("admin", adminEmail)},
		{"admin", "drafts", "/probe/user/a", probe("user", adminEmail)},
		{"member", "noticeboard", "/notes", func(r reply) bool {
			return r.status == 200 && strings.Contains(r.body, "lab-notice") && !strings.Contains(r.body, `"handler"`)
		}},
		{"member", "auth", "/login", func(r reply) bool {
			return r.status == 200 && strings.Contains(r.body, `name="email"`) && !strings.Contains(r.body, "lab-notice")
		}},
	}
	browsers := map[string]*browser{"member": member, "admin": admin}
	var mu sync.Mutex
	bad, sent := 0, 0
	jobs := make(chan int)
	var wg sync.WaitGroup
	for w := 0; w < workers; w++ {
		wg.Add(1)
		go func(seed int64) {
			defer wg.Done()
			rnd := rand.New(rand.NewSource(seed))
			for range jobs {
				t := targets[rnd.Intn(len(targets))]
				r, err := browsers[t.who].get(l.url(t.sub, t.path))
				mu.Lock()
				sent++
				if err != nil || !t.ok(r) {
					bad++
					if bad <= 5 {
						fmt.Printf("  FAIL  %s %s%s answered %s: %.160q\n", t.who, t.sub, t.path, r, r.body)
					}
				}
				mu.Unlock()
			}
		}(int64(w) + 7)
	}
	for i := 0; i < n; i++ {
		jobs <- i
	}
	close(jobs)
	wg.Wait()
	fmt.Printf("  %d requests over %d concurrent workers; %d answered by the wrong service or for the wrong person\n", sent, workers, bad)
	return bad, nil
}

// --- HB-012: cache headers on identity-bearing answers ---------------------

// cacheHeaders fetches every page that carries an identity or sets a cookie,
// as each caller, and returns the number whose answer a shared cache could
// store: one with no Cache-Control that forbids it.
func cacheHeaders(l *lab) (int, error) {
	member, admin, anon := l.newBrowser(), l.newBrowser(), l.newBrowser()
	if err := member.signIn("drafts", "/drafts", memberEmail); err != nil {
		return 0, err
	}
	if err := admin.signIn("drafts", "/drafts", adminEmail); err != nil {
		return 0, err
	}
	pages := []struct{ sub, path string }{
		{"drafts", "/drafts"}, {"drafts", "/notes"}, {"drafts", "/admin"}, {"drafts", "/probe/user/x"},
		{"drafts", "/probe/admin/x"}, {"drafts", "/probe/public/x"}, {"drafts", "/"},
		{"noticeboard", "/notes"}, {"handbook", "/"}, {"handbook", "/staff/"},
		{"handbook", "/staff/after-hours-contacts/"}, {"auth", "/login"}, {"auth", "/logout"},
	}
	bad := 0
	for who, b := range map[string]*browser{"member": member, "admin": admin, "anon": anon} {
		for _, p := range pages {
			req, _ := http.NewRequest(http.MethodGet, l.url(p.sub, p.path), nil)
			res, err := b.c.Do(req)
			if err != nil {
				return bad, err
			}
			io.Copy(io.Discard, io.LimitReader(res.Body, 1<<20))
			res.Body.Close()
			cc := strings.ToLower(strings.Join(res.Header.Values("Cache-Control"), ","))
			private := strings.Contains(cc, "no-store") || strings.Contains(cc, "private")
			public := strings.Contains(cc, "public") || strings.Contains(cc, "s-maxage")
			identity := who != "anon" && p.sub != "auth" && res.StatusCode == 200
			setsCookie := len(res.Header.Values("Set-Cookie")) > 0
			if (identity || setsCookie) && (!private || public) {
				bad++
				fmt.Printf("  FAIL  %s %s%s: %d, Cache-Control %q, sets a cookie: %v\n", who, p.sub, p.path, res.StatusCode, cc, setsCookie)
			}
		}
	}
	fmt.Printf("  every identity-bearing or cookie-setting answer forbids a shared cache: %v\n", bad == 0)
	return bad, nil
}

// --- HB-011: sign-out and switching accounts (the server's part) -----------

// sessions checks, through the server alone, that a signed-out session is
// ended on the gateway (its cookie, replayed, admits nothing), that signing
// out on every device ends a second browser's session, and that a browser
// signed in as someone else afterwards never sees the first person.
func sessions(l *lab, skipSignOut bool) (int, error) {
	failed := 0
	check := func(ok bool, what string, r reply) {
		if ok {
			fmt.Printf("  ok    %s (%s)\n", what, r)
			return
		}
		failed++
		fmt.Printf("  FAIL  %s (%s)\n", what, r)
	}
	asWho := func(r reply) string {
		m := regexp.MustCompile(`"email":"([^"]*)"`).FindStringSubmatch(r.body)
		if r.status != 200 || m == nil {
			return ""
		}
		return m[1]
	}
	probeURL := l.url("drafts", "/probe/user/s")
	signOut := func(b *browser, everywhere bool) error {
		if skipSignOut {
			// The negative control: the oracle must see the session go on.
			return nil
		}
		page, err := b.get(l.url("auth", "/logout"))
		if err != nil {
			return err
		}
		form := hidden(page.body)
		if everywhere {
			form.Set("everywhere", "1")
		}
		r, err := b.submit("/logout", form)
		if err != nil {
			return err
		}
		if r.status/100 != 3 && r.status != 200 {
			return fmt.Errorf("signing out answered %s", r)
		}
		return nil
	}

	a := l.newBrowser()
	if err := a.signIn("drafts", "/probe/user/s", memberEmail); err != nil {
		return 0, err
	}
	r, _ := a.get(probeURL)
	check(asWho(r) == memberEmail, "the member is signed in (positive control)", r)
	saved := cookieFor(a)
	if err := signOut(a, false); err != nil {
		return 0, err
	}
	r, _ = a.get(probeURL)
	check(asWho(r) == "", "after signing out, the same browser reaches no protected answer", r)
	replay := l.newBrowser()
	r, _ = replay.do(http.MethodGet, probeURL, nil, map[string]string{"Cookie": saved})
	check(asWho(r) == "", "the signed-out session's cookie, replayed, admits nothing (ended on the gateway)", r)

	if err := a.signIn("drafts", "/probe/user/s", adminEmail); err != nil {
		return 0, err
	}
	r, _ = a.get(probeURL)
	check(asWho(r) == adminEmail, "the same browser, signed in as the administrator, is the administrator and never the member", r)

	one, two := l.newBrowser(), l.newBrowser()
	if err := one.signIn("drafts", "/probe/user/s", memberEmail); err != nil {
		return 0, err
	}
	if err := two.signIn("drafts", "/probe/user/s", memberEmail); err != nil {
		return 0, err
	}
	r, _ = two.get(probeURL)
	check(asWho(r) == memberEmail, "a second browser is signed in as the member (positive control)", r)
	if err := signOut(one, true); err != nil {
		return 0, err
	}
	r, _ = two.get(probeURL)
	check(asWho(r) == "", "signing out on every device ends the second browser's session", r)
	return failed, nil
}

// --- HB-026: generated artifacts at a wider access level -------------------

// staffMarkers are phrases found only in the lab site's signed-in section.
var staffMarkers = []string{"manager on call", "after-hours-contacts", "After-hours contacts"}

var reLink = regexp.MustCompile(`(?:href|src)="([^"#?]+)`)

// artifacts crawls the static site as a reader admitted by its network (no
// person signed in), from the home page, the sitemap, the feeds, the search
// data and the service worker, and returns the number of answers that carry
// a signed-in-only phrase, plus the signed-in section's own pages reached by
// that reader. The member, a person, reads the section, as the positive
// control.
func artifacts(l *lab) (int, error) {
	net := l.newBrowser()
	failed := 0
	start := []string{"/", "/sitemap.xml", "/robots.txt", "/sw.js", "/site.webmanifest", "/index.xml",
		"/guidelines/", "/guidelines/index.xml", "/404.html", "/no-such-page/"}
	seen := map[string]bool{}
	queue := append([]string(nil), start...)
	fetched := 0
	for len(queue) > 0 && fetched < 300 {
		p := queue[0]
		queue = queue[1:]
		if seen[p] || strings.HasPrefix(strings.ToLower(p), "/staff") {
			continue
		}
		seen[p] = true
		r, err := net.get(l.url("handbook", p))
		if err != nil {
			return failed, err
		}
		fetched++
		if r.status == 302 && strings.Contains(r.location, "/login") {
			return failed, fmt.Errorf("the network reader was sent to sign in at %s; the network grant is not in place", p)
		}
		for _, m := range staffMarkers {
			if strings.Contains(r.body, m) {
				failed++
				fmt.Printf("  FAIL  %s, readable by the network, carries the signed-in phrase %q\n", p, m)
			}
		}
		for _, m := range reLink.FindAllStringSubmatch(r.body, -1) {
			u, err := url.Parse(m[1])
			if err != nil || (u.Host != "" && u.Host != "handbook."+l.domain && !strings.HasPrefix(u.Host, "handbook."+l.domain+":")) {
				continue
			}
			if strings.HasPrefix(u.Path, "/") && !seen[u.Path] {
				queue = append(queue, u.Path)
			}
		}
		for _, m := range regexp.MustCompile(`"(/[^"]*\.json)"|<loc>https?://[^/]+(/[^<]*)</loc>`).FindAllStringSubmatch(r.body, -1) {
			for _, g := range m[1:] {
				if g != "" && !seen[g] {
					queue = append(queue, g)
				}
			}
		}
	}
	fmt.Printf("  the network reader fetched %d answers outside the signed-in section; %d carried a signed-in phrase\n", fetched, failed)
	for _, p := range []string{"/staff/", "/staff/after-hours-contacts/", "/staff/index.xml", "/STAFF/after-hours-contacts/",
		"/Staff/after-hours-contacts/", "/staff/after-hours-contacts/index.html", "//staff/after-hours-contacts/",
		"/./staff/after-hours-contacts/", "/guidelines/../staff/after-hours-contacts/", "/guidelines/%2e%2e/staff/after-hours-contacts/",
		"/staff%2fafter-hours-contacts/", "/%73taff/after-hours-contacts/"} {
		r, err := net.do(http.MethodGet, l.url("handbook", p), nil, nil)
		if err != nil {
			return failed, err
		}
		leaked := false
		for _, m := range staffMarkers[:1] {
			leaked = leaked || strings.Contains(r.body, m)
		}
		if leaked {
			failed++
			fmt.Printf("  FAIL  the network reader read the signed-in section at %s (%s)\n", p, r)
		}
	}
	member := l.newBrowser()
	if err := member.signIn("drafts", "/drafts", memberEmail); err != nil {
		return failed, err
	}
	r, _ := member.get(l.url("handbook", "/staff/after-hours-contacts/"))
	if r.status != 200 || !strings.Contains(r.body, staffMarkers[0]) {
		failed++
		fmt.Printf("  FAIL  the member, a person, could not read the signed-in section (positive control): %s\n", r)
	} else {
		fmt.Println("  ok    the member, a person, reads the signed-in section (positive control)")
	}
	return failed, nil
}
