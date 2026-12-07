#!/usr/bin/python3 -I
"""availability-fetch: one evidence record from an independent Gatus checker.

Installed by the scaffold's availability-fetch role and run by
availability-fetch.service, as its own unprivileged user, every five minutes.
It reads the checker's results for each public page from Gatus's status API
(GET <base>/api/v1/endpoints/<key>/statuses), keeps its own 30-day copy of
them, turns them into one backbar.evidence/1 record with the topic
availability, checks that record with the examples repository's validate.py
(a pinned copy installed beside this file) and writes it atomically as
/var/lib/backbar-monitor/external-records/availability.json, which the
Monitor collector publishes. The collector itself never reaches the network.

The checker is never named. Its base URL, token and endpoint keys arrive as a
systemd credential (LoadCredential), never in the environment or on a command
line, and nothing from them or from the checker's answers other than each
result's time and success is kept, copied or printed. On any failure the
previous record is left as it was, a fixed sentence is printed, and the run
exits 1; the record then goes stale on Monitor once its freshness limit
passes, so a broken fetch never looks green.

Gatus keeps only its newest results (storage.maximum-number-of-results), so
the fetcher keeps its own copy in /var/lib/availability-fetch: a failure the
checker later forgets is still counted for 30 days.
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

HERE = "/usr/local/lib/availability-fetch"
OUT_DIR = "/var/lib/backbar-monitor/external-records"
OUT_NAME = "availability.json"
STATE_DIR = "/var/lib/availability-fetch"
STATE_NAME = "history.json"
STATE_SCHEMA = "availability-fetch-state/1"
CREDENTIAL = "availability"

MAX_BODY = 1 << 20          # 1 MiB, for every answer
PAGE_SIZE = 500
MAX_PAGES = 20              # 10,000 results a page key: 30 days at 300 s is 8,640
MAX_KEYS = 5
MIN_INTERVAL = 300
MAX_INTERVAL = 900
WINDOW = dt.timedelta(days=30)
FUTURE_SLACK = dt.timedelta(minutes=5)
PASS_COVERAGE = 0.95
# A pass needs at least this much history for every page: a truncated
# history (the last hour, or the newest check alone) can hide an outage.
MIN_PASS_PERIOD = dt.timedelta(days=7)
TIMEOUT = 20
KEY_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,59}_[a-z0-9][a-z0-9-]{0,59}")
GO_TIME = re.compile(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(\.\d{1,9})?(Z|[+-]\d{2}:\d{2})")

# Fixed messages: the only text this program prints. None of them carries a
# value from the settings or the checker's answers.
MSG = {
    "config": "The availability checker's settings are missing or malformed.",
    "address": "The availability checker's address is not a public address, so it was not contacted.",
    "reach": "The availability checker could not be reached.",
    "answer": "The availability checker's answer was not valid.",
    "record": "The availability record could not be built or did not pass its checks.",
    "write": "The availability record could not be written.",
}

# The record's words, approved by the owner on 2026-12-08.
SUBJECT = "The public pages, checked from outside the server."
METHOD = ("An independent availability checker, run away from the server, asks for the public pages at a "
          "fixed interval and records whether every one answered. The figures cover the period shown, at "
          "most the last 30 days; a check that is missing from the checker's history counts as not "
          "checked, never as answered.")
# The reasons for an unknown result: placeholders awaiting the owner.
REASON_EMPTY = "The availability checker's history holds no checks for the last 30 days."
REASON_SHORT = ("Every check that was made answered, but the checker's history covers less than seven days, "
                "which is too short to call the server available.")
REASON_GAPS = ("Every check that was made answered, but too many checks are missing from the checker's "
               "history to call the period available.")


class Refused(Exception):
    """A failure with one of the fixed messages above, by key."""

    def __init__(self, key):
        super().__init__(key)
        self.key = key


# --------------------------------------------------------------- the settings

def parse_url(url):
    """The checker's base URL, accepted only as https://host[:443][/prefix]
    with no user, query or fragment. Returns (host, path prefix)."""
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
    return u.hostname, u.path.rstrip("/")


def read_settings(path):
    """The credential: a JSON object with url, an optional token, the Gatus
    endpoint keys, the check interval and the scope's name. Read from the
    file systemd hands over, never the environment."""
    try:
        with open(path, encoding="utf-8") as f:
            s = json.load(f)
    except (OSError, ValueError, RecursionError):
        raise Refused("config") from None
    if not isinstance(s, dict) or set(s) - {"url", "token", "scope_name", "keys", "interval_seconds"}:
        raise Refused("config")
    token = s.get("token") or ""
    if (not isinstance(token, str) or len(token) > 4096 or (token and len(token) < 16)
            or not all(0x21 <= ord(c) <= 0x7e for c in token)):
        raise Refused("config")
    name = s.get("scope_name") or "the server"
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9 ,'()-]{1,59}", name):
        raise Refused("config")
    keys = s.get("keys")
    if (not isinstance(keys, list) or not 1 <= len(keys) <= MAX_KEYS or len(set(map(str, keys))) != len(keys)
            or not all(isinstance(k, str) and KEY_RE.fullmatch(k) for k in keys)):
        raise Refused("config")
    iv = s.get("interval_seconds")
    if isinstance(iv, bool) or not isinstance(iv, int) or not MIN_INTERVAL <= iv <= MAX_INTERVAL:
        raise Refused("config")
    host, prefix = parse_url(s.get("url"))
    return {"url": s["url"], "host": host, "prefix": prefix, "token": token, "scope_name": name,
            "keys": keys, "interval": iv}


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


def connector(settings, getaddrinfo=socket.getaddrinfo):
    """A function that opens a connection to the checker's one checked
    address, resolved once per run."""
    address = resolve(settings["host"], getaddrinfo)
    return lambda: PinnedHTTPSConnection(settings["host"], address)


def get(settings, path, connect):
    """One GET. Any redirect, any status but 200, a type that is not JSON,
    a compressed answer or a body over 1 MiB is refused."""
    headers = {"Accept": "application/json", "Accept-Encoding": "identity",
               "User-Agent": "availability-fetch", "Connection": "close"}
    if settings["token"]:
        headers["Authorization"] = "Bearer " + settings["token"]
    conn = None
    try:
        conn = connect()
        conn.request("GET", path, headers=headers)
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


def parse_time(s):
    """A Go RFC 3339 time (Gatus's timestamp), with an optional fraction and
    an offset, as an aware UTC datetime; anything else is None."""
    if not isinstance(s, str):
        return None
    m = GO_TIME.fullmatch(s)
    if not m:
        return None
    frac = (m.group(2) or ".0")[1:7].ljust(6, "0")
    off = "+00:00" if m.group(3) == "Z" else m.group(3)
    try:
        t = dt.datetime.fromisoformat(m.group(1) + "." + frac + off)
    except ValueError:
        return None
    return t.astimezone(dt.timezone.utc)


def parse_page(body, key):
    """The (time, success) pairs in one page of Gatus's answer for one key.
    Only each result's timestamp and success are read; a result whose success
    is not exactly true or false, or whose time does not parse, is dropped,
    so its slot counts as not checked."""
    try:
        doc = json.loads(body)
    except (ValueError, RecursionError, UnicodeDecodeError):
        raise Refused("answer") from None
    if not isinstance(doc, dict) or doc.get("key") != key:
        raise Refused("answer")
    results = doc.get("results")
    if results is None:
        results = []
    if not isinstance(results, list) or len(results) > PAGE_SIZE:
        raise Refused("answer")
    out = []
    for r in results:
        if not isinstance(r, dict):
            continue
        t = parse_time(r.get("timestamp"))
        ok = r.get("success")
        if t is None or not (ok is True or ok is False):
            continue
        out.append((t, ok))
    return out, len(results)


def fetch_key(settings, key, known_newest, now, connect):
    """The key's results back to what is already kept (or 30 days), newest
    page first, at most MAX_PAGES pages."""
    path = settings["prefix"] + "/api/v1/endpoints/" + urllib.parse.quote(key, safe="") + "/statuses"
    out = []
    for page in range(1, MAX_PAGES + 1):
        body = get(settings, f"{path}?page={page}&pageSize={PAGE_SIZE}", connect)
        pairs, n = parse_page(body, key)
        out.extend(pairs)
        if n < PAGE_SIZE or not pairs:
            break
        oldest = min(t for t, _ in pairs)
        if oldest < now - WINDOW or (known_newest is not None and oldest <= known_newest):
            break
    return out


# ------------------------------------------------------------------ the state

def load_state(state_dir, settings):
    """The kept results, {key: {epoch: ok}}, for the configured keys and
    interval only; anything unreadable is started afresh."""
    try:
        with open(os.path.join(state_dir, STATE_NAME), encoding="utf-8") as f:
            s = json.load(f)
        if s.get("schema") != STATE_SCHEMA or s.get("interval") != settings["interval"]:
            return {}
        out = {}
        for k in settings["keys"]:
            rows = s.get("keys", {}).get(k, [])
            out[k] = {}
            for e, o in rows:
                if isinstance(e, int) and o in (0, 1):
                    slot = e // settings["interval"] * settings["interval"]
                    out[k][slot] = out[k].get(slot, True) and bool(o)
        return out
    except (OSError, ValueError, RecursionError, TypeError, AttributeError):
        return {}


def merge(kept, key, pairs, now, interval):
    """Fold fetched results into the kept ones, one entry per interval slot
    (keyed by the slot's start), a failure in a slot winning over a success;
    anything outside the window is dropped. A checker that checks more often
    than its interval therefore never grows the copy past one entry a slot."""
    k = kept.setdefault(key, {})
    for t, ok in pairs:
        e = int(t.timestamp()) // interval * interval
        k[e] = k.get(e, True) and ok
    lo, hi = (now - WINDOW).timestamp(), (now + FUTURE_SLACK).timestamp()
    for e in [e for e in k if not lo <= e <= hi]:
        del k[e]


def atomic_write(path, data, mode):
    d = os.path.dirname(path)
    fd, tmp = None, None
    try:
        fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=d)
        os.fchmod(fd, mode)
        os.write(fd, data)
        os.fsync(fd)
        os.close(fd)
        fd = None
        os.replace(tmp, path)
        tmp = None
        dfd = os.open(d, os.O_RDONLY | os.O_DIRECTORY)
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


def save_state(state_dir, settings, kept):
    doc = {"schema": STATE_SCHEMA, "interval": settings["interval"],
           "keys": {k: sorted([e, int(o)] for e, o in kept.get(k, {}).items()) for k in settings["keys"]}}
    atomic_write(os.path.join(state_dir, STATE_NAME), json.dumps(doc, separators=(",", ":")).encode(), 0o600)


# ----------------------------------------------------------------- the record

def iso(t):
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def clean(pairs, interval, now):
    """Sorted (time, ok) pairs in the window. Checks closer together than
    half the interval are one check, failed if any of them failed."""
    start = now - WINDOW
    pairs = sorted((t, ok) for t, ok in pairs if start <= t <= now + FUTURE_SLACK)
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


def build_record(interval, per_key, now, scope_name):
    """One backbar.evidence/1 record from each page's checks. Every page is
    judged on its own and the record takes the worst: a pass needs every page
    to have at least seven days of history, 95 per cent of its expected
    checks and no failure."""
    base = {
        "schema": "backbar.evidence/1",
        "subject": SUBJECT,
        "topic": "availability",
        "source": {"kind": "external", "name": "an independent availability checker", "version": None},
        "scope": {"kind": "server", "name": scope_name, "environment": "production", "traffic": "synthetic"},
        "release": {"component": "server", "version": None, "commit": None},
        "method": METHOD,
        "freshness": {"limit_seconds": max(3 * interval, 900)},
        "evidence": [{"label": "The checker's history",
                      "withheld": "The checker runs independently of the server and is not named."}],
    }
    stats = []
    for key, pairs in per_key.items():
        p = clean(pairs, interval, now)
        if len(p) >= 3:
            gaps = [(b[0] - a[0]).total_seconds() for a, b in zip(p, p[1:])]
            # The checker's real spacing must match the interval it is set to,
            # or few checks would look complete.
            if statistics.median(gaps) > 1.5 * interval:
                raise Refused("answer")
        stats.append(p)
    if not stats or all(not p for p in stats):
        rec = dict(base, id="external.availability." + now.strftime("%Y-%m-%d"), observed_at=iso(now),
                   outcome="unknown", reason=REASON_EMPTY)
        rec["measures"] = [measure("checks", "Checks made", "", None, REASON_EMPTY)]
        return rec

    full = [p for p in stats if p]
    span = max((p[-1][0] - p[0][0]).total_seconds() for p in full)
    per = []
    for p in stats:
        if not p:
            # A page with no checks at all: every slot the others cover is missing.
            per.append({"expected": int(span // interval) + 1, "made": 0, "failed": 0, "longest": 0,
                        "period": dt.timedelta(0), "newest": None})
            continue
        expected = max(int((p[-1][0] - p[0][0]).total_seconds() // interval) + 1, len(p))
        longest, run = 0, 0
        for _, ok in p:
            run = 0 if ok else run + 1
            longest = max(longest, run)
        per.append({"expected": expected, "made": len(p), "failed": sum(1 for _, ok in p if not ok),
                    "longest": longest, "period": p[-1][0] - p[0][0], "newest": p[-1][0]})

    expected = sum(x["expected"] for x in per)
    made = sum(x["made"] for x in per)
    failed = sum(x["failed"] for x in per)
    answered = made - failed
    period = min(x["period"] for x in per)
    newest = min(x["newest"] for x in per if x["newest"] is not None)
    short = any(x["period"] < MIN_PASS_PERIOD for x in per)
    gappy = any(x["made"] < PASS_COVERAGE * x["expected"] for x in per)

    if failed:
        outcome = "fail"
    elif not short and not gappy:
        outcome = "pass"
    else:
        outcome = "unknown"
    rec = dict(base, id="external.availability." + newest.strftime("%Y-%m-%d"), observed_at=iso(newest),
               outcome=outcome)
    if outcome == "unknown":
        rec["reason"] = REASON_SHORT if short else REASON_GAPS
    else:
        rec["counts"] = {"pass": answered, "fail": failed, "error": 0, "not_checked": expected - made,
                         "not_applicable": 0, "accepted_exception": 0}
    rec["measures"] = [
        measure("period_days", "Period covered", "days", round(period.total_seconds() / 86400, 1)),
        measure("checks_expected", "Checks expected", "", expected),
        measure("checks", "Checks made", "", made),
        measure("failed_checks", "Checks not answered", "", failed),
        measure("coverage", "Share of expected checks made", "%", math.floor(made / expected * 1000) / 10),
        measure("availability", "Share of expected checks answered", "%",
                math.floor(answered / expected * 1000) / 10),
        measure("longest_outage_minutes", "Longest run of checks not answered", "minutes",
                max(x["longest"] for x in per) * interval // 60),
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
    """The record passes validate.py with the URL, its host, the token and
    the endpoint keys on the deny-list, and none of them appears in it."""
    secrets = [s for s in [settings["url"], settings["host"], settings["token"]] + list(settings["keys"]) if s]
    try:
        problems = validator.check(rec, now=now, denylist=secrets)
    except Exception:  # noqa: BLE001
        raise Refused("record") from None
    text = json.dumps(rec).lower()
    if problems or any(s.lower() in text for s in secrets):
        raise Refused("record")


def write(rec, out_dir=OUT_DIR):
    """Write availability.json atomically, 0644; on failure the previous file
    is untouched and no temporary file is left."""
    atomic_write(os.path.join(out_dir, OUT_NAME), (json.dumps(rec, indent=1, sort_keys=True) + "\n").encode(), 0o644)


def run(cred_path, out_dir=OUT_DIR, state_dir=STATE_DIR, now=None, connect=None,
        getaddrinfo=socket.getaddrinfo, validator=None):
    now = now or dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    settings = read_settings(cred_path)
    if connect is None:
        connect = connector(settings, getaddrinfo)
    kept = load_state(state_dir, settings)
    for key in settings["keys"]:
        known = kept.get(key)
        newest = dt.datetime.fromtimestamp(max(known), dt.timezone.utc) if known else None
        merge(kept, key, fetch_key(settings, key, newest, now, connect), now, settings["interval"])
    save_state(state_dir, settings, kept)
    per_key = {k: [(dt.datetime.fromtimestamp(e, dt.timezone.utc), ok) for e, ok in kept.get(k, {}).items()]
               for k in settings["keys"]}
    try:
        rec = build_record(settings["interval"], per_key, now, settings["scope_name"])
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
