#!/usr/bin/env python3
"""Tests for vps-peer-probe against local HTTPS fixtures.

    python3 ansible/roles/notify/files/test_vps_peer_probe.py

Two HTTPS servers on 127.0.0.1 stand in for a peer: one with a certificate
valid for a year, one with a certificate that lapses in five days. A stub
vps-notify records what would have been sent. Needs openssl; no network.
"""
from __future__ import annotations

import json
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROBE = HERE / "vps-peer-probe"
failures = 0


def check(cond, msg):
    global failures
    print(("ok: " if cond else "FAIL: ") + msg)
    if not cond:
        failures += 1


# path -> (status, location); changed between runs to play out each case.
ROUTES: dict[str, tuple[int, str]] = {}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        status, loc = ROUTES.get(self.path, (404, ""))
        self.send_response(status)
        if loc:
            self.send_header("Location", loc)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):
        pass


def make_cert(tmp: Path, name: str, days: int) -> tuple[Path, Path]:
    key, crt = tmp / f"{name}.key", tmp / f"{name}.crt"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key),
                    "-out", str(crt), "-days", str(days), "-subj", "/CN=localhost",
                    "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1"],
                   check=True, capture_output=True)
    return key, crt


def serve(key: Path, crt: Path) -> int:
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(crt, key)
    httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd.server_address[1]


def main() -> int:
    if not shutil.which("openssl"):
        print("SKIP: openssl is not installed")
        return 1
    tmp = Path(tempfile.mkdtemp(prefix="peer-probe-"))
    try:
        good = make_cert(tmp, "good", 365)
        short = make_cert(tmp, "short", 5)
        ca = tmp / "ca.pem"
        ca.write_text(good[1].read_text() + short[1].read_text())
        site = serve(*good)
        auth = serve(*short)
        closed = serve(*good)  # a port that will answer, used as the control

        sent = tmp / "sent"
        stub = tmp / "vps-notify"
        stub.write_text(f"#!/bin/sh\nprintf '%s|%s|%s\\n' \"$1\" \"$2\" \"$3\" | tr '\\n' ' ' >> {sent}\necho >> {sent}\n")
        stub.chmod(0o755)

        conf = tmp / "peer-probe.json"
        base = {
            "ca_file": str(ca), "timeout_secs": 5, "cert_days": 14, "failures_before_alert": 2,
            "control_url": f"https://127.0.0.1:{closed}/control",
            "peers": [{
                "name": "beta",
                "url": f"https://127.0.0.1:{site}/",
                "signin_url": f"https://localhost:{auth}/login",
                "protected_url": f"https://127.0.0.1:{site}/handbook/",
            }],
        }
        conf.write_text(json.dumps(base))
        env = dict(os.environ, VPS_PEER_PROBE_CONF=str(conf), VPS_NOTIFY_STATE_DIR=str(tmp / "state"),
                   VPS_NOTIFY_BIN=str(stub))

        def run():
            if sent.exists():
                sent.unlink()
            p = subprocess.run([sys.executable, str(PROBE)], env=env, text=True, capture_output=True)
            msgs = [l for l in sent.read_text().splitlines() if l.strip()] if sent.exists() else []
            return p, msgs

        def healthy():
            ROUTES.clear()
            ROUTES.update({"/": (200, ""), "/login": (200, ""), "/control": (204, ""),
                           "/handbook/": (302, f"https://localhost:{auth}/login?rd=/handbook/")})

        # The sign-in host's certificate lapses in five days: one alert after two runs.
        healthy()
        p, msgs = run()
        check(p.returncode == 0 and not msgs, f"first failing run sends nothing ({msgs})")
        check("cert:localhost: FAIL" in p.stdout and "https: ok" in p.stdout and "protected: ok" in p.stdout,
              "the short certificate fails and the other checks pass")
        p, msgs = run()
        check(len(msgs) == 1 and "certificate expires in" in msgs[0] and "failed its checks" in msgs[0],
              f"second failing run sends one alert ({msgs})")
        p, msgs = run()
        check(not msgs, "a failure that has already been reported is not repeated")

        # Lower the threshold below five days: the certificate check recovers.
        conf.write_text(json.dumps(dict(base, cert_days=3)))
        p, msgs = run()
        check(len(msgs) == 1 and "passing its checks again" in msgs[0], f"recovery is reported once ({msgs})")
        p, msgs = run()
        check(not msgs, "a steady pass sends nothing")

        # The protected route serves content without sign-in.
        ROUTES["/handbook/"] = (200, "")
        run()
        p, msgs = run()
        check(len(msgs) == 1 and "served content (200) without sign-in" in msgs[0],
              f"a protected route serving content is reported ({msgs})")
        ROUTES["/handbook/"] = (302, "https://elsewhere.example/")
        p, msgs = run()
        check("protected: FAIL" in p.stdout and not msgs,
              "a redirect to another host still fails, without a second alert")
        ROUTES["/handbook/"] = (401, "")
        p, msgs = run()
        check(len(msgs) == 1 and "refuses with 401" in msgs[0], f"a 401 counts as protected ({msgs})")

        # The sign-in page stops answering 200, and the site answers 502.
        ROUTES["/login"] = (500, "")
        ROUTES["/"] = (502, "")
        run()
        p, msgs = run()
        check(len(msgs) == 1 and "answered 502" in msgs[0] and "/login answered 500" in msgs[0],
              f"several failing checks share one message ({msgs})")

        # This box's own connection fails: the control URL fails, nothing is counted.
        healthy()
        ROUTES.pop("/control")
        conf.write_text(json.dumps(dict(base, cert_days=3, control_url="https://127.0.0.1:1/")))
        p, msgs = run()
        check(not msgs and "counts nothing" in p.stdout, "a failed control URL suppresses the run")
        state = json.loads((tmp / "state" / "peer-probe.json").read_text())
        check(state["beta"]["https"]["alerted"], "the suppressed run left the state as it was")
        conf.write_text(json.dumps(dict(base, cert_days=3)))
        ROUTES["/control"] = (204, "")
        p, msgs = run()
        check(len(msgs) == 1 and "passing its checks again" in msgs[0], f"recovery after the outage ({msgs})")

        # The peer is unreachable: the connection is refused on every URL.
        dead = dict(base, cert_days=3, peers=[dict(base["peers"][0], url="https://127.0.0.1:1/",
                                                   signin_url="https://127.0.0.1:1/login",
                                                   protected_url="https://127.0.0.1:1/x")])
        conf.write_text(json.dumps(dead))
        run()
        p, msgs = run()
        check(len(msgs) == 1 and "connection refused" in msgs[0], f"an unreachable peer is reported once ({msgs})")

        # A certificate the box does not trust.
        conf.write_text(json.dumps(dict(base, ca_file="", cert_days=3, control_url="")))
        (tmp / "state" / "peer-probe.json").unlink()
        run()
        p, msgs = run()
        check(len(msgs) == 1 and "certificate not valid" in msgs[0], f"an untrusted certificate is reported ({msgs})")

        conf.unlink()
        p, msgs = run()
        check(p.returncode == 0 and "No peers configured" in p.stdout, "no config means nothing to do")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{failures} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
