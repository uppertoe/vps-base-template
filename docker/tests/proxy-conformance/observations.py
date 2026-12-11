"""Implementation-blind ordinary observations from a local listener manifest and public CA."""
import http.client
import ipaddress
import re
import socket
import ssl
import time
import warnings

MAX_BODY = 65536
EXPECTED_CASES = frozenset([
    "exact", "exact-headers", "prefix-retained", "prefix-retained-headers",
    "prefix-stripped", "prefix-stripped-headers", "second-host", "second-host-headers",
    "unmatched-path", "unknown-http-host", "redirect", "redirect-original-baseline",
    "tls12", "tls13", "tls11-refused", "unavailable-headers", "unavailable-hsts", "unavailable-page",
])

def expected_headers(observation, baseline):
    headers = observation.get("headers", {})
    return all(headers.get(name) == [value] for name, value in baseline.items())

def generic_page(observation, forbidden_markers):
    body = observation.get("body", "")
    lowered = body.lower()
    return (observation.get("status") in (502, 503, 504)
            and bool(body.strip()) and observation.get("complete") is True
            and not any(word in lowered for word in
                        ("dial tcp", "connection refused", "stack trace", *forbidden_markers))
            and not re.search(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", body))

class TransportUnavailable(RuntimeError):
    """A constrained fixture socket cannot be established; never fall back."""


def fixture_socket(listeners, port, timeout=5):
    binding = listeners["binding"]
    device = binding["device"]
    if (not re.fullmatch(r"pc[a-f0-9]{12}", device) or type(binding["ifindex"]) is not int
            or binding["ifindex"] <= 0 or port not in (80, 443)):
        raise TransportUnavailable("Invalid fixture transport binding")
    sock = None
    try:
        if socket.if_nametoindex(device) != binding["ifindex"]:
            raise TransportUnavailable("Fixture device identity changed")
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, device.encode("ascii") + b"\0")
        if sock.getsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, 16).rstrip(b"\0") != device.encode("ascii"):
            raise TransportUnavailable("Fixture socket is not bound to its device")
        sock.bind((binding["source"], 0))
    except BaseException as error:
        if sock is not None:
            sock.close()
        if isinstance(error, (OSError, AttributeError)):
            raise TransportUnavailable("Cannot bind socket to the verified fixture device/source") from error
        raise
    try:
        sock.connect((listeners["address"], port))
        if (sock.getsockname()[0] != binding["source"]
                or socket.if_nametoindex(device) != binding["ifindex"]):
            raise TransportUnavailable("Fixture socket path changed")
        return sock
    except BaseException:
        sock.close()
        raise


class LocalHTTP(http.client.HTTPConnection):
    def __init__(self, listeners, port):
        super().__init__(listeners["address"], port, timeout=5)
        self.listeners = listeners

    def connect(self):
        self.sock = fixture_socket(self.listeners, self.port)


class LocalTLS(http.client.HTTPSConnection):
    def __init__(self, host, port, context, listeners):
        super().__init__(host, port=443, timeout=5, context=context)
        self.local_port = port
        self.listeners = listeners

    def connect(self):
        sock = fixture_socket(self.listeners, self.local_port)
        try:
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
        except BaseException:
            sock.close()
            raise

def request(host, path, port, ca=None, version=None, *, listeners):
    if not re.fullmatch(r"[a-z][a-z0-9-]*\.contract\.test", host):
        raise ValueError("Only fixed local fixture names are accepted")
    started = time.monotonic()
    if ca:
        context = ssl.create_default_context(cafile=str(ca))
        if version is not None:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", DeprecationWarning)
                context.minimum_version = context.maximum_version = version
        conn = LocalTLS(host, port, context, listeners)
    else:
        conn = LocalHTTP(listeners, port)
    result = {"host": host, "path": path, "method": "GET", "scheme": "https" if ca else "http"}
    try:
        conn.request("GET", path, headers={"Host": host, "Accept": "text/plain"})
        response = conn.getresponse()
        headers = {}
        for name, value in response.getheaders():
            headers.setdefault(name.lower(), []).append(value)
        body = response.read(MAX_BODY + 1)
        result.update(status=response.status, headers=headers, body_bytes=len(body),
                      body=body[:MAX_BODY].decode("utf-8", errors="replace"), complete=len(body) <= MAX_BODY)
        if not result["complete"]:
            result["error"] = "response body exceeded harness limit"
    except ssl.SSLError as error:
        result.update(error_kind="tls", tls_reason=error.reason, error=str(error))
    except (OSError, http.client.HTTPException) as error:
        result.update(error_kind="transport", error=str(error))
    finally:
        conn.close()
    result["elapsed_seconds"] = round(time.monotonic() - started, 4)
    return result

