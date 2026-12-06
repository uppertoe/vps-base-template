// Command labctl seeds the security lab and runs its smoke test
// (docs/security-lab.md). scripts/security-lab/lab.sh runs it; it uses
// Go's standard library only.
//
//	labctl seed  -state FILE   sign the gateway's administrator in, set up
//	                           the administrator's authenticator, give the
//	                           seeded identities their roles, add the
//	                           synthetic records, and write FILE
//	labctl smoke -state FILE   sign a member in through a captured code,
//	                           reach the owned-records app, and check the
//	                           refusals listed in smoke.go
//	labctl totp SECRET         print the current authenticator code
//	labctl mail-certs DIR      write the lab's mail certificate authority,
//	                           and Mailpit's certificate and key
//	labctl spki CERT           print a certificate's public-key hash, for
//	                           Chrome's --ignore-certificate-errors-spki-list
//
// The administrator's sign-in follows the kit's cmd/kitgate, which signs a
// gateway's administrator in the same way; once the gateway offers a
// non-interactive way to seed people and roles, seed should use it instead.
package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"os"
	"time"
)

// The lab's identities. Every address is in example.invalid, which can
// never receive mail; the lab's mail goes to Mailpit only.
const (
	adminEmail    = "admin@example.invalid"
	memberEmail   = "member@example.invalid"
	outsiderEmail = "outsider@example.invalid"
)

// identity is one seeded identity, as lab.sh status prints it.
type identity struct {
	Email string `json:"email"`
	Holds string `json:"holds"`
}

// state is what seed writes and smoke and lab.sh status read.
type state struct {
	Domain     string     `json:"domain"`
	Port       int        `json:"port"`
	Identities []identity `json:"identities"`
	// TOTPSecret is the administrator's authenticator key, which seed set
	// up. It is a key for this disposable lab only.
	TOTPSecret string `json:"totp_secret"`
	// AdminDraft is the id of a draft the administrator owns, which the
	// member must not be able to delete.
	AdminDraft string    `json:"admin_draft"`
	SeededAt   time.Time `json:"seeded_at"`
}

func main() {
	if len(os.Args) < 2 {
		usage()
	}
	cmd, args := os.Args[1], os.Args[2:]
	switch cmd {
	case "totp", "mail-certs", "spki":
		if len(args) != 1 {
			usage()
		}
		var out string
		var err error
		switch cmd {
		case "totp":
			out, err = totpCode(args[0], time.Now())
		case "mail-certs":
			err = mailCerts(args[0])
		case "spki":
			out, err = spki(args[0])
		}
		if err != nil {
			fail(err)
		}
		if out != "" {
			fmt.Println(out)
		}
		return
	}
	fs := flag.NewFlagSet(cmd, flag.ExitOnError)
	stateFile := fs.String("state", "", "the lab's state file")
	domain := fs.String("domain", "", "the lab's domain")
	port := fs.Int("port", 0, "the port the lab's Caddy listens on, on 127.0.0.1")
	ca := fs.String("ca", "", "Caddy's root certificate")
	setup := fs.String("setup-code", "", "the gateway's TOTP_SETUP_CODE (seed)")
	_ = fs.Parse(args)
	if *stateFile == "" || *domain == "" || *port == 0 || *ca == "" {
		usage()
	}
	l, err := newLab(*domain, *port, *ca)
	if err != nil {
		fail(err)
	}
	switch cmd {
	case "seed":
		if *setup == "" {
			usage()
		}
		st, err := seed(l, *setup)
		if err != nil {
			fail(err)
		}
		data, _ := json.MarshalIndent(st, "", "  ")
		if err := os.WriteFile(*stateFile, append(data, '\n'), 0o600); err != nil {
			fail(err)
		}
	case "smoke":
		data, err := os.ReadFile(*stateFile)
		if err != nil {
			fail(err)
		}
		var st state
		if err := json.Unmarshal(data, &st); err != nil {
			fail(err)
		}
		if failed := smoke(l, st); failed > 0 {
			fmt.Printf("security lab smoke test: %d check(s) failed\n", failed)
			os.Exit(1)
		}
		fmt.Println("security lab smoke test: every check passed")
	default:
		usage()
	}
}

func usage() {
	fmt.Fprintln(os.Stderr, "usage: labctl seed|smoke -state FILE -domain D -port P -ca FILE [-setup-code C] | labctl totp SECRET | labctl mail-certs DIR | labctl spki CERT")
	os.Exit(2)
}

func fail(err error) {
	fmt.Fprintln(os.Stderr, "labctl:", err)
	os.Exit(2)
}
