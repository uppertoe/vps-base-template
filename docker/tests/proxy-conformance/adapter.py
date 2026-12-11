"""The sole reference adapter: translate neutral public fixtures using real Machine code."""
import errno
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import ssl
import subprocess
import time
import uuid
from urllib.parse import urlsplit
from native import controller_environment, daemon_peer, daemon_information, fixture_target, bridge_binding, require_unused_bridge, UnsupportedEnvironment
from observations import TransportUnavailable, fixture_socket

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
LABEL = "org.backbar.proxy-conformance"
MAX_BODY = 65536
MAX_PUBLIC_FILE = 65536
PUBLIC_CA = "/data/caddy/pki/authorities/local/root.crt"
ASSEMBLED_CONFIG = "/tmp/Caddyfile"


class InvalidPublicFile(ValueError):
    """A bounded fixture export cannot be accepted as public data."""


def public_read_failure(error, path):
    if isinstance(error, InvalidPublicFile):
        return "invalid-public-file"
    if isinstance(error, subprocess.CalledProcessError):
        message = (error.stderr or "").strip()
        for detail, label in (("No such file or directory", "file-missing"),
                              ("Permission denied", "permission-denied")):
            if message == f"head: {path}: {detail}":
                return label
    return "read-failed"


def validate_public_ca(certificate):
    if not re.fullmatch(r"-----BEGIN CERTIFICATE-----\n[A-Za-z0-9+/=\n]+-----END CERTIFICATE-----\n?", certificate):
        raise InvalidPublicFile("Public CA export is not a single PEM certificate")
    try:
        ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT).load_verify_locations(cadata=certificate)
    except ssl.SSLError:
        raise InvalidPublicFile("Public CA export is not a valid certificate") from None

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def pinned_image(text):
    values = re.findall(r"^\s*image:\s*(caddy:[^\s]+@sha256:[0-9a-f]{64})\s*$", text, re.M)
    if len(values) != 2 or len(set(values)) != 1:
        raise ValueError("Expected matching immutable Caddy and initializer references")
    return values[0]

def strip_snippet(text):
    found = re.findall(r"^\(strip_public\) \{\n[^}]*^\}", text, re.M)
    if len(found) != 1:
        raise ValueError("The real public-strip snippet changed; review the fixture")
    return found[0]

def mapped_port(inspect, port):
    mappings = inspect["NetworkSettings"]["Ports"][f"{port}/tcp"]
    if len(mappings) != 1 or mappings[0]["HostIp"] != "127.0.0.1":
        raise ValueError("Fixture port is not exclusively loopback-bound")
    result = int(mappings[0]["HostPort"])
    if not 1024 <= result <= 65535:
        raise ValueError("Unexpected fixture host port")
    return result



def safe_bindings(bindings):
    if bindings is None:
        return None
    if not isinstance(bindings, list):
        return "invalid"
    result = []
    for item in bindings[:8]:
        if not isinstance(item, dict):
            result.append({"HostIp": "invalid", "HostPort": "invalid"})
            continue
        address, port = item.get("HostIp"), item.get("HostPort")
        try:
            ipaddress.ip_address(address)
            address = str(address)
        except ValueError:
            address = "empty" if address == "" else "invalid"
        if not isinstance(port, str) or not re.fullmatch(r"[0-9]{0,5}", port):
            port = "invalid"
        result.append({"HostIp": address, "HostPort": port})
    if len(bindings) > 8:
        result.append({"truncated": True})
    return result


def mapping_class(bindings):
    if bindings is None:
        return "absent"
    if not isinstance(bindings, list):
        return "invalid"
    if not bindings:
        return "empty"
    if len(bindings) != 1:
        return "duplicate" if all(item == bindings[0] for item in bindings) else "multiple"
    if not isinstance(bindings[0], dict):
        return "invalid"
    address = bindings[0].get("HostIp")
    if address in ("", "0.0.0.0", "::"):
        return "wildcard"
    return "single-loopback" if address == "127.0.0.1" else "non-loopback"


