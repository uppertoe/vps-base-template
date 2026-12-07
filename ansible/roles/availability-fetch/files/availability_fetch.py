#!/usr/bin/python3 -I
"""availability-fetch: one evidence record from an independent availability checker.

Installed by the scaffold's availability-fetch role and run by
availability-fetch.service, as its own unprivileged user, every five minutes.
It fetches the checker's history over HTTPS, turns it into one
backbar.evidence/1 record with the topic availability, checks that record with
the examples repository's validate.py (a pinned copy installed beside this
file) and writes it atomically as
/var/lib/backbar-monitor/external-records/availability.json, which the Monitor
collector publishes. The collector itself never reaches the network.

The checker is never named. Its URL and token arrive as a systemd credential
(LoadCredential), never in the environment or on a command line, and nothing
from the URL, the token or the history's free text is copied into the record
or printed. On any failure the previous record is left as it was, a fixed
sentence is printed, and the run exits 1; the record then goes stale on
Monitor once its freshness limit passes, so a broken fetch never looks green.

The history it reads (backbar.availability-history/1):

    {"schema": "backbar.availability-history/1",
     "interval_seconds": 300,
     "checks": [{"at": "2026-12-08T10:00:00Z", "ok": true}, ...]}

Only "at", "ok" and "interval_seconds" are used. Every other field, such as a
latency, a target or an error, is ignored and never copied.
"""

import datetime as dt
import http.client
import importlib.util
import ipaddress
import json
import math
import os
import re
import socket
import ssl
import statistics
import sys
import tempfile
import urllib.parse

HISTORY_SCHEMA = "backbar.availability-history/1"
HERE = "/usr/local/lib/availability-fetch"
OUT_DIR = "/var/lib/backbar-monitor/external-records"
OUT_NAME = "availability.json"
CREDENTIAL = "availability"

MAX_BODY = 1 << 20          # 1 MiB
MAX_CHECKS = 20000
MIN_INTERVAL = 300          # 30 days at 300 s is 8,640 checks, within MAX_CHECKS
MAX_INTERVAL = 900
WINDOW = dt.timedelta(days=30)
FUTURE_SLACK = dt.timedelta(minutes=5)
PASS_COVERAGE = 0.95
# A pass needs at least this much history: a truncated history (the last
# hour, or the newest check alone) can hide an outage, so it is never a pass.
MIN_PASS_PERIOD = dt.timedelta(days=7)
TIMEOUT = 20
STRICT_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")

# Fixed messages: the only text this program prints. None of them carries a
# value from the URL, the token or the history.
MSG = {
    "config": "The availability checker's settings are missing or malformed.",
    "address": "The availability checker's address is not a public address, so it was not contacted.",
    "reach": "The availability checker could not be reached.",
    "answer": "The availability checker's answer was not valid.",
    "record": "The availability record could not be built or did not pass its checks.",
    "write": "The availability record could not be written.",
}


class Refused(Exception):
    """A failure with one of the fixed messages above, by key."""

    def __init__(self, key):
        super().__init__(key)
        self.key = key


# --------------------------------------------------------------- the settings

def parse_url(url):
    """The checker's URL, accepted only as https://host[:443]/path with no
    user, query or fragment. Returns (host, path)."""
    if not isinstance(url, str) or len(url) > 2048 or any(c.isspace() for c in url):
        raise Refused("config")
    try:
        u = urllib.parse.urlsplit(url)
        port = u.port
    except ValueError:
        raise Refused("config") from None
    if (u.scheme != "https" or not u.hostname or u.username is not None or u.password is not None
            or u.query or u.fragment or "?" in url or "#" in url or port not in (None, 443)):
        raise Refused("config")
    return u.hostname, (u.path or "/")


def read_settings(path):
    """The credential: a JSON object with url, an optional token and the
    scope's name. Read from the file systemd hands over, never the
    environment."""
    try:
        with open(path, encoding="utf-8") as f:
            s = json.load(f)
    except (OSError, ValueError, RecursionError):
        raise Refused("config") from None
    if not isinstance(s, dict) or set(s) - {"url", "token", "scope_name"}:
        raise Refused("config")
    token = s.get("token") or ""
    if (not isinstance(token, str) or len(token) > 4096 or (token and len(token) < 16)
            or not all(0x21 <= ord(c) <= 0x7e for c in token)):
        raise Refused("config")
    name = s.get("scope_name") or "the server"
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9 ,'()-]{1,59}", name):
        raise Refused("config")
    host, path_ = parse_url(s.get("url"))
    return {"url": s["url"], "host": host, "path": path_, "token": token, "scope_name": name}


# ------------------------------------------------------------------ the fetch