def tls_result(observation, legacy=False):
    if not legacy:
        return "pass" if observation.get("status") == 200 and not observation.get("error") else "fail"
    # A client-side inability to offer TLS 1.1 does not prove server refusal.
    if observation.get("tls_reason") == "TLSV1_ALERT_PROTOCOL_VERSION":
        return "pass"
    if observation.get("tls_reason") in ("NO_CIPHERS_AVAILABLE", "NO_PROTOCOLS_AVAILABLE", "UNSUPPORTED_PROTOCOL"):
        return "unsupported"
    return "fail"

def outcome(receipt):
    cases = receipt["cases"]
    incomplete = (bool(receipt.get("harness_error")) or len(cases) != len(EXPECTED_CASES)
                  or {row.get("name") for row in cases} != EXPECTED_CASES
                  or any(row["state"] not in ("pass", "fail") for row in cases))
    failed = (any(row["state"] == "fail" for row in cases)
              or any(row["state"] == "failed" for row in receipt["cleanup"]))
    return ("failed", 1) if failed else ("incomplete", 2) if incomplete else ("partial-slice-passed", 0)


CASE_CLAUSES = {name: "P1" for name in ("exact", "prefix-retained", "prefix-stripped", "second-host", "unmatched-path", "unknown-http-host")}
CASE_CLAUSES.update({name: "P2" for name in ("redirect", "tls12", "tls13", "tls11-refused", "unavailable-hsts")})
CASE_CLAUSES.update({name: "P8" for name in ("exact-headers", "prefix-retained-headers", "prefix-stripped-headers", "second-host-headers", "redirect-original-baseline", "unavailable-headers")})
CASE_CLAUSES["unavailable-page"] = "P9"


def coverage(cases):
    for row in cases:
        if row["name"] not in CASE_CLAUSES or row["clause"] != CASE_CLAUSES[row["name"]]:
            raise ValueError("Case is not mapped to its selected draft clause")
    if len({row["name"] for row in cases}) != len(cases):
        raise ValueError("Duplicate case result")
    return {"full_contract": "unverified", "selected_scope": "partial",
            "clauses": {f"P{n}": {"coverage": "partial" if n in (1, 2, 8, 9) else "unverified",
                                    "observed_cases": sum(row["clause"] == f"P{n}" for row in cases)}
                        for n in range(1, 13)}}


def failure_line(case):
    observed = case["observed"]
    return (f"{case['clause']} {case['property']}: {case['state'].upper()}; "
            f"observed status={observed.get('status', 'none')}, bytes={observed.get('body_bytes', 'unknown')}, "
            f"headers={observed.get('headers', {})}, error={observed.get('error', 'none')}; "
            f"reference={case['reference_pointer']}")