def classified_state(state):
    status = state.get("Status")
    if status not in ("created", "running", "paused", "restarting", "removing", "exited", "dead"):
        status = "unknown"
    code = state.get("ExitCode")
    if type(code) is not int or not 0 <= code <= 255:
        code = None
    error = state.get("Error")
    category = "none" if error == "" else "unclassified"
    if isinstance(error, str) and error:
        for match, label in (("permission denied", "permission-denied"), ("port is already allocated", "port-allocation"),
                             ("invalid mount", "mount-configuration"), ("mounts denied", "mount-denied"),
                             ("oci runtime", "container-runtime")):
            if match in error.lower():
                category = label
                break
    return {"Status": status, "ExitCode": code, "ErrorClass": category}


def startup_fields(inspected):
    identifier = inspected.get("Id", "")
    if not isinstance(identifier, str) or not re.fullmatch(r"[a-f0-9]{64}", identifier):
        identifier = "invalid"
    declared = inspected.get("HostConfig", {}).get("PortBindings", {}) or {}
    observed = inspected.get("NetworkSettings", {}).get("Ports", {}) or {}
    fields = {"Id": identifier, "State": classified_state(inspected.get("State", {})),
              "HostConfig.PortBindings": {}, "NetworkSettings.Ports": {}, "mapping_class": {}}
    for port in ("80/tcp", "443/tcp"):
        fields["HostConfig.PortBindings"][port] = safe_bindings(declared.get(port))
        fields["NetworkSettings.Ports"][port] = safe_bindings(observed.get(port))
        fields["mapping_class"][port] = mapping_class(observed.get(port))
    return fields


def version_fields(data):
    result = {}
    for part in ("Client", "Server"):
        result[part] = {}
        for key in ("Version", "ApiVersion", "Os", "Arch"):
            value = (data.get(part) or {}).get(key)
            result[part][key] = value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.+-]{1,80}", value) else "unavailable"
    return result


def missing_resource(stderr, kind, name):
    # Whole known Docker resource diagnostics only; daemon/context failures remain failures.
    message = (stderr or "").strip()
    variants = {f"Error: No such {kind}: {name}", f"Error response from daemon: No such {kind}: {name}"}
    if kind == "container":
        variants.add(f"Error: No such object: {name}")
    if kind == "network":
        variants.add(f"Error response from daemon: network {name} not found")
    return message in variants