def public_address(addr):
    """True only for a global unicast address: never loopback, private,
    link-local, shared, multicast, reserved or unspecified."""
    try:
        ip = ipaddress.ip_address(addr.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not (ip.is_multicast or ip.is_reserved or ip.is_loopback
                                 or ip.is_link_local or ip.is_private or ip.is_unspecified)


def resolve(host, getaddrinfo=socket.getaddrinfo):
    """The host's addresses, all of which must be public; one is returned."""
    try:
        infos = getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        raise Refused("reach") from None
    addrs = [i[4][0] for i in infos]
    if not addrs:
        raise Refused("reach")
    if not all(public_address(a) for a in addrs):
        raise Refused("address")
    return addrs[0]


class PinnedHTTPSConnection(http.client.HTTPSConnection):
    """An HTTPS connection to an address already checked, with the host's
    name for SNI and certificate checking. http.client follows no redirect
    and reads no proxy setting."""

    def __init__(self, host, address, **kw):
        super().__init__(host, 443, timeout=TIMEOUT, context=ssl.create_default_context(), **kw)
        self._address = address

    def connect(self):
        sock = socket.create_connection((self._address, 443), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def fetch(settings, connect=None, getaddrinfo=socket.getaddrinfo):
    """The history's bytes. Any redirect, any status but 200, a type that is
    not JSON or a body over 1 MiB is refused."""
    if connect is None:
        address = resolve(settings["host"], getaddrinfo)

        def connect():
            return PinnedHTTPSConnection(settings["host"], address)
    headers = {"Accept": "application/json", "Accept-Encoding": "identity",
               "User-Agent": "availability-fetch", "Connection": "close"}
    if settings["token"]:
        headers["Authorization"] = "Bearer " + settings["token"]
    conn = None
    try:
        conn = connect()
        conn.request("GET", settings["path"], headers=headers)
        resp = conn.getresponse()
        if resp.status != 200:
            raise Refused("answer")
        ctype = (resp.getheader("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ctype != "application/json":
            raise Refused("answer")
        if (resp.getheader("Content-Encoding") or "identity").strip().lower() != "identity":
            raise Refused("answer")
        body = resp.read(MAX_BODY + 1)
        if len(body) > MAX_BODY:
            raise Refused("answer")
        return body
    except Refused:
        raise
    except Exception:  # noqa: BLE001 - the text of a network error can name the host
        raise Refused("reach") from None
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass


# ----------------------------------------------------------------- the record

def parse_time(s):
    if not isinstance(s, str) or not STRICT_TIME.fullmatch(s):
        return None
    try:
        return dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None


def iso(t):
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_history(body):
    try:
        h = json.loads(body)
    except (ValueError, RecursionError, UnicodeDecodeError):
        raise Refused("answer") from None
    if not isinstance(h, dict) or h.get("schema") != HISTORY_SCHEMA:
        raise Refused("answer")
    iv = h.get("interval_seconds")
    if isinstance(iv, bool) or not isinstance(iv, int) or not MIN_INTERVAL <= iv <= MAX_INTERVAL:
        raise Refused("answer")
    checks = h.get("checks")
    if not isinstance(checks, list) or len(checks) > MAX_CHECKS:
        raise Refused("answer")
    return iv, checks


def clean_checks(checks, interval, now):
    """The checks in the window, as sorted (time, ok) pairs. A check counts
    only with a strict UTC time and ok exactly true or false; anything else is
    dropped, so its slot is counted as not checked. Checks closer together
    than half the interval are one check, failed if any of them failed."""
    start = now - WINDOW
    pairs = []
    for c in checks:
        if not isinstance(c, dict):
            continue
        t = parse_time(c.get("at"))
        ok = c.get("ok")
        if t is None or not (ok is True or ok is False):
            continue
        if t > now + FUTURE_SLACK or t < start:
            continue
        pairs.append((t, ok))
    pairs.sort(key=lambda p: p[0])
    out = []
    half = dt.timedelta(seconds=interval / 2)
    for t, ok in pairs:
        if out and t - out[-1][0] < half:
            if not ok:
                out[-1] = (out[-1][0], False)
            continue
        out.append((t, ok))
    return out


def measure(name, label, unit, value=None, reason=None):
    if value is None:
        return {"name": name, "label": label, "unit": unit, "value": None,
                "status": "not measured", "reason": reason}
    return {"name": name, "label": label, "unit": unit, "value": value, "status": "measured"}


def build_record(interval, checks, now, scope_name):
    """One backbar.evidence/1 record from the cleaned checks."""
    pairs = clean_checks(checks, interval, now)
    if len(pairs) >= 3:
        gaps = [(b[0] - a[0]).total_seconds() for a, b in zip(pairs, pairs[1:])]
        # A checker claiming a long interval would make few checks look
        # complete; the spacing it really used must match what it claims.
        if statistics.median(gaps) > 1.5 * interval:
            raise Refused("answer")
    base = {
        "schema": "backbar.evidence/1",
        "subject": "The public pages, checked from outside the server.",
        "topic": "availability",
        "source": {"kind": "external", "name": "an independent availability checker", "version": None},
        "scope": {"kind": "server", "name": scope_name, "environment": "production", "traffic": "synthetic"},
        "release": {"component": "server", "version": None, "commit": None},
        "method": ("An independent availability checker, run away from the server, asks for the public "
                   "pages at a fixed interval and records whether every one answered. The figures cover "
                   "the period shown, at most the last 30 days; a check that is missing from the "
                   "checker's history counts as not checked, never as answered."),
        "freshness": {"limit_seconds": max(3 * interval, 900)},
        "evidence": [{"label": "The checker's history",
                      "withheld": "The checker runs independently of the server and is not named."}],
    }
    if not pairs:
        rec = dict(base, id="external.availability." + now.strftime("%Y-%m-%d"), observed_at=iso(now), outcome="unknown",
                   reason="The availability checker's history holds no checks for the last 30 days.")
        rec["measures"] = [measure("checks", "Checks", "", None,
                                   "The checker's history holds no checks for the last 30 days.")]
        return rec

    first, newest = pairs[0][0], pairs[-1][0]
    answered = sum(1 for _, ok in pairs if ok)
    failed = len(pairs) - answered
    expected = int((newest - first).total_seconds() // interval) + 1
    expected = max(expected, len(pairs))
    coverage = len(pairs) / expected
    longest, run = 0, 0
    for _, ok in pairs:
        run = 0 if ok else run + 1
        longest = max(longest, run)
    days = (newest - first).total_seconds() / 86400

    if failed:
        outcome = "fail"
    elif coverage >= PASS_COVERAGE and newest - first >= MIN_PASS_PERIOD:
        outcome = "pass"
    else:
        outcome = "unknown"
    rec = dict(base, id="external.availability." + newest.strftime("%Y-%m-%d"), observed_at=iso(newest), outcome=outcome)
    if outcome == "unknown" and newest - first < MIN_PASS_PERIOD:
        rec["reason"] = ("Every check that was made answered, but the checker's history covers less than "
                         "seven days, which is too short to call the server available.")
    elif outcome == "unknown":
        rec["reason"] = ("Every check that was made answered, but too many checks are missing from the "
                         "checker's history to call the period available.")
    else:
        rec["counts"] = {"pass": answered, "fail": failed, "error": 0,
                         "not_checked": expected - len(pairs), "not_applicable": 0, "accepted_exception": 0}
    rec["measures"] = [
        measure("period_days", "Period covered", "days", round(days, 1)),
        measure("checks_expected", "Checks expected", "", expected),
        measure("checks", "Checks made", "", len(pairs)),
        measure("failed_checks", "Checks not answered", "", failed),
        measure("coverage", "Share of expected checks made", "%", math.floor(coverage * 1000) / 10),
        measure("availability", "Share of expected checks answered", "%",
                math.floor(answered / expected * 1000) / 10),
        measure("longest_outage_minutes", "Longest run of checks not answered", "minutes",
                longest * interval // 60),
        measure("check_interval_seconds", "Check interval", "seconds", interval),
    ]
    return rec


# ------------------------------------------------------------ checks and write

def load_validator(here=HERE):
    spec = importlib.util.spec_from_file_location("backbar_validate", os.path.join(here, "validate.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def check_record(rec, settings, now, validator):
    """The record passes validate.py with the URL, its host and the token on
    the deny-list, and no part of them appears in it at all."""
    secrets = [s for s in (settings["url"], settings["host"], settings["token"]) if s]
    try:
        problems = validator.check(rec, now=now, denylist=secrets)
    except Exception:  # noqa: BLE001
        raise Refused("record") from None
    text = json.dumps(rec)
    if problems or any(s.lower() in text.lower() for s in secrets):
        raise Refused("record")


def write(rec, out_dir=OUT_DIR):
    """Write availability.json atomically, 0644; on failure the previous file
    is untouched and no temporary file is left."""
    data = (json.dumps(rec, indent=1, sort_keys=True) + "\n").encode()
    fd, tmp = None, None
    try:
        fd, tmp = tempfile.mkstemp(prefix=".availability-", dir=out_dir)
        os.fchmod(fd, 0o644)
        os.write(fd, data)
        os.fsync(fd)
        os.close(fd)
        fd = None
        os.replace(tmp, os.path.join(out_dir, OUT_NAME))
        tmp = None
        dfd = os.open(out_dir, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        raise Refused("write") from None
    finally:
        if fd is not None:
            os.close(fd)
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def run(cred_path, out_dir=OUT_DIR, now=None, connect=None, getaddrinfo=socket.getaddrinfo, validator=None):
    now = now or dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    settings = read_settings(cred_path)
    body = fetch(settings, connect=connect, getaddrinfo=getaddrinfo)
    interval, checks = load_history(body)
    try:
        rec = build_record(interval, checks, now, settings["scope_name"])
    except Refused:
        raise
    except Exception:  # noqa: BLE001
        raise Refused("record") from None
    check_record(rec, settings, now, validator or load_validator())
    write(rec, out_dir)
    return rec


def main():
    cred_dir = os.environ.get("CREDENTIALS_DIRECTORY", "")
    try:
        if not cred_dir:
            raise Refused("config")
        run(os.path.join(cred_dir, CREDENTIAL))
    except Refused as e:
        print(MSG[e.key], file=sys.stderr)
        return 1
    except BaseException:  # noqa: BLE001 - never a traceback: it could name the checker
        print("The availability fetch failed unexpectedly.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
