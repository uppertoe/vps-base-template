#!/usr/bin/env python3
"""The availability fetcher: what it fetches from Gatus, what it refuses, and
that its record is never greener than the checker's results and never names
the checker.

Everything here runs in-process with a stub connection that answers like
Gatus's GET /api/v1/endpoints/<key>/statuses: no network, no root.

Run: python3 test_availability_fetch_fetcher.py
"""

import datetime as dt
import hashlib
import io
import json
import os
import re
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
IV = 300

# Canaries: none of these may ever appear in a record, a message or an error.
CANARY_HOST = "canary-checker-host.example"
CANARY_PREFIX = "/canary-prefix-7f3a"
CANARY_URL = "https://" + CANARY_HOST + CANARY_PREFIX
CANARY_TOKEN = "canarytoken-91b2c4d6e8f0"
CANARY_KEYS = ["canarygroup_canary-page-one", "canarygroup_canary-page-two"]
CANARY_ERROR = "connect to 203.0.113.77 refused canary-err"
CANARY_PAGE_HOST = "canary-target.example"
CANARIES = [CANARY_HOST, CANARY_PREFIX, CANARY_TOKEN, CANARY_PAGE_HOST, "203.0.113.77", "canary"] + CANARY_KEYS

# The pinned copy of the examples repository's validate.py.
VALIDATE_SHA256 = "eba2ab182eddc91b17e0be7ce5320d61f5c0cfa725682427021e23570471e8ab"
VALIDATE_FROM = "backbar-dev/examples evidence/validate.py at 513d8232479554781a80d97a9d815b86c4607d82"


def go_time(t, offset_hours=0):
    """A timestamp as Go's encoding/json writes a time.Time."""
    tz = dt.timezone(dt.timedelta(hours=offset_hours))
    lt = t.astimezone(tz)
    s = lt.strftime("%Y-%m-%dT%H:%M:%S") + ".123456789"
    if offset_hours == 0:
        return s + "Z"
    z = lt.strftime("%z")
    return s + z[:3] + ":" + z[3:]


def results(n=8640, ok=lambda i: True, end=NOW, interval=IV, offset_hours=0):
    """Gatus results, oldest first, the newest at end."""
    out = []
    for i in range(n):
        t = end - dt.timedelta(seconds=interval * (n - 1 - i))
        out.append({"status": 200 if ok(i) else 502, "hostname": CANARY_PAGE_HOST, "duration": 41234567,
                    "conditionResults": [{"condition": "[STATUS] == 200", "success": ok(i)}],
                    "errors": [] if ok(i) else [CANARY_ERROR], "success": ok(i),
                    "timestamp": go_time(t, offset_hours)})
    return out


class FakeResponse:
    def __init__(self, status=200, body=b"", headers=None):
        self.status = status
        self._body = io.BytesIO(body)
        self._headers = {k.lower(): v for k, v in (headers if headers is not None
                                                   else {"Content-Type": "application/json"}).items()}

    def getheader(self, name, default=None):
        return self._headers.get(name.lower(), default)

    def read(self, n=-1):
        return self._body.read(n)


class Gatus:
    """A stub Gatus: per key, its stored results, oldest first; pages are
    served newest first, as Gatus's store does."""

    def __init__(self, per_key, respond=None, raise_on=None):
        self.per_key = per_key
        self.respond = respond
        self.raise_on = raise_on
        self.requests = []

    def connect(self):
        return FakeConn(self)