class Harness:
    def __init__(self, output):
        self.output = output
        self.run_id = "proxy-contract-" + uuid.uuid4().hex[:12]
        self.network = self.run_id + "-net"
        self.bridge = "pc" + self.run_id.rsplit("-", 1)[1]
        self.names = [self.run_id + "-upstream", self.run_id + "-proxy"]
        self.attempted_resources = []
        self.container_ids = {}
        self.network_id = None
        self.docker_endpoint = None
        self.docker_environment = None
        self.public_inputs = self.output / "public-inputs"
        self.started = time.monotonic()
        self.deadline = self.started + 300
        self.receipt = {"schema": 1, "scope": "partial local P1/P2/P8/P9", "project": self.run_id,
                        "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                        "cases": [], "observations": [], "cleanup": [],
                        "excluded": {"P3-P7": "unverified", "P10-P12": "unverified",
                                     "P9 body-size/timeouts": "unverified", "mutation": "NOT RUN",
                                     "budget": "NOT MEASURED", "neutral_format_coverage": "NOT CALCULATED"},
                        "runtime_overrides": ["unique local internal network; no production host cgroup parent",
                                              "ephemeral tmpfs data/config/logs; no host secrets or persistent CA",
                                              "native host direct internal IP; no published ports; fixture local CA without trust-store installation"],
                        "harness_limits": {"execution_seconds": 300, "cleanup_seconds": 45,
                                           "request_seconds": 5, "response_bytes": MAX_BODY}}

    def command(self, args, timeout=30, env=None):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError("Harness deadline exceeded")
        return subprocess.run(args, capture_output=True, text=True, check=True,
                              timeout=min(timeout, remaining), env=env).stdout

    def pin_docker_endpoint(self):
        # Context inspection reads local metadata, not a daemon. Resolve once.
        context = json.loads(self.command(["docker", "context", "inspect"]))[0]
        environment = os.environ.copy()
        endpoint = context["Endpoints"]["docker"]["Host"]
        if environment.get("DOCKER_HOST") and not environment.get("DOCKER_CONTEXT"):
            endpoint = environment["DOCKER_HOST"]
        parsed = urlsplit(endpoint)
        if (parsed.scheme != "unix" or parsed.netloc or not parsed.path.startswith("/")
                or parsed.query or parsed.fragment or any(ch.isspace() for ch in endpoint)):
            raise ValueError("Only a local absolute Unix-socket Docker endpoint is permitted")
        for name in ("DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_TLS", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH"):
            environment.pop(name, None)
        self.docker_endpoint = endpoint
        self.docker_environment = environment
        self.receipt["docker_endpoint"] = endpoint

    def docker(self, *args, timeout=30):
        if self.docker_endpoint is None:
            raise RuntimeError("Docker endpoint has not been pinned")
        return self.command(["docker", "--host", self.docker_endpoint, *args], timeout, env=self.docker_environment)

    def inspect(self, kind, name):
        return json.loads(self.docker(kind, "inspect", name))[0]

    def setup(self):
        # No automatic pull and no remote Docker context: fail before resource creation.
        self.receipt["environment"] = controller_environment()
        self.pin_docker_endpoint()
        self.receipt["environment"].update(daemon_peer(self.docker_endpoint))
        self.receipt["environment"].update(daemon_information(
            json.loads(self.docker("info", "--format", "{{json .}}"))))
        self.receipt["docker_version"] = version_fields(json.loads(self.docker("version", "--format", "{{json .}}")))
        image = pinned_image((ROOT / "docker/caddy.base.yml").read_text())
        info = json.loads(self.docker("image", "inspect", image))[0]
        self.image = image
        self.receipt["image"] = {"reference": image, "id": info["Id"], "os": info["Os"],
                                 "architecture": info["Architecture"], "repo_digests": info["RepoDigests"]}
        self.receipt["source"] = {
            "head": self.command(["git", "-C", str(ROOT), "rev-parse", "HEAD"]).strip(),
            "index_tree": self.command(["git", "-C", str(ROOT), "write-tree"]).strip()}
        if (self.command(["git", "-C", str(ROOT), "diff", "--name-only"]).strip()
                or self.command(["git", "-C", str(ROOT), "ls-files", "--others", "--exclude-standard"]).strip()):
            raise ValueError("Stage the reviewed source before executing it")
        self.prepare()
        require_unused_bridge(self.bridge)
        self.attempted_resources.append(("network", self.network))
        self.network_id = self.docker("network", "create", "--driver", "bridge", "--internal",
            "--ipv6=false", "--opt", "com.docker.network.bridge.gateway_mode_ipv4=nat",
            "--opt", "com.docker.network.bridge.name=" + self.bridge,
            "--label", f"{LABEL}={self.run_id}", self.network).strip()
        if not re.fullmatch(r"[a-f0-9]{64}", self.network_id):
            raise ValueError("Unexpected created network ID")
        self.create("upstream", self.public_inputs / "upstream.caddy")
        self.create("proxy", self.public_inputs / "Caddyfile")
        self.docker("start", self.container_ids["upstream"], self.container_ids["proxy"])
        state = self.inspect("container", self.container_ids["proxy"])
        diagnostics = {"proxy": startup_fields(state)}
        try:
            diagnostics["upstream"] = startup_fields(self.inspect("container", self.container_ids["upstream"]))
        except subprocess.CalledProcessError:
            diagnostics["upstream"] = {"inspection": "failed"}
        self.receipt["startup_diagnostics"] = diagnostics
        (self.output / "startup-diagnostics.json").write_text(json.dumps(diagnostics, indent=2) + "\n")
        self.target = self.checked_target()
        self.receipt["listener_target"] = self.target
        self.await_readiness()
        try:
            assembled = self.read_public_file(ASSEMBLED_CONFIG)
        except (subprocess.SubprocessError, InvalidPublicFile, OSError) as error:
            reason = "read-timeout" if isinstance(error, subprocess.TimeoutExpired) else public_read_failure(error, ASSEMBLED_CONFIG)
            raise RuntimeError(f"Cannot read the assembled public fixture configuration ({reason})") from None
        (self.output / "assembled.Caddyfile").write_text(assembled)
        # Validate the exact assembled configuration, not a repaired replacement.
        self.docker("exec", self.container_ids["proxy"], "caddy", "adapt", "--config", "/tmp/Caddyfile",
                    "--adapter", "caddyfile", "--validate")
        self.receipt["configuration_validation"] = "passed"
        self.receipt["artifact_sha256"] = {str(f.relative_to(self.output)): digest(f)
            for f in self.output.rglob("*") if f.is_file()}

    def read_public_file(self, path):
        if path not in (PUBLIC_CA, ASSEMBLED_CONFIG):
            raise InvalidPublicFile("Unexpected public fixture export path")
        # Docker's archive copy does not see these tmpfs files. Read only the
        # fixed file through the same mount namespace and UID as the fixture.
        try:
            contents = self.docker("exec", "--user", "65531:65531", self.container_ids["proxy"],
                                   "/bin/busybox", "head", "-c", str(MAX_PUBLIC_FILE + 1), path, timeout=5)
        except UnicodeError:
            raise InvalidPublicFile("Public fixture export is not valid text") from None
        if not contents or len(contents.encode()) > MAX_PUBLIC_FILE:
            raise InvalidPublicFile("Public fixture export is empty or exceeds its byte limit")
        return contents

    def await_readiness(self):
        diagnostics = {"attempts": 0, "ready": False, "failure_counts": {}}
        self.receipt["readiness_diagnostics"] = diagnostics
        failures = diagnostics["failure_counts"]
        # Read only the public CA certificate; never export its private key.
        for attempt in range(1, 41):
            diagnostics["attempts"] = attempt
            stage = "public-ca-read"
            try:
                certificate = self.read_public_file(PUBLIC_CA)
                validate_public_ca(certificate)
                stage = "public-ca-file"
                destination = self.output / "root.crt"
                destination.write_text(certificate)
                destination.chmod(0o600)
                stage = "bound-tcp"
                with fixture_socket(self.target, self.target["https"], timeout=1):
                    self.receipt["readiness"] = "Public CA exported and owned internal TLS listener accepts TCP; HTTPS observations follow separately"
                diagnostics["ready"] = True
                return
            except (subprocess.CalledProcessError, OSError, subprocess.TimeoutExpired, TransportUnavailable, InvalidPublicFile) as error:
                failures[stage] = failures.get(stage, 0) + 1
                diagnostics["last_failed_stage"] = stage
                if isinstance(error, TransportUnavailable):
                    diagnostics["last_failure_class"] = "device-guard"
                    raise
                if isinstance(error, subprocess.TimeoutExpired):
                    diagnostics["last_failure_class"] = "read-timeout"
                    raise RuntimeError("Public CA read timed out during fixture readiness") from None
                if stage == "bound-tcp":
                    diagnostics["last_failure_class"] = (
                        "timeout" if isinstance(error, TimeoutError) else
                        {errno.ECONNREFUSED: "connection-refused", errno.ENETUNREACH: "network-unreachable",
                         errno.EHOSTUNREACH: "host-unreachable", errno.EACCES: "permission-denied",
                         errno.EPERM: "permission-denied"}.get(error.errno, "other"))
                elif stage == "public-ca-read":
                    diagnostics["last_failure_class"] = public_read_failure(error, PUBLIC_CA)
                else:
                    diagnostics["last_failure_class"] = "file-setup-failed"
            time.sleep(0.25)
        raise RuntimeError("Fixture did not become ready within bounded attempts")

    def prepare(self):
        self.fixture = load_fixture(HERE / "routes.json")
        fixture = self.output / "fixture"
        (fixture / "apps/public").mkdir(parents=True)
        routes, upstreams, self.origin_ports = translate(self.fixture)
        (fixture / "apps/public/public.caddy").write_text(routes)
        (self.output / "upstream.caddy").write_text(upstreams)
        catalogue = ROOT / "docker/tests/fixtures/server-shapes/server1/apps/auth/auth.caddy"
        (self.output / "Caddyfile").write_text("{\n local_certs\n skip_install_trust\n}\n" + strip_snippet(catalogue.read_text()) + "\n")
        result = self.command(["bash", str(ROOT / "docker/render-caddy-routes.sh"), str(fixture), str(self.output / "generated")])
        (self.output / "renderer.txt").write_text(result)
        self.receipt["source_files"] = {str(f.relative_to(ROOT)): digest(f) for f in
            [ROOT / "docker/render-caddy-routes.sh", ROOT / "docker/run-caddy.sh", ROOT / "docker/caddy.base.yml",
             catalogue, HERE / "adapter.py", HERE / "routes.json", HERE / "observations.py", HERE / "run.py", HERE / "native.py"]}
        # Only public fixture inputs are made readable to the dedicated container UID.
        # The enclosing evidence directory stays private; the CA is never copied here.
        self.public_inputs.mkdir(mode=0o700)
        sources = {"Caddyfile": self.output / "Caddyfile", "upstream.caddy": self.output / "upstream.caddy",
                   "apps.caddy": self.output / "generated/apps.caddy", "run-caddy.sh": ROOT / "docker/run-caddy.sh"}
        self.receipt["public_mounts"] = {}
        for name, source in sources.items():
            target = self.public_inputs / name
            target.write_bytes(source.read_bytes())
            target.chmod(0o444)
            if digest(target) != digest(source):
                raise RuntimeError("Public mount copy differs from its source")
            self.receipt["public_mounts"][name] = {"sha256": digest(target), "mode": "0444"}

    def checked_target(self):
        containers = {role: self.inspect("container", identifier) for role, identifier in self.container_ids.items()}
        network = self.inspect("network", self.network_id)
        target = fixture_target(network, containers, self.network_id, self.container_ids, self.network, LABEL, self.run_id, self.bridge)
        try:
            binding = bridge_binding(network, target, self.bridge,
                json.loads(self.command(["ip", "-j", "-d", "link", "show", "dev", self.bridge], timeout=5)),
                json.loads(self.command(["ip", "-j", "address", "show", "dev", self.bridge], timeout=5)),
                json.loads(self.command(["ip", "-j", "route", "get", target["address"]], timeout=5)))
        except (OSError, subprocess.CalledProcessError, ValueError) as error:
            raise UnsupportedEnvironment("Cannot inspect the owned native bridge and route") from error
        target["binding"] = binding
        self.receipt["verified_membership"] = {"network_id": self.network_id, "container_ids": dict(self.container_ids),
                                                "internal": True, "published_ports": False}
        return target

    def listener_manifest(self):
        if self.checked_target() != self.target:
            raise ValueError("Fixture target changed before observation")
        return {"schema": 1, "listeners": self.target,
                "public_ca": str(self.output / "root.crt"), "domain": self.fixture["domain"],
                "expectations": self.fixture["expectations"],
                "fixture_markers": [o["marker"] for o in self.fixture["origins"]],
                "forbidden_error_markers": ["upstream", "caddy"] + [str(n) for n in self.origin_ports.values()],
                "reference_pointer": "Machine " + self.receipt["source"]["index_tree"] + ": docker/render-caddy-routes.sh + docker/run-caddy.sh; " + self.image}

    def create(self, role, config):
        name = self.run_id + "-" + role
        args = ["create", "--pull", "never", "--name", name, "--label", f"{LABEL}={self.run_id}",
                "--network", self.network, "--network-alias", role,
                "--user", "65531:65531", "--read-only", "--cap-drop", "ALL",
                "--security-opt", "no-new-privileges:true", "--memory", "256m", "--pids-limit", "128", "--init",
                "--sysctl", "net.ipv4.ip_forward=0"]
        for path in ("/tmp", "/data", "/config", "/var/log/caddy", "/run/caddy-admin"):
            args.extend(["--tmpfs", path + ":rw,noexec,nosuid,size=16m,uid=65531,gid=65531,mode=0700"])
        args.extend(["--mount", f"type=bind,src={config},dst=/etc/caddy/Caddyfile,readonly"])
        if role == "proxy":
            args.extend(["--cap-add", "NET_BIND_SERVICE",
                         "--env", "DOMAIN=" + self.fixture["domain"],
                         "--mount", f"type=bind,src={self.public_inputs / 'apps.caddy'},dst=/etc/caddy/apps.caddy,readonly",
                         "--mount", f"type=bind,src={self.public_inputs / 'run-caddy.sh'},dst=/usr/local/bin/run-caddy.sh,readonly",
                         "--entrypoint", "/bin/sh", self.image, "/usr/local/bin/run-caddy.sh"])
        else:
            args.extend(["--entrypoint", "caddy", self.image, "run", "--config", "/etc/caddy/Caddyfile", "--adapter", "caddyfile"])
        self.attempted_resources.append(("container", name))
        identifier = self.docker(*args).strip()
        if not re.fullmatch(r"[a-f0-9]{64}", identifier):
            raise ValueError("Unexpected created container ID")
        self.container_ids[role] = identifier

    def cleanup(self):
        self.deadline = time.monotonic() + 45
        readiness = self.receipt.get("readiness_diagnostics")
        final_states = {}
        if readiness is not None and not readiness["ready"]:
            final_states = {role: {"inspection": "unavailable"} for role in self.container_ids}
            readiness["container_states_before_cleanup"] = final_states
        roles_by_id = {identifier: role for role, identifier in self.container_ids.items()}
        for kind, name in reversed(self.attempted_resources):
            record = {"kind": kind, "name": name}
            try:
                # Exact unique name plus ownership label; never broad prune or unrelated cleanup.
                try:
                    obj = self.inspect(kind, name)
                except subprocess.CalledProcessError as error:
                    if missing_resource(error.stderr, kind, name):
                        record["state"] = "absent"
                        continue
                    raise
                labels = obj.get("Config", {}).get("Labels", {}) if kind == "container" else obj.get("Labels", {})
                if labels.get(LABEL) != self.run_id:
                    raise ValueError("Ownership label differs; resource left untouched")
                record["id"] = obj["Id"]
                if kind == "container" and final_states:
                    role = roles_by_id.get(obj["Id"])
                    if role in final_states and isinstance(obj.get("State"), dict):
                        final_states[role] = classified_state(obj["State"])
                args = [kind, "rm"] + (["--force"] if kind == "container" else []) + [obj["Id"]]
                self.docker(*args, timeout=10)
                record["state"] = "removed"
            except Exception as error:
                record.update(state="failed", error=str(error))
            finally:
                self.receipt["cleanup"].append(record)


def exact_keys(value, keys):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise ValueError("Unsupported neutral fixture shape")


def load_fixture(path):
    fixture = json.loads(path.read_text())
    exact_keys(fixture, ("schema", "scope", "domain", "origins", "sites", "expectations"))
    if fixture["schema"] != 1 or fixture["scope"] != "experimental-public-only" or fixture["domain"] != "contract.test":
        raise ValueError("Only the bounded public fixture version is supported")
    if not 1 <= len(fixture["origins"]) <= 4 or not 1 <= len(fixture["sites"]) <= 4:
        raise ValueError("Fixture size exceeds this slice")
    origins = set()
    for origin in fixture["origins"]:
        exact_keys(origin, ("id", "marker", "available"))
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,30}", origin["id"]) or origin["id"] in origins:
            raise ValueError("Invalid or duplicate origin name")
        origins.add(origin["id"])
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,40}", origin["marker"]) or type(origin["available"]) is not bool:
            raise ValueError("Invalid origin fixture value")
    hosts = set()
    for site in fixture["sites"]:
        exact_keys(site, ("host", "routes", "fallback"))
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,30}", site["host"]) or site["host"] in hosts:
            raise ValueError("Invalid or duplicate fixture host")
        hosts.add(site["host"])
        if not 1 <= len(site["routes"]) <= 4:
            raise ValueError("Bounded fixture requires one to four public routes per site")
        for route in site["routes"]:
            exact_keys(route, ("match", "path", "origin", "path_mode"))
            if route["match"] not in ("exact", "prefix", "all") or route["path_mode"] not in ("retain", "strip"):
                raise ValueError("Unsupported public route treatment")
            if not re.fullmatch(r"/[a-z0-9/_-]*", route["path"]) or route["origin"] not in origins:
                raise ValueError("Invalid route path or origin")
            if route["match"] == "prefix" and not route["path"].endswith("/"):
                raise ValueError("Prefix paths must end with a slash")
            if route["path_mode"] == "strip" and route["match"] != "prefix":
                raise ValueError("Only an explicit prefix can be stripped")
            if route["match"] == "all" and (len(site["routes"]) != 1 or site["fallback"] is not None):
                raise ValueError("Catch-all must be the site's sole route")
        if site["fallback"] is not None:
            exact_keys(site["fallback"], ("status", "body"))
            if site["fallback"]["status"] != 404 or site["fallback"]["body"] != "fixture not found":
                raise ValueError("Only the declared synthetic missing-page fallback is supported")
    expectations = fixture["expectations"]
    exact_keys(expectations, ("routing", "unmatched", "unknown", "redirect", "tls", "unavailable", "baseline"))
    if len(expectations["routing"]) != 4:
        raise ValueError("This slice expects four ordinary routing examples")
    for row in expectations["routing"]:
        exact_keys(row, ("name", "host", "path", "body"))
    for key, keys in (("unmatched", ("host", "path", "status", "body")),
                      ("unknown", ("host", "path")), ("redirect", ("host", "path", "location")),
                      ("tls", ("host", "path")), ("unavailable", ("host", "path"))):
        exact_keys(expectations[key], keys)
    for row in expectations["routing"] + [expectations[key] for key in ("unmatched", "unknown", "redirect", "tls", "unavailable")]:
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,30}", row["host"]) or not re.fullmatch(r"/[a-z0-9/?=&_-]*", row["path"]):
            raise ValueError("Observation must remain an ordinary fixed local path")
    if expectations["unknown"]["host"] in hosts:
        raise ValueError("Unknown-host expectation names a declared host")
    return fixture


