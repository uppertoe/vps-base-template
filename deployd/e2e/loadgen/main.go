// loadgen sends continuous traffic through the local Caddy during the
// end-to-end deploy test and records every answer that is not a 2xx, with
// its time, so a deploy's effect on availability can be read afterwards.
//
//	loadgen -t web.e2e.test/ -t web.e2e.test/healthz -t plain.e2e.test/ -w 4 -o /root/e2e/load
//
// It writes <out>.errors (one JSON line per unexpected answer) and rewrites
// <out>.summary every five seconds and on SIGTERM.
package main

import (
	"context"
	"crypto/tls"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"os/signal"
	"strings"
	"sync"
	"syscall"
	"time"
)

type targets []string

func (t *targets) String() string     { return strings.Join(*t, ",") }
func (t *targets) Set(v string) error { *t = append(*t, v); return nil }

type stat struct {
	Requests int64            `json:"requests"`
	OK       int64            `json:"ok"`
	Bad      int64            `json:"unexpected"`
	Releases map[string]int64 `json:"releases"`
}

func main() {
	var ts targets
	flag.Var(&ts, "t", "host/path to request (repeatable)")
	workers := flag.Int("w", 4, "workers per target")
	out := flag.String("o", "load", "output prefix")
	flag.Parse()

	errs, err := os.OpenFile(*out+".errors", os.O_CREATE|os.O_WRONLY|os.O_APPEND, 0o644)
	if err != nil {
		panic(err)
	}
	var mu sync.Mutex
	stats := map[string]*stat{}
	for _, t := range ts {
		stats[t] = &stat{Releases: map[string]int64{}}
	}
	tr := &http.Transport{
		DialContext: func(ctx context.Context, _, _ string) (net.Conn, error) {
			var d net.Dialer
			return d.DialContext(ctx, "tcp", "127.0.0.1:443")
		},
		TLSClientConfig:     &tls.Config{InsecureSkipVerify: true}, //nolint:gosec // local test CA
		MaxIdleConnsPerHost: 64,
	}
	cl := &http.Client{Transport: tr, Timeout: 15 * time.Second,
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	ctx, cancel := context.WithCancel(context.Background())
	started := time.Now().UTC()
	write := func() {
		mu.Lock()
		defer mu.Unlock()
		b, _ := json.MarshalIndent(map[string]any{"started": started, "updated": time.Now().UTC(), "targets": stats}, "", " ")
		_ = os.WriteFile(*out+".summary.tmp", b, 0o644)
		_ = os.Rename(*out+".summary.tmp", *out+".summary")
	}
	var wg sync.WaitGroup
	for _, t := range ts {
		host, path, _ := strings.Cut(t, "/")
		path = "/" + path
		for i := 0; i < *workers; i++ {
			wg.Add(1)
			go func(t, host, path string) {
				defer wg.Done()
				for ctx.Err() == nil {
					req, _ := http.NewRequestWithContext(ctx, http.MethodGet, "https://"+host+path, nil)
					req.Host = host
					resp, err := cl.Do(req)
					if ctx.Err() != nil {
						return
					}
					code, rel, msg := 0, "", ""
					if err != nil {
						msg = err.Error()
					} else {
						code, rel = resp.StatusCode, resp.Header.Get("X-Release")
						_, _ = io.Copy(io.Discard, resp.Body)
						resp.Body.Close()
					}
					mu.Lock()
					s := stats[t]
					s.Requests++
					if code >= 200 && code < 300 {
						s.OK++
						s.Releases[rel]++
					} else {
						s.Bad++
						line, _ := json.Marshal(map[string]any{"at": time.Now().UTC().Format(time.RFC3339Nano), "target": t, "status": code, "error": msg})
						fmt.Fprintln(errs, string(line))
					}
					mu.Unlock()
					time.Sleep(20 * time.Millisecond)
				}
			}(t, host, path)
		}
	}
	tick := time.NewTicker(5 * time.Second)
	sig := make(chan os.Signal, 1)
	signal.Notify(sig, syscall.SIGTERM, syscall.SIGINT)
	for {
		select {
		case <-tick.C:
			write()
		case <-sig:
			cancel()
			wg.Wait()
			write()
			return
		}
	}
}