class FakeConn:
    def __init__(self, gatus):
        self.g = gatus
        self.path = None

    def request(self, method, path, headers=None):
        if self.g.raise_on == "request":
            raise OSError("connect to " + CANARY_HOST + " failed: " + CANARY_ERROR)
        self.g.requests.append((method, path, dict(headers or {})))
        self.path = path

    def getresponse(self):
        if self.g.raise_on == "response":
            raise socket.timeout("timed out reading from " + CANARY_HOST)
        if self.g.respond:
            return self.g.respond(self.path)
        m = re.fullmatch(re.escape(CANARY_PREFIX) + r"/api/v1/endpoints/([^/?]+)/statuses\?page=(\d+)&pageSize=(\d+)",
                         self.path)
        assert m, self.path
        key, page, size = m.group(1), int(m.group(2)), int(m.group(3))
        rs = self.g.per_key.get(key)
        if rs is None:
            return FakeResponse(404, b"")
        newest_first = list(reversed(rs))
        chunk = list(reversed(newest_first[(page - 1) * size: page * size]))
        doc = {"name": key.split("_", 1)[1], "group": key.split("_", 1)[0], "key": key, "results": chunk,
               "events": [{"type": "HEALTHY", "timestamp": go_time(NOW)}]}
        return FakeResponse(200, json.dumps(doc).encode())

    def close(self):
        pass


def settings(keys=None, token=CANARY_TOKEN, interval=IV):
    return {"url": CANARY_URL, "host": CANARY_HOST, "prefix": CANARY_PREFIX, "token": token,
            "scope_name": "the server", "keys": keys or CANARY_KEYS, "interval": interval}


def write_cred(d, **over):
    s = {"url": CANARY_URL, "token": CANARY_TOKEN, "keys": CANARY_KEYS, "interval_seconds": IV}
    s.update(over)
    p = os.path.join(d, af.CREDENTIAL)
    with open(p, "w") as f:
        json.dump(s, f)
    return p


def run_with(per_key, now=NOW, state_dir=None, gatus=None):
    d = tempfile.mkdtemp()
    out = os.path.join(d, "out")
    os.mkdir(out)
    state = state_dir or os.path.join(d, "state")
    os.makedirs(state, exist_ok=True)
    g = gatus or Gatus(per_key)
    rec = af.run(write_cred(d), out_dir=out, state_dir=state, now=now, connect=g.connect, validator=VALIDATOR)
    return rec, g, state


def build(per_key_results, now=NOW, interval=IV):
    per = {k: [(af.parse_time(r["timestamp"]), r["success"]) for r in rs] for k, rs in per_key_results.items()}
    per = {k: [(t, ok) for t, ok in v if t is not None and ok in (True, False)] for k, v in per.items()}
    return af.build_record(interval, per, now, "the server")


def both(rs):
    return {CANARY_KEYS[0]: rs, CANARY_KEYS[1]: [dict(r) for r in rs]}


def measures(rec):
    return {m["name"]: m["value"] for m in rec.get("measures", [])}


class Url(unittest.TestCase):
    def test_accepted(self):
        self.assertEqual(af.parse_url("https://a.example/x/y"), ("a.example", "/x/y"))
        self.assertEqual(af.parse_url("https://a.example:443/h/"), ("a.example", "/h"))
        self.assertEqual(af.parse_url("https://a.example"), ("a.example", ""))

    def test_refused(self):
        for u in ("http://a.example/h", "https:///h", "https://user@a.example/h", "https://u:p@a.example/h",
                  "https://a.example/h?x=1", "https://a.example/h#f", "https://a.example:8443/h",
                  "https://a.example/h?", "ftp://a.example/h", "https://a.example/ h", "", None, 5,
                  "https://a.example:notaport/h"):
            with self.assertRaises(af.Refused, msg=repr(u)):
                af.parse_url(u)

    def test_settings_file(self):
        d = tempfile.mkdtemp()
        for bad in ({"url": "http://x.example/"}, {"extra": 1}, {"token": "has space x x x x x x"},
                    {"token": "short"}, {"scope_name": "<b>"}, {"keys": []}, {"keys": ["nogroup"]},
                    {"keys": ["UPPER_case"]}, {"keys": ["a_b"] * 2},
                    {"keys": ["a_b", "c_d", "e_f", "g_h", "i_j", "k_l"]}, {"keys": "a_b"},
                    {"interval_seconds": 60}, {"interval_seconds": 1000}, {"interval_seconds": True},
                    {"interval_seconds": "300"}):
            p = write_cred(d, **bad)
            with self.assertRaises(af.Refused, msg=bad):
                af.read_settings(p)
        p = write_cred(d, scope_name="the club's server")
        s = af.read_settings(p)
        self.assertEqual((s["host"], s["prefix"], s["token"], s["keys"], s["interval"]),
                         (CANARY_HOST, CANARY_PREFIX, CANARY_TOKEN, CANARY_KEYS, IV))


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
            af.connector(settings(), getaddrinfo=gai(["169.254.169.254"]))
        self.assertEqual(af.resolve(CANARY_HOST, gai(["93.184.216.34"])), "93.184.216.34")

    def test_resolution_failure(self):
        def gai(*a, **k):
            raise socket.gaierror("no such host " + CANARY_HOST)
        with self.assertRaises(af.Refused) as e:
            af.resolve(CANARY_HOST, gai)
        self.assertEqual(e.exception.key, "reach")