def observe(manifest, report):
    # This module sees only public listeners, expectations and opaque metadata.
    listeners = manifest["listeners"]
    if (manifest["schema"] != 1 or listeners.get("transport") != "owned-internal-ipv4"
            or manifest["domain"] != "contract.test"
            or type(listeners["http"]) is not int or listeners["http"] != 80
            or type(listeners["https"]) is not int or listeners["https"] != 443):
        raise ValueError("Only fixed internal fixture listeners are accepted")
    if type(listeners["address"]) is not str:
        raise ValueError("Fixture destination must be a literal IPv4 string")
    address = ipaddress.IPv4Address(listeners["address"])
    if not any(address in ipaddress.IPv4Network(block) for block in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
        raise ValueError("Fixture destination must be a declared internal IPv4 address")
    binding = listeners["binding"]
    source = ipaddress.IPv4Address(binding["source"])
    if not any(source in ipaddress.IPv4Network(block) for block in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
        raise ValueError("Fixture source must be a declared internal IPv4 address")
    expectations = manifest["expectations"]
    baseline = expectations["baseline"]
    report.update(cases=[], observations=[])

    def ask(name, row, scheme="https", version=None):
        got = request(row["host"] + "." + manifest["domain"], row["path"], listeners[scheme],
                      manifest["public_ca"] if scheme == "https" else None, version, listeners=listeners)
        got["name"] = name
        report["observations"].append(got)
        return got

    def record(name, state, property_text, got):
        report["cases"].append({"name": name, "clause": CASE_CLAUSES[name], "state": state,
            "property": property_text, "observed": {k: got[k] for k in ("status", "body_bytes", "headers", "error") if k in got},
            "reference_pointer": manifest["reference_pointer"]})

    # Readiness uses the same ordinary interface and retains the last sample.
    # A ready adapter process alone is not evidence its synthetic origin is ready.
    for attempt in range(30):
        first = expectations["routing"][0]
        ready = request(first["host"] + "." + manifest["domain"], first["path"], listeners["https"], manifest["public_ca"], listeners=listeners)
        report["readiness"] = {"attempts": attempt + 1, "last_observation": ready}
        if ready.get("status") == 200 and ready.get("body") == first["body"] and not ready.get("error"):
            break
        time.sleep(0.25)
    else:
        raise RuntimeError("Ordinary CA-validating readiness request did not reach its declared origin")

    for row in expectations["routing"]:
        got = ask(row["name"], row)
        record(row["name"], "pass" if got.get("status") == 200 and got.get("body") == row["body"] and not got.get("error") else "fail", "declared origin and path", got)
        record(row["name"] + "-headers", "pass" if got.get("status") == 200 and expected_headers(got, baseline) else "fail", "exact declared success-header baseline", got)
    row = expectations["unmatched"]
    got = ask("unmatched-path", row)
    record("unmatched-path", "pass" if got.get("status") == row["status"] and got.get("body") == row["body"] else "fail", "declared public missing-path response", got)
    got = ask("unknown-http-host", expectations["unknown"], "http")
    record("unknown-http-host", "pass" if 300 <= got.get("status", 0) < 500 and got.get("complete") and not any(mark in got.get("body", "") for mark in manifest["fixture_markers"]) else "fail", "unknown HTTP host returns no fixture origin", got)
    row = expectations["redirect"]
    got = ask("redirect", row, "http")
    record("redirect", "pass" if got.get("status") in (301, 302, 307, 308) and got.get("headers", {}).get("location") == [row["location"]] else "fail", "redirect preserves intended HTTPS origin and path", got)
    record("redirect-original-baseline", "pass" if got.get("status") in (301, 302, 307, 308) and expected_headers(got, baseline) else "fail", "original every-response baseline on HTTP redirect; scope revision separate", got)
    for version, name in ((ssl.TLSVersion.TLSv1_2, "tls12"), (ssl.TLSVersion.TLSv1_3, "tls13"), (ssl.TLSVersion.TLSv1_1, "tls11-refused")):
        got = ask(name, expectations["tls"], version=version)
        record(name, tls_result(got, name == "tls11-refused"), "CA-validated version negotiation; client inability is unsupported", got)
    got = ask("unavailable", expectations["unavailable"])
    record("unavailable-headers", "pass" if got.get("status") in (502, 503, 504) and expected_headers(got, baseline) else "fail", "declared baseline on HTTPS error", got)
    record("unavailable-hsts", "pass" if got.get("status") in (502, 503, 504) and got.get("headers", {}).get("strict-transport-security") == [baseline["strict-transport-security"]] else "fail", "HSTS on HTTPS error", got)
    record("unavailable-page", "pass" if generic_page(got, manifest["forbidden_error_markers"]) else "fail", "nonempty generic error page without specified internal fixture details (partial P9)", got)
    report["coverage"] = coverage(report["cases"])