def translate(fixture):
    """Translate this small neutral subset once; no replacement adapter exists."""
    ports = {origin["id"]: 8080 + index for index, origin in enumerate(fixture["origins"])}
    upstream = ["{", "    admin off", "    auto_https off", "}"]
    for origin in fixture["origins"]:
        if origin["available"]:
            upstream.extend([f":{ports[origin['id']]} {{", "    respond " + json.dumps(origin["marker"] + " {http.request.uri}") + " 200", "}"])
    routes = []
    for site in fixture["sites"]:
        routes.extend(["# scaffold-lint: public -- synthetic ordinary public fixture", site["host"] + ".{$DOMAIN} {"])
        for route in site["routes"]:
            handler = "handle_path" if route["path_mode"] == "strip" else "handle"
            pattern = "" if route["match"] == "all" else " " + route["path"] + ("*" if route["match"] == "prefix" else "")
            routes.extend([f"    {handler}{pattern} {{", f"        reverse_proxy upstream:{ports[route['origin']]} {{",
                           "            import strip_public", "        }", "    }"])
        if site["fallback"] is not None:
            routes.extend(["    handle {", "        respond " + json.dumps(site["fallback"]["body"]) + " 404", "    }"])
        routes.extend(["}", ""])
    return "\n".join(routes), "\n".join(upstream) + "\n", ports
