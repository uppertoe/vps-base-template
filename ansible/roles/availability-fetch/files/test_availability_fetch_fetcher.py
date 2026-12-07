#!/usr/bin/env python3
"""The availability fetcher: what it fetches, what it refuses, and that its
record is never greener than the checker's history and never names the
checker.

Everything here runs in-process with a stub connection: no network, no root.

Run: python3 test_availability_fetch_fetcher.py
"""

import datetime as dt
import hashlib
import io
import json
import os
import socket
import stat
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import availability_fetch as af  # noqa: E402

VALIDATOR = af.load_validator(HERE)
NOW = dt.datetime(2026, 12, 8, 12, 0, tzinfo=dt.timezone.utc)

# Canaries: none of these may ever appear in a record, a message or an error.
CANARY_HOST = "canary-checker-host.example"
CANARY_PATH = "/canary-path-7f3a/history.json"
CANARY_URL = "https://" + CANARY_HOST + CANARY_PATH
CANARY_TOKEN = "canarytoken-91b2c4d6e8f0"
CANARY_TARGET = "canary-target-page"
CANARY_ERROR = "connect to 203.0.113.77 refused canary-err"
CANARIES = [CANARY_HOST, CANARY_PATH, CANARY_TOKEN, CANARY_TARGET, "203.0.113.77", "canary"]

# The pinned copy of the examples repository's validate.py.
VALIDATE_SHA256 = "eba2ab182eddc91b17e0be7ce5320d61f5c0cfa725682427021e23570471e8ab"
VALIDATE_FROM = "backbar-dev/examples evidence/validate.py at 513d8232479554781a80d97a9d815b86c4607d82"


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def history(n=8640, interval=300, ok=lambda i: True, end=NOW, extra=None):
    checks = []
    for i in range(n):
        c = {"at": iso(end - dt.timedelta(seconds=interval * (n - 1 - i))), "ok": ok(i),
             "latency_ms": 412, "target": CANARY_TARGET}
        if extra:
            c.update(extra)
        checks.append(c)
    return {"schema": af.HISTORY_SCHEMA, "interval_seconds": interval, "checks": checks}


class FakeResponse:
    def __init__(self, status=200, body=b"", headers=None):
        self.status = status
        self._body = io.BytesIO(body)
        self._headers = {k.lower(): v for k, v in (headers if headers is not None else {"Content-Type": "application/json"}).items()}

    def getheader(self, name, default=None):
        return self._headers.get(name.lower(), default)

    def read(self, n=-1):
        return self._body.read(n)


class FakeConn:
    def __init__(self, response=None, raise_on=None):
        self.response = response
        self.raise_on = raise_on
        self.requests = []
        self.closed = False

    def request(self, method, path, headers=None):
        if self.raise_on == "request":
            raise OSError("connect to " + CANARY_HOST + " failed: " + CANARY_ERROR)
        self.requests.append((method, path, dict(headers or {})))

    def getresponse(self):
        if self.raise_on == "response":
            raise socket.timeout("timed out reading from " + CANARY_HOST)
        return self.response

    def close(self):
        self.closed = True


def settings(token=CANARY_TOKEN):
    return {"url": CANARY_URL, "host": CANARY_HOST, "path": CANARY_PATH, "token": token, "scope_name": "the server"}


def body_of(h):
    return json.dumps(h).encode()


def build(h, now=NOW):
    iv, checks = af.load_history(body_of(h))
    return af.build_record(iv, checks, now, "the server")


def measures(rec):
    return {m["name"]: m["value"] for m in rec.get("measures", [])}


class Url(unittest.TestCase):
    def test_accepted(self):
        self.assertEqual(af.parse_url("https://a.example/x/y.json"), ("a.example", "/x/y.json"))
        self.assertEqual(af.parse_url("https://a.example:443/h"), ("a.example", "/h"))
        self.assertEqual(af.parse_url("https://a.example"), ("a.example", "/"))

    def test_refused(self):
        for u in ("http://a.example/h", "https:///h", "https://user@a.example/h", "https://u:p@a.example/h",
                  "https://a.example/h?x=1", "https://a.example/h#f", "https://a.example:8443/h",
                  "https://a.example/h?", "ftp://a.example/h", "https://a.example/ h", "", None, 5,
                  "https://a.example:notaport/h"):
            with self.assertRaises(af.Refused, msg=repr(u)):
                af.parse_url(u)

    def test_settings_file(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "c")
        for bad in ({"url": "http://x.example/"}, {"url": CANARY_URL, "extra": 1},
                    {"url": CANARY_URL, "token": "has space"}, {"url": CANARY_URL, "token": "short"}, {"url": CANARY_URL, "scope_name": "<b>"}, []):
            with open(p, "w") as f:
                json.dump(bad, f)
            with self.assertRaises(af.Refused):
                af.read_settings(p)
        with open(p, "w") as f:
            json.dump({"url": CANARY_URL, "token": CANARY_TOKEN, "scope_name": "the club's server"}, f)
        s = af.read_settings(p)
        self.assertEqual((s["host"], s["path"], s["token"]), (CANARY_HOST, CANARY_PATH, CANARY_TOKEN))