class Fetch(unittest.TestCase):
    def get(self, resp=None, raise_on=None, token=CANARY_TOKEN):
        g = Gatus({}, respond=(lambda path: resp) if resp else None, raise_on=raise_on)
        return af.get(settings(token=token), CANARY_PREFIX + "/x", g.connect), g

    def test_good_answer_and_headers(self):
        body, g = self.get(FakeResponse(200, b'{"a": 1}'))
        self.assertEqual(body, b'{"a": 1}')
        method, path, headers = g.requests[0]
        self.assertEqual(method, "GET")
        self.assertEqual(headers["Authorization"], "Bearer " + CANARY_TOKEN)
        self.assertEqual(headers["Accept-Encoding"], "identity")
        _, g = self.get(FakeResponse(200, b"{}"), token="")
        self.assertNotIn("Authorization", g.requests[0][2])

    def test_the_paths_requested(self):
        _, g, _ = run_with(both(results(n=10)))
        paths = [p for _, p, _ in g.requests]
        self.assertEqual(paths, [CANARY_PREFIX + "/api/v1/endpoints/" + k + "/statuses?page=1&pageSize=500"
                                 for k in CANARY_KEYS])

    def test_every_redirect_and_error_status_is_refused(self):
        for status in (301, 302, 303, 307, 308, 204, 304, 401, 403, 404, 500, 502):
            with self.assertRaises(af.Refused, msg=status):
                self.get(FakeResponse(status, b"{}", {"Content-Type": "application/json",
                                                     "Location": "http://" + CANARY_HOST + ":8080/"}))

    def test_type_encoding_and_size(self):
        for headers in ({"Content-Type": "text/html"}, {}, {"Content-Type": "application/json",
                                                           "Content-Encoding": "gzip"}):
            with self.assertRaises(af.Refused):
                self.get(FakeResponse(200, b"{}", headers))
        big = b" " * af.MAX_BODY + b"{}"
        for headers in ({"Content-Type": "application/json", "Content-Length": "10"},
                        {"Content-Type": "application/json"}):
            with self.assertRaises(af.Refused):
                self.get(FakeResponse(200, big, headers))
        body, _ = self.get(FakeResponse(200, b" " * (af.MAX_BODY - 2) + b"{}"))
        self.assertEqual(len(body), af.MAX_BODY)

    def test_a_full_page_fits_the_bound(self):
        body = json.dumps({"key": CANARY_KEYS[0], "results": results(n=af.PAGE_SIZE)}).encode()
        self.assertLess(len(body), af.MAX_BODY // 2)

    def test_network_errors_become_a_fixed_refusal(self):
        for where in ("request", "response"):
            with self.assertRaises(af.Refused) as e:
                self.get(FakeResponse(200, b"{}"), raise_on=where)
            self.assertEqual(e.exception.key, "reach")
            self.assertIsNone(e.exception.__cause__)
            self.assertNotIn(CANARY_HOST, str(e.exception))

    def test_no_proxy_is_used(self):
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


class Pages(unittest.TestCase):
    def test_page_shape_refusals(self):
        k = CANARY_KEYS[0]
        for bad in (b"not json", b"[" * 100000 + b"]" * 100000, b"[]",
                    json.dumps({"key": "other_key", "results": []}).encode(),
                    json.dumps({"key": k, "results": {}}).encode(),
                    json.dumps({"key": k, "results": results(n=af.PAGE_SIZE + 1)}).encode()):
            with self.assertRaises(af.Refused):
                af.parse_page(bad, k)
        self.assertEqual(af.parse_page(json.dumps({"key": k}).encode(), k), ([], 0))

    def test_times_with_offsets_and_fractions(self):
        t = af.parse_time("2026-12-08T22:00:00.123456789+10:00")
        self.assertEqual(t, dt.datetime(2026, 12, 8, 12, 0, 0, 123456, tzinfo=dt.timezone.utc))
        self.assertEqual(af.parse_time("2026-12-08T12:00:00Z"), dt.datetime(2026, 12, 8, 12, tzinfo=dt.timezone.utc))
        for bad in ("2026-12-08 12:00:00Z", "2026-12-08T12:00:00", "1733650000", None, 5,
                    "2026-12-08T12:00:00.1234567890Z", "2026-13-08T12:00:00Z"):
            self.assertIsNone(af.parse_time(bad), bad)
        # A checker in another time zone reads the same.
        a = build(both(results(n=3000, offset_hours=11)))
        b = build(both(results(n=3000)))
        self.assertEqual(measures(a), measures(b))

    def test_paging_back_to_what_is_kept(self):
        rs = results()
        rec, g, state = run_with(both(rs))
        self.assertEqual(rec["outcome"], "pass")
        self.assertEqual(len(g.requests), 2 * 18)
        later = NOW + dt.timedelta(minutes=5)
        rs2 = rs[1:] + results(n=1, end=later)
        rec, g, _ = run_with(both(rs2), now=later, state_dir=state)
        self.assertEqual(len(g.requests), 2)
        self.assertEqual(rec["outcome"], "pass")

    def test_page_count_is_bounded(self):
        rs = results(n=12000)
        g = Gatus(both(rs))
        af.fetch_key(settings(), CANARY_KEYS[0], None, NOW - dt.timedelta(days=365), g.connect)
        self.assertLessEqual(len(g.requests), af.MAX_PAGES)


class Greener(unittest.TestCase):
    """The record is never greener than the results."""

    def assert_honest(self, rec):
        self.assertEqual(VALIDATOR.check(rec, now=NOW + dt.timedelta(days=1), denylist=[]), [], rec)
        m = measures(rec)
        if rec["outcome"] == "pass":
            self.assertGreaterEqual(m["coverage"], 95)
            self.assertEqual(m["failed_checks"], 0)
            self.assertGreaterEqual(m["period_days"], 7)
        if m.get("checks_expected"):
            answered = m["checks"] - m["failed_checks"]
            self.assertLessEqual(m["availability"], answered / m["checks_expected"] * 100 + 1e-9)
            self.assertLessEqual(m["coverage"], 100)

    def test_full_month_all_answered_passes(self):
        rec = build(both(results()))
        self.assert_honest(rec)
        self.assertEqual(rec["outcome"], "pass")
        m = measures(rec)
        self.assertEqual((m["checks"], m["checks_expected"], m["availability"]), (17280, 17280, 100.0))
        self.assertTrue(rec["id"].startswith("external.availability."))
        self.assertEqual(rec["freshness"], {"limit_seconds": 900})

    def test_one_page_failing_fails_the_record(self):
        rec = build({CANARY_KEYS[0]: results(), CANARY_KEYS[1]: results(ok=lambda i: i not in (10, 11, 12))})
        self.assert_honest(rec)
        self.assertEqual(rec["outcome"], "fail")
        self.assertEqual(measures(rec)["longest_outage_minutes"], 15)
        self.assertEqual(rec["counts"]["fail"], 3)

    def test_one_page_with_gaps_is_not_a_pass(self):
        gappy = results()
        del gappy[100:1000]
        rec = build({CANARY_KEYS[0]: results(), CANARY_KEYS[1]: gappy})
        self.assert_honest(rec)
        self.assertEqual(rec["outcome"], "unknown")

    def test_a_page_with_no_results_is_not_a_pass(self):
        rec = build({CANARY_KEYS[0]: results(), CANARY_KEYS[1]: []})
        self.assert_honest(rec)
        self.assertEqual(rec["outcome"], "unknown")
        self.assertEqual(measures(rec)["checks_expected"], 2 * 8640)

    def test_success_must_be_exactly_true_or_false(self):
        for v in ("true", "false", 1, 0, None, "yes", [True]):
            rs = results(n=10)
            for r in rs:
                r["success"] = v
            body = json.dumps({"key": CANARY_KEYS[0], "results": rs}).encode()
            self.assertEqual(af.parse_page(body, CANARY_KEYS[0]), ([], 10), v)

    def test_duplicates_and_padding_collapse(self):
        rs = results(n=2100)
        padded = [dict(r) for r in rs] * 4
        rec = build(both(list(reversed(padded))))
        self.assert_honest(rec)
        self.assertEqual(measures(rec)["checks"], 2 * 2100)
        rs = results(n=100)
        rs.append(dict(rs[50], success=False))
        self.assertEqual(build(both(rs))["outcome"], "fail")

    def test_a_lying_interval_is_refused(self):
        rs = results(n=800)[::4]   # really every 1,200 s, configured as 300 s
        with self.assertRaises(af.Refused):
            build(both(rs))

    def test_empty_and_all_future_results(self):
        for rs in ([], results(n=50, end=NOW + dt.timedelta(days=2)),
                   results(n=50, end=NOW - dt.timedelta(days=40))):
            rec = build(both(rs))
            self.assert_honest(rec)
            self.assertEqual(rec["outcome"], "unknown")
            self.assertEqual(rec["measures"][0]["status"], "not measured")

    def test_a_short_history_says_what_it_covers(self):
        rec = build(both(results(n=288)))
        self.assert_honest(rec)
        self.assertEqual(rec["outcome"], "unknown")
        self.assertAlmostEqual(measures(rec)["period_days"], 1.0, places=1)

    def test_a_truncated_history_never_passes(self):
        outage = range(4000, 4300)
        full = results(ok=lambda i: i not in outage)
        self.assertEqual(build(both(full))["outcome"], "fail")
        for keep in (1, 12, 288, 288 * 6):
            rec = build(both(full[-keep:]))
            self.assert_honest(rec)
            self.assertNotEqual(rec["outcome"], "pass", keep)

    def test_exactly_the_minimum_period_passes(self):
        n = int(af.MIN_PASS_PERIOD.total_seconds() // IV) + 1
        rec = build(both(results(n=n)))
        self.assert_honest(rec)
        self.assertEqual(rec["outcome"], "pass")
        self.assertEqual(build(both(results(n=n - 1)))["outcome"], "unknown")

    def test_older_than_the_window_is_ignored(self):
        rec = build(both(results(n=8640 + 2000)))
        self.assertLessEqual(measures(rec)["period_days"], 30)

    def test_a_forgotten_failure_is_still_counted(self):
        # Gatus keeps only its newest results; a failure it later drops is
        # still in the fetcher's own copy.
        rs = results(n=3000, ok=lambda i: i != 2990)
        rec, _, state = run_with(both(rs))
        self.assertEqual(rec["outcome"], "fail")
        later = NOW + dt.timedelta(hours=1)
        rec, _, _ = run_with(both(results(n=100, end=later)), now=later, state_dir=state)
        self.assertEqual(rec["outcome"], "fail")

    def test_dense_checks_keep_the_state_small(self):
        # Gatus checking every 60 s while the interval is set to 300 s, five
        # keys, 30 days: one entry a slot, so the state stays well under the
        # unit's LimitFSIZE, and the outcome matches the same history at 300 s.
        keys = ["g_a", "g_b", "g_c", "g_d", "g_e"]
        dense = results(n=30 * 24 * 60, interval=60)
        d = tempfile.mkdtemp()
        state = os.path.join(d, "state")
        os.mkdir(state)
        out = os.path.join(d, "out")
        os.mkdir(out)
        kept = {}
        for k in keys:
            af.merge(kept, k, [(af.parse_time(r["timestamp"]), r["success"]) for r in dense], NOW, IV)
        s = dict(settings(keys=keys))
        af.save_state(state, s, kept)
        size = os.path.getsize(os.path.join(state, "history.json"))
        self.assertLess(size, 2 * 1024 * 1024 // 2, size)
        per = {k: [(dt.datetime.fromtimestamp(e, dt.timezone.utc), ok) for e, ok in kept[k].items()] for k in keys}
        rec = af.build_record(IV, per, NOW, "the server")
        ref = build({k: results() for k in keys})
        self.assertEqual(rec["outcome"], ref["outcome"])
        self.assertEqual(rec["outcome"], "pass")

    def test_pages_one_second_apart_stay_bounded(self):
        rs = results(n=af.PAGE_SIZE * af.MAX_PAGES, interval=1)
        rec, g, state = run_with(both(rs))
        self.assertNotEqual(rec["outcome"], "pass")
        self.assertLess(os.path.getsize(os.path.join(state, "history.json")), 10000)
        self.assertLessEqual(len(g.requests), 2 * af.MAX_PAGES)

    def test_a_failure_within_a_slot_wins(self):
        kept = {}
        t = NOW - dt.timedelta(seconds=10)
        af.merge(kept, "g_a", [(t, True), (t + dt.timedelta(seconds=5), False), (t + dt.timedelta(seconds=7), True)],
                 NOW, IV)
        self.assertEqual(list(kept["g_a"].values()), [False])

    def test_a_changed_interval_starts_afresh(self):
        _, _, state = run_with(both(results(n=3000)))
        self.assertEqual(af.load_state(state, dict(settings(), interval=600)), {})
        self.assertNotEqual(af.load_state(state, settings()), {})


class Canaries(unittest.TestCase):
    """No canary reaches the record, the kept state, stdout, stderr or an
    exception."""

    def run_main(self, gatus=None, getaddrinfo=None):
        d = tempfile.mkdtemp()
        out, state = os.path.join(d, "out"), os.path.join(d, "state")
        os.mkdir(out)
        os.mkdir(state)
        write_cred(d)
        o, e = io.StringIO(), io.StringIO()
        orig = af.run
        af.run = lambda path: orig(path, out_dir=out, state_dir=state, now=NOW,
                                   connect=None if getaddrinfo else gatus.connect,
                                   getaddrinfo=getaddrinfo or socket.getaddrinfo, validator=VALIDATOR)
        os.environ["CREDENTIALS_DIRECTORY"] = d
        try:
            with redirect_stdout(o), redirect_stderr(e):
                rc = af.main()
        finally:
            af.run = orig
            del os.environ["CREDENTIALS_DIRECTORY"]
        text = ""
        for name in os.listdir(out):
            with open(os.path.join(out, name)) as f:
                text += f.read()
        text += o.getvalue() + e.getvalue()
        for c in CANARIES:
            self.assertNotIn(c.lower(), text.lower(), f"canary {c!r} leaked")
        for word in ("latency", "duration", "hostname", "conditionResults", "Traceback"):
            self.assertNotIn(word, text)
        for name in os.listdir(state):
            with open(os.path.join(state, name)) as f:
                st = f.read()
            for c in (CANARY_HOST, CANARY_TOKEN, CANARY_PAGE_HOST, "203.0.113.77"):
                self.assertNotIn(c, st)
        return rc, text

    def test_good_run(self):
        rc, text = self.run_main(Gatus(both(results(n=2100))))
        self.assertEqual(rc, 0)
        self.assertIn('"external"', text)

    def test_every_failure(self):
        def gai_private(host, port, type=0):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.1", port))]

        def gai_fail(*a, **k):
            raise socket.gaierror(CANARY_HOST)
        cases = [Gatus({}, respond=lambda p: FakeResponse(302, b"{}", {"Location": CANARY_URL})),
                 Gatus({}, respond=lambda p: FakeResponse(200, b"<html>" + CANARY_HOST.encode(),
                                                          {"Content-Type": "text/html"})),
                 Gatus({}, respond=lambda p: FakeResponse(200, b"{" + CANARY_TOKEN.encode())),
                 Gatus({}, respond=lambda p: FakeResponse(200, json.dumps({"key": "x_y", "results": []}).encode())),
                 Gatus({CANARY_KEYS[0]: results(n=10)}),   # the second key answers 404
                 Gatus({}, raise_on="request"), Gatus({}, raise_on="response")]
        for g in cases:
            rc, text = self.run_main(g)
            self.assertEqual(rc, 1)
            self.assertIn(text.strip(), list(af.MSG.values()) + ["The availability fetch failed unexpectedly."])
        for gai in (gai_private, gai_fail):
            rc, _ = self.run_main(getaddrinfo=gai)
            self.assertEqual(rc, 1)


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
        rec = build(both(results()))
        af.check_record(rec, settings(), NOW, VALIDATOR)
        self.assertNotIn("http", json.dumps(rec))
        self.assertEqual(rec["source"], {"kind": "external", "name": "an independent availability checker",
                                         "version": None})
        self.assertEqual(rec["topic"], "availability")
        self.assertNotIn("category", rec)
        self.assertNotIn("supersedes", rec)

    def test_a_record_holding_a_secret_is_refused(self):
        for leak in (CANARY_HOST, CANARY_KEYS[1], CANARY_TOKEN):
            rec = build(both(results()))
            rec["subject"] = "Checked by " + leak
            with self.assertRaises(af.Refused):
                af.check_record(rec, settings(), NOW, VALIDATOR)

    def test_approved_words(self):
        rec = build(both(results()))
        self.assertEqual(rec["subject"], "The public pages, checked from outside the server.")
        self.assertEqual([m["label"] for m in rec["measures"]],
                         ["Period covered", "Checks expected", "Checks made", "Checks not answered",
                          "Share of expected checks made", "Share of expected checks answered",
                          "Longest run of checks not answered", "Check interval"])


class Write(unittest.TestCase):
    def test_atomic_0644_and_only_availability_json(self):
        d = tempfile.mkdtemp()
        af.write(build(both(results())), d)
        self.assertEqual(os.listdir(d), ["availability.json"])
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(d, "availability.json")).st_mode), 0o644)

    def test_state_is_private(self):
        _, _, state = run_with(both(results(n=10)))
        self.assertEqual(os.listdir(state), ["history.json"])
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(state, "history.json")).st_mode), 0o600)

    def test_failure_leaves_the_previous_file(self):
        d = tempfile.mkdtemp()
        af.write(build(both(results())), d)
        with open(os.path.join(d, "availability.json"), "rb") as f:
            before = f.read()
        os.chmod(d, 0o555)
        try:
            if os.access(d, os.W_OK):
                self.skipTest("running as root")
            with self.assertRaises(af.Refused):
                af.write(build(both(results(ok=lambda i: False))), d)
        finally:
            os.chmod(d, 0o755)
        with open(os.path.join(d, "availability.json"), "rb") as f:
            self.assertEqual(f.read(), before)
        self.assertEqual(os.listdir(d), ["availability.json"])

    def test_a_failed_run_writes_nothing(self):
        d = tempfile.mkdtemp()
        af.write(build(both(results())), d)
        with open(os.path.join(d, "availability.json"), "rb") as f:
            before = f.read()
        with self.assertRaises(af.Refused):
            af.run(write_cred(tempfile.mkdtemp()), out_dir=d, state_dir=tempfile.mkdtemp(), now=NOW,
                   connect=Gatus({}, respond=lambda p: FakeResponse(500, b"")).connect, validator=VALIDATOR)
        with open(os.path.join(d, "availability.json"), "rb") as f:
            self.assertEqual(f.read(), before)
        self.assertEqual(os.listdir(d), ["availability.json"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