class Addresses(unittest.TestCase):
    def test_private_addresses_are_refused(self):
        for a in ("127.0.0.1", "10.1.2.3", "172.17.0.2", "192.168.1.1", "169.254.169.254", "100.64.0.1",
                  "0.0.0.0", "::1", "fe80::1", "fc00::1", "fd12::1", "::ffff:127.0.0.1", "224.0.0.1",
                  "240.0.0.1", "not-an-address"):
            self.assertFalse(af.public_address(a), a)
        for a in ("93.184.216.34", "2606:4700::1111"):
            self.assertTrue(af.public_address(a), a)

    def test_resolution_to_any_private_address_refuses(self):
        def gai(addrs):
            return lambda host, port, type=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port)) for a in addrs]
        with self.assertRaises(af.Refused) as e:
            af.resolve(CANARY_HOST, gai(["93.184.216.34", "10.0.0.5"]))
        self.assertEqual(e.exception.key, "address")
        with self.assertRaises(af.Refused):
            af.fetch(settings(), getaddrinfo=gai(["169.254.169.254"]))
        self.assertEqual(af.resolve(CANARY_HOST, gai(["93.184.216.34"])), "93.184.216.34")

    def test_resolution_failure(self):
        def gai(*a, **k):
            raise socket.gaierror("no such host " + CANARY_HOST)
        with self.assertRaises(af.Refused) as e:
            af.resolve(CANARY_HOST, gai)
        self.assertEqual(e.exception.key, "reach")


class Fetch(unittest.TestCase):
    def fetch(self, resp=None, raise_on=None, token=CANARY_TOKEN):
        conn = FakeConn(resp, raise_on)
        try:
            return af.fetch(settings(token), connect=lambda: conn), conn
        finally:
            self.assertTrue(conn.closed or raise_on, "the connection is closed")

    def test_good_answer_and_headers(self):
        body, conn = self.fetch(FakeResponse(200, b'{"a": 1}'))
        self.assertEqual(body, b'{"a": 1}')
        method, path, headers = conn.requests[0]
        self.assertEqual((method, path), ("GET", CANARY_PATH))
        self.assertEqual(headers["Authorization"], "Bearer " + CANARY_TOKEN)
        self.assertEqual(headers["Accept-Encoding"], "identity")
        body, conn = self.fetch(FakeResponse(200, b"{}"), token="")
        self.assertNotIn("Authorization", conn.requests[0][2])

    def test_every_redirect_and_error_status_is_refused(self):
        for status in (301, 302, 303, 307, 308, 204, 304, 401, 403, 404, 500, 502):
            with self.assertRaises(af.Refused, msg=status):
                self.fetch(FakeResponse(status, b"{}", {"Content-Type": "application/json",
                                                        "Location": "http://" + CANARY_HOST + ":8080/"}))

    def test_type_encoding_and_size(self):
        for headers in ({"Content-Type": "text/html"}, {}, {"Content-Type": "application/json",
                                                           "Content-Encoding": "gzip"}):
            with self.assertRaises(af.Refused):
                self.fetch(FakeResponse(200, b"{}", headers))
        big = b" " * af.MAX_BODY + b"{}"
        # Content-Length lying small, and absent: the read is bounded either way.
        for headers in ({"Content-Type": "application/json", "Content-Length": "10"},
                        {"Content-Type": "application/json"}):
            with self.assertRaises(af.Refused):
                self.fetch(FakeResponse(200, big, headers))
        body, _ = self.fetch(FakeResponse(200, b" " * (af.MAX_BODY - 2) + b"{}"))
        self.assertEqual(len(body), af.MAX_BODY)

    def test_network_errors_become_a_fixed_refusal(self):
        for where in ("request", "response"):
            with self.assertRaises(af.Refused) as e:
                self.fetch(FakeResponse(200, b"{}"), raise_on=where)
            self.assertEqual(e.exception.key, "reach")
            self.assertIsNone(e.exception.__cause__)
            self.assertNotIn(CANARY_HOST, str(e.exception))

    def test_no_proxy_is_used(self):
        # http.client never reads proxy settings; the connection class is
        # built on it, and the fetcher never touches urllib.request.
        os.environ["HTTPS_PROXY"] = "http://198.51.100.9:3128"
        try:
            conn = af.PinnedHTTPSConnection(CANARY_HOST, "93.184.216.34")
            self.assertIsNone(getattr(conn, "_tunnel_host", None))
            self.assertEqual((conn.host, conn.port), (CANARY_HOST, 443))
        finally:
            del os.environ["HTTPS_PROXY"]
        with open(os.path.join(HERE, "availability_fetch.py")) as f:
            src = f.read()
        self.assertNotIn("urllib.request", src)
        self.assertNotIn("urlopen", src)


class History(unittest.TestCase):
    def test_shape_refusals(self):
        for bad in (b"not json", b"[" * 100000 + b"]" * 100000, b'{"schema": "other/1"}',
                    body_of({"schema": af.HISTORY_SCHEMA, "interval_seconds": 60, "checks": []}),
                    body_of({"schema": af.HISTORY_SCHEMA, "interval_seconds": 86400, "checks": []}),
                    body_of({"schema": af.HISTORY_SCHEMA, "interval_seconds": True, "checks": []}),
                    body_of({"schema": af.HISTORY_SCHEMA, "interval_seconds": 300, "checks": {}}),
                    body_of(history(n=af.MAX_CHECKS + 1))):
            with self.assertRaises(af.Refused):
                af.load_history(bad)


class Greener(unittest.TestCase):
    """The record is never greener than the history."""

    def assert_honest(self, rec):
        self.assertEqual(VALIDATOR.check(rec, now=NOW, denylist=[]), [], rec)
        m = measures(rec)
        if rec["outcome"] == "pass":
            self.assertGreaterEqual(m["coverage"], 95)
            self.assertEqual(m["failed_checks"], 0)
        if "checks_expected" in m and m["checks_expected"]:
            answered = rec.get("counts", {}).get("pass", m["checks"] - m["failed_checks"])
            self.assertLessEqual(m["availability"], answered / m["checks_expected"] * 100 + 1e-9)
            self.assertLessEqual(m["coverage"], 100)

    def test_full_month_all_answered_passes(self):
        rec = build(history())
        self.assert_honest(rec)
        self.assertEqual(rec["outcome"], "pass")
        m = measures(rec)
        self.assertEqual((m["checks"], m["checks_expected"], m["availability"]), (8640, 8640, 100.0))
        self.assertTrue(rec["id"].startswith("external.availability."))
        self.assertEqual(rec["freshness"], {"limit_seconds": 900})

    def test_gaps_are_not_answers(self):
        h = history()
        del h["checks"][100:1000]  # the checker left out 900 checks
        rec = build(h)
        self.assert_honest(rec)
        self.assertEqual(rec["outcome"], "unknown")
        m = measures(rec)
        self.assertEqual(m["checks_expected"], 8640)
        self.assertLess(m["availability"], 90)

    def test_a_failure_fails(self):
        rec = build(history(ok=lambda i: i not in (10, 11, 12)))
        self.assert_honest(rec)
        self.assertEqual(rec["outcome"], "fail")
        self.assertEqual(measures(rec)["longest_outage_minutes"], 15)
        self.assertEqual(rec["counts"]["fail"], 3)

    def test_ok_must_be_exactly_true(self):
        for v in ("true", "false", 1, 0, None, "yes", [True]):
            h = history(n=10)
            for c in h["checks"]:
                c["ok"] = v
            rec = build(h)
            self.assert_honest(rec)
            self.assertNotEqual(rec["outcome"], "pass", v)
            self.assertNotEqual(rec["outcome"], "fail", v)

    def test_duplicates_and_padding_collapse(self):
        h = history(n=2000)
        h["checks"] += [dict(c) for c in h["checks"]] * 3  # each check four times
        h["checks"].reverse()                               # and out of order
        rec = build(h)
        self.assert_honest(rec)
        self.assertEqual(measures(rec)["checks"], 2000)
        # A failure hidden among duplicate successes still counts.
        h = history(n=100)
        dup = dict(h["checks"][50], ok=False)
        h["checks"].append(dup)
        self.assertEqual(build(h)["outcome"], "fail")

    def test_a_lying_interval_is_refused(self):
        h = history(n=200, interval=300)
        h["checks"] = h["checks"][::4]   # really every 1200 s
        h["interval_seconds"] = 300
        with self.assertRaises(af.Refused):
            build(h)

    def test_empty_and_all_future_histories(self):
        for h in ({"schema": af.HISTORY_SCHEMA, "interval_seconds": 300, "checks": []},
                  history(n=50, end=NOW + dt.timedelta(days=2)),
                  history(n=50, end=NOW - dt.timedelta(days=40))):
            rec = build(h)
            self.assert_honest(rec)
            self.assertEqual(rec["outcome"], "unknown")
            self.assertEqual(rec["measures"][0]["status"], "not measured")

    def test_timestamps_must_be_strict_utc(self):
        h = history(n=20)
        for c in h["checks"]:
            c["at"] = c["at"].replace("Z", "+00:00")
        rec = build(h)
        self.assertEqual(rec["outcome"], "unknown")
        h = history(n=20)
        for c in h["checks"]:
            c["at"] = c["at"][:-1] + ".5Z"
        self.assertEqual(build(h)["outcome"], "unknown")

    def test_a_short_history_says_what_it_covers(self):
        rec = build(history(n=288))  # one day
        self.assert_honest(rec)
        self.assertEqual(rec["outcome"], "unknown")
        self.assertAlmostEqual(measures(rec)["period_days"], 1.0, places=1)

    def test_a_truncated_history_never_passes(self):
        # A month with a 25-hour outage fails; no tail of it may pass.
        outage = range(4000, 4300)
        full = history(ok=lambda i: i not in outage)
        self.assertEqual(build(full)["outcome"], "fail")
        for keep in (1, 12, 288, 288 * 6):
            h = history(ok=lambda i: i not in outage)
            h["checks"] = h["checks"][-keep:]
            rec = build(h)
            self.assert_honest(rec)
            self.assertNotEqual(rec["outcome"], "pass", keep)

    def test_exactly_the_minimum_period_passes(self):
        n = int(af.MIN_PASS_PERIOD.total_seconds() // 300) + 1
        rec = build(history(n=n))
        self.assert_honest(rec)
        self.assertEqual(rec["outcome"], "pass")
        self.assertEqual(build(history(n=n - 1))["outcome"], "unknown")

    def test_a_dense_last_hour_does_not_hide_a_gappy_month(self):
        h = history(n=8640)
        h["checks"] = h["checks"][::3] + h["checks"][-12:]
        # Either refused outright (its spacing does not match its interval),
        # which leaves the old record to go stale, or not a pass.
        try:
            rec = build(h)
        except af.Refused:
            return
        self.assert_honest(rec)
        self.assertNotEqual(rec["outcome"], "pass")

    def test_older_than_the_window_is_ignored(self):
        h = history(n=8640 + 2000)
        rec = build(h)
        self.assertLessEqual(measures(rec)["period_days"], 30)


class Canaries(unittest.TestCase):
    """No canary reaches the record, stdout, stderr or an exception."""

    def run_all(self, response=None, raise_on=None, getaddrinfo=None):
        d = tempfile.mkdtemp()
        cred = os.path.join(d, "cred")
        out = os.path.join(d, "out")
        os.mkdir(out)
        with open(cred, "w") as f:
            json.dump({"url": CANARY_URL, "token": CANARY_TOKEN}, f)
        o, e = io.StringIO(), io.StringIO()
        text = ""
        with redirect_stdout(o), redirect_stderr(e):
            os.environ["CREDENTIALS_DIRECTORY"] = d
            try:
                conn = FakeConn(response, raise_on)
                orig = af.run
                af.run = lambda path: orig(path, out_dir=out, now=NOW,
                                           connect=None if getaddrinfo else (lambda: conn),
                                           getaddrinfo=getaddrinfo or socket.getaddrinfo, validator=VALIDATOR)
                try:
                    os.rename(cred, os.path.join(d, af.CREDENTIAL))
                    rc = af.main()
                finally:
                    af.run = orig
            finally:
                del os.environ["CREDENTIALS_DIRECTORY"]
        for name in os.listdir(out):
            with open(os.path.join(out, name)) as f:
                text += f.read()
        text += o.getvalue() + e.getvalue()
        for c in CANARIES:
            self.assertNotIn(c.lower(), text.lower(), f"canary {c!r} leaked")
        self.assertNotIn("latency", text)
        self.assertNotIn("Traceback", text)
        return rc, text

    def test_good_run(self):
        rc, text = self.run_all(FakeResponse(200, body_of(history(n=2000, extra={"error": CANARY_ERROR}))))
        self.assertEqual(rc, 0)
        self.assertIn('"external"', text)

    def test_every_failure(self):
        def gai_private(host, port, type=0):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.1", port))]

        def gai_fail(*a, **k):
            raise socket.gaierror(CANARY_HOST)
        cases = [dict(response=FakeResponse(302, b"{}", {"Location": CANARY_URL})),
                 dict(response=FakeResponse(200, b"<html>" + CANARY_HOST.encode(), {"Content-Type": "text/html"})),
                 dict(response=FakeResponse(200, b"{" + CANARY_TOKEN.encode())),
                 dict(raise_on="request"), dict(raise_on="response"),
                 dict(getaddrinfo=gai_private), dict(getaddrinfo=gai_fail)]
        for c in cases:
            rc, text = self.run_all(**c)
            self.assertEqual(rc, 1, c)
            self.assertIn(text.strip(), list(af.MSG.values()) + ["The availability fetch failed unexpectedly."])


class Record(unittest.TestCase):
    def test_validate_copy_is_pinned(self):
        with open(os.path.join(HERE, "validate.py"), "rb") as f:
            self.assertEqual(hashlib.sha256(f.read()).hexdigest(), VALIDATE_SHA256,
                             "validate.py must be the copy of " + VALIDATE_FROM)
        src = os.environ.get("BACKBAR_EXAMPLES_SRC")
        if src:
            with open(os.path.join(src, "evidence", "validate.py"), "rb") as f:
                self.assertEqual(hashlib.sha256(f.read()).hexdigest(), VALIDATE_SHA256,
                                 "the examples repository's validate.py has changed: refresh the copy")

    def test_the_record_carries_no_name_or_address(self):
        rec = build(history())
        s = settings()
        af.check_record(rec, s, NOW, VALIDATOR)
        text = json.dumps(rec)
        self.assertNotIn("http", text)
        self.assertEqual(rec["source"], {"kind": "external", "name": "an independent availability checker",
                                         "version": None})
        self.assertEqual(rec["topic"], "availability")
        self.assertNotIn("category", rec)
        self.assertNotIn("supersedes", rec)

    def test_a_record_holding_a_secret_is_refused(self):
        rec = build(history())
        rec["subject"] = "Checked by " + CANARY_HOST
        with self.assertRaises(af.Refused):
            af.check_record(rec, settings(), NOW, VALIDATOR)


class Write(unittest.TestCase):
    def test_atomic_0644_and_only_availability_json(self):
        d = tempfile.mkdtemp()
        rec = build(history())
        af.write(rec, d)
        self.assertEqual(os.listdir(d), ["availability.json"])
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(d, "availability.json")).st_mode), 0o644)

    def test_failure_leaves_the_previous_file(self):
        d = tempfile.mkdtemp()
        af.write(build(history()), d)
        with open(os.path.join(d, "availability.json"), "rb") as f:
            before = f.read()
        os.chmod(d, 0o555)
        try:
            if os.access(d, os.W_OK):
                self.skipTest("running as root")
            with self.assertRaises(af.Refused):
                af.write(build(history(ok=lambda i: False)), d)
        finally:
            os.chmod(d, 0o755)
        with open(os.path.join(d, "availability.json"), "rb") as f:
            self.assertEqual(f.read(), before)
        self.assertEqual(os.listdir(d), ["availability.json"])

    def test_a_failed_run_writes_nothing(self):
        d = tempfile.mkdtemp()
        af.write(build(history()), d)
        with open(os.path.join(d, "availability.json"), "rb") as f:
            before = f.read()
        cred = os.path.join(d, "..", os.path.basename(d) + "-cred")
        with open(cred, "w") as f:
            json.dump({"url": CANARY_URL}, f)
        with self.assertRaises(af.Refused):
            af.run(cred, out_dir=d, now=NOW, connect=lambda: FakeConn(FakeResponse(500, b"")), validator=VALIDATOR)
        with open(os.path.join(d, "availability.json"), "rb") as f:
            self.assertEqual(f.read(), before)
        self.assertEqual(os.listdir(d), ["availability.json"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
