"""Offline checks: parsing, truthful outcomes, cleanup ownership and real rendering."""
import copy
import errno
from io import StringIO
import json
import os
import stat
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import adapter as a
import native as n
import observations as m
import run as coordinator
from check_blindness import check



class Checks(unittest.TestCase):
    def test_reference_is_immutable_and_consistent(self):
        reference = a.pinned_image((a.ROOT / "docker/caddy.base.yml").read_text())
        self.assertIn("@sha256:", reference)
        with self.assertRaises(ValueError):
            a.pinned_image("image: caddy:latest\nimage: caddy:latest\n")
        with self.assertRaises(ValueError):
            a.pinned_image("image: " + reference + "\nimage: " + reference.replace("sha256:0", "sha256:1") + "\n")

    def test_loopback_is_required(self):
        data = {"NetworkSettings": {"Ports": {"443/tcp": [{"HostIp": "127.0.0.1", "HostPort": "29443"}]}}}
        self.assertEqual(a.mapped_port(data, 443), 29443)
        data["NetworkSettings"]["Ports"]["443/tcp"][0]["HostIp"] = "0.0.0.0"
        with self.assertRaises(ValueError):
            a.mapped_port(data, 443)

    def test_empty_body_does_not_satisfy_plain_page(self):
        response = {"status": 502, "body": "", "complete": True}
        self.assertFalse(m.generic_page(response, ["upstream", "8099"]))
        response["body"] = "Bad Gateway"
        self.assertTrue(m.generic_page(response, ["upstream", "8099"]))
        response["body"] = "upstream:8099 connection refused"
        self.assertFalse(m.generic_page(response, ["upstream", "8099"]))
        response["body"] = "Bad Gateway"
        response["complete"] = False
        self.assertFalse(m.generic_page(response, ["upstream", "8099"]))

    def test_duplicate_or_missing_baseline_does_not_pass(self):
        baseline = a.load_fixture(HERE / "routes.json")["expectations"]["baseline"]
        headers = {key: [value] for key, value in baseline.items()}
        self.assertTrue(m.expected_headers({"headers": headers}, baseline))
        headers["x-frame-options"].append("SAMEORIGIN")
        self.assertFalse(m.expected_headers({"headers": headers}, baseline))
        self.assertFalse(m.expected_headers({"headers": {}}, baseline))

    def test_local_tls_inability_is_not_server_refusal(self):
        self.assertEqual(m.tls_result({"tls_reason": "NO_CIPHERS_AVAILABLE"}, True), "unsupported")
        self.assertEqual(m.tls_result({"tls_reason": "TLSV1_ALERT_PROTOCOL_VERSION"}, True), "pass")
        self.assertEqual(m.tls_result({"error_kind": "transport"}, True), "fail")
        self.assertEqual(m.tls_result({"status": 200}, True), "fail")

    def test_partial_or_unsupported_observations_cannot_pass(self):
        receipt = {"cases": [], "cleanup": []}
        self.assertEqual(m.outcome(receipt), ("incomplete", 2))
        receipt["cases"] = [{"name": name, "state": "pass"} for name in sorted(m.EXPECTED_CASES)]
        self.assertEqual(m.outcome(receipt), ("partial-slice-passed", 0))
        receipt["cases"][0]["state"] = "unsupported"
        self.assertEqual(m.outcome(receipt), ("incomplete", 2))
        receipt["cases"][1]["state"] = "fail"
        self.assertEqual(m.outcome(receipt), ("failed", 1))

    def test_observer_boundary_guard(self):
        self.assertEqual(check((HERE / "observations.py").read_text()), [])
        self.assertTrue(check("import subprocess\n"))
        self.assertTrue(check("data = open('generated').read()\n"))
        self.assertTrue(check("detail = 'caddy'\n"))

    def test_neutral_fixture_refuses_unrecognised_configuration(self):
        fixture = a.load_fixture(HERE / "routes.json")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "routes.json"
            changed = copy.deepcopy(fixture)
            changed["sites"][0]["authentication"] = "anything"
            path.write_text(json.dumps(changed))
            with self.assertRaises(ValueError):
                a.load_fixture(path)
            changed = copy.deepcopy(fixture)
            changed["sites"][0]["routes"][0]["path"] = "/ordinary{"
            path.write_text(json.dumps(changed))
            with self.assertRaises(ValueError):
                a.load_fixture(path)

    def test_clause_mapping_is_partial_and_strict(self):
        cases = [{"name": name, "clause": clause, "state": "pass"} for name, clause in m.CASE_CLAUSES.items()]
        result = m.coverage(cases)
        self.assertEqual(result["full_contract"], "unverified")
        self.assertEqual(result["clauses"]["P3"]["coverage"], "unverified")
        self.assertEqual(result["clauses"]["P1"]["coverage"], "partial")
        self.assertEqual(set(m.CASE_CLAUSES), m.EXPECTED_CASES)
        cases[0]["clause"] = "P3"
        with self.assertRaises(ValueError):
            m.coverage(cases)

    def test_observer_uses_manifest_only_and_reports_failures(self):
        expectations = a.load_fixture(HERE / "routes.json")["expectations"]
        manifest = {"schema": 1, "listeners": {"address": "172.30.1.2", "http": 80, "https": 443, "transport": "owned-internal-ipv4", "binding": {"device":"pc123456abcdef", "ifindex":7, "source":"172.30.1.1"}},
                    "domain": "contract.test", "public_ca": "/synthetic/public-ca.crt", "expectations": expectations,
                    "fixture_markers": ["fixture-alpha", "fixture-beta"],
                    "forbidden_error_markers": ["opaque-internal-service"], "reference_pointer": "opaque-reference-one"}
        def ordinary_reply(host, path, port, ca, version=None, *, listeners):
            self.assertEqual(listeners["address"], "172.30.1.2")
            result = {"complete": True, "body_bytes": 2, "headers": {k: [v] for k, v in expectations["baseline"].items()}}
            if host == "unavailable.contract.test":
                result.update(status=502, body="", body_bytes=0, headers={})
            elif host == "unknown.contract.test":
                result.update(status=404, body="not found")
            elif ca is None:
                result.update(status=308, body="", headers={"location": [expectations["redirect"]["location"]]})
            elif version == m.ssl.TLSVersion.TLSv1_1:
                result = {"tls_reason": "NO_CIPHERS_AVAILABLE", "error": "unsupported local client"}
            elif path == "/elsewhere":
                result.update(status=404, body="fixture not found")
            else:
                row = next(x for x in expectations["routing"] if x["host"] + ".contract.test" == host and x["path"] == path)
                result.update(status=200, body=row["body"])
            return result
        first, second = {}, {}
        with patch.object(m, "request", side_effect=ordinary_reply), patch("builtins.open", side_effect=AssertionError("observer tried filesystem access")):
            m.observe(manifest, first)
            manifest["reference_pointer"] = "opaque-reference-two"
            m.observe(manifest, second)
        self.assertEqual([(x["name"], x["state"]) for x in first["cases"]], [(x["name"], x["state"]) for x in second["cases"]])
        self.assertEqual(len(first["cases"]), 18)
        page = next(x for x in second["cases"] if x["name"] == "unavailable-page")
        self.assertEqual(page["state"], "fail")
        message = m.failure_line(page)
        self.assertIn("P9", message)
        self.assertIn("status=502", message)
        self.assertIn("bytes=0", message)
        self.assertIn("opaque-reference-two", message)
        self.assertEqual(m.outcome({**first, "cleanup": []}), ("failed", 1))
        wrong_class = {}
        seen_ready = False
        def wrong_class_reply(host, path, port, ca, version=None, *, listeners):
            nonlocal seen_ready
            result = ordinary_reply(host, path, port, ca, version, listeners=listeners)
            if version is not None:
                return result
            baseline_headers = {k: [v] for k, v in expectations["baseline"].items()}
            if host == "unavailable.contract.test":
                result.update(status=200, body="ordinary success", headers=baseline_headers)
            elif ca is None and host == "alpha.contract.test":
                result.update(status=500, headers=baseline_headers)
            elif host == "alpha.contract.test" and path == "/exact":
                if seen_ready:
                    result.update(status=503, headers=baseline_headers)
                seen_ready = True
            return result
        with patch.object(m, "request", side_effect=wrong_class_reply):
            m.observe(manifest, wrong_class)
        for name in ("exact-headers", "redirect-original-baseline", "unavailable-headers", "unavailable-hsts"):
            self.assertEqual(next(row["state"] for row in wrong_class["cases"] if row["name"] == name), "fail", name)

    def test_pinned_endpoint_survives_context_change(self):
        with tempfile.TemporaryDirectory() as directory:
            harness = a.Harness(Path(directory))
            with patch.dict(os.environ, {"DOCKER_HOST": "unix:///fixture.sock", "DOCKER_CONTEXT": "", "DOCKER_TLS_VERIFY": "1"}):
                harness.command = lambda *args, **kwargs: json.dumps([{"Endpoints": {"docker": {"Host": "unix:///other-local.sock"}}}])
                harness.pin_docker_endpoint()
            calls = []
            harness.command = lambda *args, **kwargs: calls.append((args, kwargs)) or "[]"
            with patch.dict(os.environ, {"DOCKER_CONTEXT": "different-context", "DOCKER_HOST": "ssh://unused.example"}):
                harness.docker("container", "inspect", "fixture")
                harness.docker("network", "rm", "fixture")
            for args, kwargs in calls:
                self.assertEqual(args[0][:3], ["docker", "--host", "unix:///fixture.sock"])
                for key in ("DOCKER_CONTEXT", "DOCKER_HOST", "DOCKER_TLS_VERIFY"):
                    self.assertNotIn(key, kwargs["env"])

    def test_public_mount_modes_with_private_umask(self):
        wrapper = a.ROOT / "docker/run-caddy.sh"
        original = (wrapper.read_bytes(), stat.S_IMODE(wrapper.stat().st_mode))
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            ca = output / "root.crt"
            ca.write_text("public certificate placeholder")
            ca.chmod(0o600)
            old_mask = os.umask(0o077)
            try:
                harness = a.Harness(output)
                harness.prepare()
            finally:
                os.umask(old_mask)
            self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(harness.public_inputs.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(ca.stat().st_mode), 0o600)
            for file in harness.public_inputs.iterdir():
                self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o444)
            self.assertEqual((harness.public_inputs / "run-caddy.sh").read_bytes(), original[0])
        self.assertEqual((wrapper.read_bytes(), stat.S_IMODE(wrapper.stat().st_mode)), original)

    def test_cleanup_context_error_is_not_resource_absence(self):
        with tempfile.TemporaryDirectory() as directory:
            harness = a.Harness(Path(directory))
            harness.attempted_resources = [("container", harness.names[0])]
            def broken(*args):
                raise subprocess.CalledProcessError(1, ["docker"], stderr="context local: context not found")
            harness.inspect = broken
            harness.cleanup()
            self.assertEqual(harness.receipt["cleanup"][0]["state"], "failed")
        self.assertFalse(a.missing_resource("Error: No such container: another", "container", "expected"))
        self.assertFalse(a.missing_resource("socket not found", "network", "expected"))

    def test_interruption_is_not_swallowed_by_request(self):
        class Connection:
            closed = False
            def request(self, *args, **kwargs):
                coordinator.stop(0, None)
            def close(self):
                self.closed = True
        connection = Connection()
        with patch.object(m, "LocalHTTP", return_value=connection):
            with self.assertRaises(coordinator.ExecutionStopped):
                m.request("alpha.contract.test", "/exact", 80, listeners={"address":"172.30.1.2"})
        self.assertTrue(connection.closed)

    def test_interruption_reaches_coordinator_cleanup_and_receipt(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "new-evidence"
            with patch.object(sys, "argv", ["run.py", "--output", str(output)]), patch.object(coordinator.signal, "signal"), patch.object(coordinator.signal, "alarm"), patch.object(a.Harness, "setup", side_effect=coordinator.ExecutionStopped("fixture interruption")), patch.object(a.Harness, "cleanup", autospec=True) as cleanup:
                self.assertEqual(coordinator.main(), 2)
                cleanup.assert_called_once()
            receipt = json.loads((output / "receipt.json").read_text())
            self.assertEqual(receipt["result"], "incomplete")
            self.assertIn("fixture interruption", receipt["harness_error"])

    def test_startup_mapping_diagnostics_preserve_refusal(self):
        one = {"HostIp": "127.0.0.1", "HostPort": "29443"}
        variants = [(None, "absent"), ([], "empty"), ([one, one], "duplicate"),
                    ([{"HostIp": "0.0.0.0", "HostPort": "29443"}], "wildcard")]
        for mappings, expected in variants:
            with self.subTest(expected=expected):
                inspect = {"Id": "a" * 64, "State": {"Status": "running", "ExitCode": 0, "Error": ""},
                           "HostConfig": {"PortBindings": {"443/tcp": [one]}},
                           "NetworkSettings": {"Ports": {"443/tcp": mappings}}}
                selected = a.startup_fields(inspect)
                self.assertEqual(selected["mapping_class"]["443/tcp"], expected)
                self.assertEqual(selected["HostConfig.PortBindings"]["443/tcp"], [one])
                with self.assertRaises((ValueError, TypeError)):
                    a.mapped_port(inspect, 443)

    def test_readiness_distinguishes_ca_read_from_bound_tcp(self):
        with tempfile.TemporaryDirectory() as directory:
            harness = a.Harness(Path(directory))
            harness.container_ids["proxy"] = "a" * 64
            harness.target = {"https": 443}
            attempts = []

            def read_ca(*args, **kwargs):
                self.assertEqual(args, ("exec", "--user", "65531:65531", "a" * 64, "/bin/busybox",
                                        "head", "-c", str(a.MAX_PUBLIC_FILE + 1), a.PUBLIC_CA))
                self.assertEqual(kwargs, {"timeout": 5})
                attempts.append(args[0])
                if len(attempts) == 1:
                    raise subprocess.CalledProcessError(1, args, stderr="private docker error")
                return "public test fixture"

            harness.docker = read_ca
            with patch.object(a, "validate_public_ca"), patch.object(a.time, "sleep") as sleep, patch.object(
                a, "fixture_socket", side_effect=ConnectionRefusedError(errno.ECONNREFUSED, "private socket error")
            ) as connect:
                with self.assertRaisesRegex(RuntimeError, "within bounded attempts"):
                    harness.await_readiness()
            self.assertEqual(connect.call_count, 39)
            connect.assert_called_with(harness.target, 443, timeout=1)
            self.assertEqual(sleep.call_count, 40)
            self.assertEqual(harness.receipt["readiness_diagnostics"], {
                "attempts": 40, "ready": False,
                "failure_counts": {"public-ca-read": 1, "bound-tcp": 39},
                "last_failed_stage": "bound-tcp", "last_failure_class": "connection-refused",
            })

    def test_readiness_guard_and_read_timeout_abort_without_retry(self):
        with tempfile.TemporaryDirectory() as directory:
            harness = a.Harness(Path(directory))
            harness.container_ids["proxy"] = "a" * 64
            harness.target = {"https": 443}
            with patch.object(a.time, "sleep") as sleep, patch.object(
                harness, "docker", side_effect=subprocess.TimeoutExpired(["private-argv"], 5)
            ), patch.object(a, "fixture_socket") as connect:
                with self.assertRaisesRegex(RuntimeError, "^Public CA read timed out during fixture readiness$"):
                    harness.await_readiness()
                connect.assert_not_called()
                sleep.assert_not_called()
            self.assertEqual(harness.receipt["readiness_diagnostics"]["last_failure_class"], "read-timeout")
            with patch.object(a, "validate_public_ca"), patch.object(a.time, "sleep") as sleep, patch.object(
                harness, "docker", return_value="public test fixture"
            ), patch.object(
                a, "fixture_socket", side_effect=m.TransportUnavailable("verified device changed")
            ):
                with self.assertRaises(m.TransportUnavailable):
                    harness.await_readiness()
                sleep.assert_not_called()
            self.assertEqual(harness.receipt["readiness_diagnostics"]["last_failure_class"], "device-guard")

    def test_public_fixture_files_use_bounded_unprivileged_reads(self):
        harness = a.Harness(Path("unused"))
        harness.container_ids["proxy"] = "a" * 64
        with patch.object(harness, "docker", return_value="fixture") as docker:
            for path in (a.PUBLIC_CA, a.ASSEMBLED_CONFIG):
                self.assertEqual(harness.read_public_file(path), "fixture")
                docker.assert_called_with("exec", "--user", "65531:65531", "a" * 64, "/bin/busybox",
                                          "head", "-c", str(a.MAX_PUBLIC_FILE + 1), path, timeout=5)
            with self.assertRaises(a.InvalidPublicFile):
                harness.read_public_file("/data/unrelated")
            self.assertEqual(docker.call_count, 2)
            for contents in ("", "x" * (a.MAX_PUBLIC_FILE + 1)):
                docker.return_value = contents
                with self.assertRaises(a.InvalidPublicFile):
                    harness.read_public_file(a.PUBLIC_CA)

    def test_public_ca_validation_rejects_unexpected_or_invalid_content(self):
        pem = "-----BEGIN CERTIFICATE-----\nAA==\n-----END CERTIFICATE-----\n"
        with self.assertRaisesRegex(a.InvalidPublicFile, "not a valid certificate"):
            a.validate_public_ca(pem)
        with patch.object(a.ssl, "SSLContext") as context:
            for contents in (pem + pem, pem + "-----BEGIN PRIVATE KEY-----\n", "unknown"):
                with self.assertRaisesRegex(a.InvalidPublicFile, "not a single PEM certificate"):
                    a.validate_public_ca(contents)
            context.assert_not_called()
            a.validate_public_ca(pem)
            context.return_value.load_verify_locations.assert_called_once_with(cadata=pem)

    def test_public_read_failure_reports_only_fixed_labels(self):
        for detail, classification in (("No such file or directory", "file-missing"),
                                       ("Permission denied", "permission-denied"),
                                       ("private value", "read-failed")):
            error = subprocess.CalledProcessError(1, ["private argument"],
                                                  stderr=f"head: {a.PUBLIC_CA}: {detail}")
            self.assertEqual(a.public_read_failure(error, a.PUBLIC_CA), classification)
        wrong_path = subprocess.CalledProcessError(1, [], stderr="head: /private: No such file or directory")
        self.assertEqual(a.public_read_failure(wrong_path, a.PUBLIC_CA), "read-failed")

    def test_unready_container_states_use_owned_cleanup_inspection(self):
        with tempfile.TemporaryDirectory() as directory:
            harness = a.Harness(Path(directory))
            harness.receipt["readiness_diagnostics"] = {"ready": False}
            harness.container_ids = {"upstream": "a" * 64, "proxy": "b" * 64}
            harness.attempted_resources = [("container", name) for name in harness.names]
            seen = []

            def inspect(kind, name):
                seen.append((kind, name))
                if name == harness.names[0]:
                    return {"Id": "a" * 64, "Config": {"Labels": {a.LABEL: "another-owner"}},
                            "State": {"Status": "running", "ExitCode": 0}}
                return {"Id": "b" * 64, "Config": {"Labels": {a.LABEL: harness.run_id}},
                        "State": {"Status": "exited", "ExitCode": 1, "Error": "unrelated private contents",
                                  "argv": ["private argument"]}}

            harness.inspect = inspect
            with patch.object(harness, "docker") as docker:
                harness.cleanup()
            self.assertEqual(seen, [("container", name) for name in reversed(harness.names)])
            docker.assert_called_once_with("container", "rm", "--force", "b" * 64, timeout=10)
            self.assertEqual(harness.receipt["readiness_diagnostics"]["container_states_before_cleanup"], {
                "upstream": {"inspection": "unavailable"},
                "proxy": {"Status": "exited", "ExitCode": 1, "ErrorClass": "unclassified"},
            })

    def test_startup_diagnostic_allowlist(self):
        selected = a.startup_fields({"Id": "a" * 64,
            "State": {"Status": "exited", "ExitCode": 1, "Error": "permission denied /private/example", "Pid": 123},
            "Config": {"Env": ["SECRET=example"]},
            "HostConfig": {"Binds": ["private-path"], "PortBindings": {"80/tcp": [{"HostIp": "127.0.0.1", "HostPort": "", "extra": "private"}]}},
            "NetworkSettings": {"Ports": {"80/tcp": []}}})
        encoded = json.dumps(selected)
        self.assertEqual(selected["State"], {"Status": "exited", "ExitCode": 1, "ErrorClass": "permission-denied"})
        for private in ("SECRET", "/private/", "Pid", "Binds", "extra"):
            self.assertNotIn(private, encoded)
        version = a.version_fields({"Server": {"Version": "29.0.0", "ApiVersion": "1.52", "Os": "linux", "Arch": "arm64", "Experimental": True, "Extra": "private"}})
        self.assertEqual(set(version["Server"]), {"Version", "ApiVersion", "Os", "Arch"})
        self.assertNotIn("private", json.dumps(version))

    def test_no_arbitrary_target(self):
        with self.assertRaises(ValueError):
            m.request("outside.example", "/", 80, listeners={"address":"172.30.1.2"})

    def test_real_renderer_and_no_error_policy_added(self):
        with tempfile.TemporaryDirectory() as directory:
            harness = a.Harness(Path(directory))
            harness.prepare()  # Real renderer only; no Docker/client invocation.
            bundle = (Path(directory) / "generated/apps.caddy").read_text()
            self.assertIn("alpha.{$DOMAIN}", bundle)
            self.assertIn("handle_path /strip/*", bundle)
            self.assertIn("upstream:8082", bundle)
            self.assertIn("header ?Strict-Transport-Security", bundle)
            self.assertNotIn("handle_errors", bundle)
            globals_text = (Path(directory) / "Caddyfile").read_text()
            self.assertIn("skip_install_trust", globals_text)
            self.assertNotIn("handle_errors", globals_text)

    def test_cleanup_refuses_other_owners_and_uses_exact_ids(self):
        with tempfile.TemporaryDirectory() as directory:
            harness = a.Harness(Path(directory))
            calls = []
            def fake_inspect(kind, name):
                labels = {a.LABEL: "someone-else" if name.endswith("-proxy") else harness.run_id}
                return {"Id": "id-" + name, "Config": {"Labels": labels}, "Labels": labels}
            harness.attempted_resources = [("network", harness.network)] + [("container", n) for n in harness.names]
            harness.inspect = fake_inspect
            harness.docker = lambda *args, **kwargs: calls.append(args) or ""
            harness.cleanup()
            self.assertEqual(harness.receipt["cleanup"][0]["state"], "failed")
            self.assertEqual(calls, [("container", "rm", "--force", "id-" + harness.names[0]),
                                     ("network", "rm", "id-" + harness.network)])

    def test_cleanup_before_resource_creation_does_not_contact_docker(self):
        with tempfile.TemporaryDirectory() as directory:
            harness = a.Harness(Path(directory))
            def unexpected(*args, **kwargs):
                self.fail("Cleanup contacted Docker before any resource creation attempt")
            harness.docker = unexpected
            harness.cleanup()
            self.assertEqual(harness.receipt["cleanup"], [])

    def test_cleanup_after_absent_partial_start(self):
        with tempfile.TemporaryDirectory() as directory:
            harness = a.Harness(Path(directory))
            def absent(kind, name):
                raise subprocess.CalledProcessError(1, ["docker", kind, "inspect", name], stderr=f"Error: No such object: {name}" if kind == "container" else f"Error response from daemon: network {name} not found")
            harness.attempted_resources = [("network", harness.network)] + [("container", n) for n in harness.names]
            harness.inspect = absent
            harness.cleanup()
            self.assertTrue(all(row["state"] == "absent" for row in harness.receipt["cleanup"]))



class NativeChecks(unittest.TestCase):
    def fixture(self):
        ids = {"proxy": "a" * 64, "upstream": "b" * 64}
        nid = "c" * 64
        network = {"Id": nid, "Name": "fixture-net", "Labels": {a.LABEL: "fixture"},
            "Driver": "bridge", "Scope": "local", "Internal": True, "EnableIPv6": False,
            "Options": {"com.docker.network.bridge.name":"pc123456abcdef"}, "IPAM": {"Config": [{"Subnet": "172.30.1.0/24", "Gateway": "172.30.1.1"}]}, "Containers": {}}
        containers = {}
        for i, (role, identifier) in enumerate(ids.items(), 2):
            address = f"172.30.1.{i}"
            eid = str(i) * 64
            network["Containers"][identifier] = {"EndpointID": eid, "IPv4Address": address + "/24"}
            containers[role] = {"Id": identifier, "Config": {"Labels": {a.LABEL: "fixture"}},
                "State": {"Status": "running"}, "HostConfig": {"NetworkMode": "fixture-net", "PortBindings": {}, "PublishAllPorts": False},
                "NetworkSettings": {"Ports": {"80/tcp": None, "443/tcp": None}, "Networks": {"fixture-net": {
                    "NetworkID": nid, "EndpointID": eid, "IPAddress": address, "GlobalIPv6Address": ""}}}}
        return network, containers, nid, ids, "fixture-net", a.LABEL, "fixture", "pc123456abcdef"

    def test_owned_fixture_membership(self):
        self.assertEqual(n.fixture_target(*self.fixture()), {"address": "172.30.1.2", "http": 80,
            "https": 443, "transport": "owned-internal-ipv4"})

    def test_inconsistent_fixture_refused(self):
        def changed_endpoint(f): f[1]["proxy"]["NetworkSettings"]["Networks"]["fixture-net"].update(EndpointID="old")
        def outside_subnet(f): f[1]["proxy"]["NetworkSettings"]["Networks"]["fixture-net"].update(IPAddress="172.30.2.2")
        def extra_attachment(f): f[1]["proxy"]["NetworkSettings"]["Networks"].update(other={})
        def published(f): f[1]["proxy"]["HostConfig"].update(PortBindings={"80/tcp": [{"HostIp":"127.0.0.1","HostPort":"28080"}]})
        def extra_member(f): f[0]["Containers"]["d"*64] = {}
        changes = [changed_endpoint, outside_subnet, extra_attachment, published, extra_member,
            lambda f: f[0].update(Internal=False), lambda f: f[0].update(Id="d"*64),
            lambda f: f[0]["Labels"].update({a.LABEL: "other"}),
            lambda f: f[0]["Options"].update({"com.docker.network.bridge.gateway_mode_ipv4":"isolated"}),
            lambda f: f[0]["IPAM"].update(Config=[]),
            lambda f: f[1]["proxy"]["State"].update(Status="exited"),
            lambda f: f[1]["proxy"].update(Id="d"*64)]
        for change in changes:
            with self.subTest(change=change):
                fixture = self.fixture()
                change(fixture)
                with self.assertRaises(ValueError): n.fixture_target(*fixture)

    def test_unsupported_controller_precedes_docker(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(n.sys, "platform", "darwin"):
            harness = a.Harness(Path(directory))
            with patch.object(harness, "pin_docker_endpoint") as endpoint:
                with self.assertRaises(n.UnsupportedEnvironment): harness.setup()
                endpoint.assert_not_called()
            self.assertEqual(harness.attempted_resources, [])

    def test_native_controller_requires_known_host_namespaces(self):
        none = subprocess.CompletedProcess([], 1, "none\n", "")
        with patch.object(n.sys, "platform", "linux"), patch.object(n.Path, "exists", return_value=False), patch.object(n.subprocess, "run", return_value=none), patch.object(n.os, "readlink", return_value="same"):
            self.assertEqual(n.controller_environment()["controller"], "native-linux")
            with patch.object(n.Path, "exists", return_value=True):
                with self.assertRaises(n.UnsupportedEnvironment): n.controller_environment()
            with patch.object(n.os, "readlink", side_effect=lambda path: "self" if "self" in path else "init"):
                with self.assertRaises(n.UnsupportedEnvironment): n.controller_environment()
            with patch.object(n.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "docker\n", "")):
                with self.assertRaises(n.UnsupportedEnvironment): n.controller_environment()

    def test_native_daemon_peer_and_environment(self):
        info = {"OSType":"linux", "OperatingSystem":"Ubuntu", "Name":"runner", "SecurityOptions":["name=seccomp"]}
        with patch.object(n.socket, "SO_PEERCRED", 17, create=True), patch.object(n.socket, "socket") as make_socket, patch.object(n.Path, "read_text", return_value="dockerd\n"), patch.object(n.os, "readlink", return_value="same"):
            peer = make_socket.return_value.__enter__.return_value
            peer.getsockopt.return_value = n.struct.pack("3i", 400, 0, 0)
            self.assertEqual(n.daemon_peer("unix:///run/docker.sock")["daemon_pid"], 400)
            for changes in ({"OSType":"windows"}, {"OperatingSystem":"Docker Desktop"}, {"SecurityOptions":["name=rootless"]}):
                with self.assertRaises(n.UnsupportedEnvironment): n.daemon_information({**info, **changes})
            with self.assertRaises(n.UnsupportedEnvironment): n.daemon_peer("unix:///tmp/forwarded.sock")
            peer.getsockopt.return_value = n.struct.pack("3i", 400, 1000, 1000)
            with self.assertRaises(n.UnsupportedEnvironment): n.daemon_peer("unix:///run/docker.sock")
            peer.getsockopt.return_value = n.struct.pack("3i", 400, 0, 0)
            with patch.object(n.Path, "read_text", return_value="socket-relay\n"):
                with self.assertRaises(n.UnsupportedEnvironment): n.daemon_peer("unix:///run/docker.sock")

    def test_rejected_native_peer_receipt_fields(self):
        def namespace_link(path):
            if path == "/proc/400/ns/user":
                raise PermissionError()
            return "different" if path == "/proc/400/ns/pid" else "same"

        for comm, expected in (("systemd", "systemd"), ("unrelated-process", "other")):
            with self.subTest(comm=comm), patch.object(n.socket, "SO_PEERCRED", 17, create=True), patch.object(n.socket, "socket") as make_socket, patch.object(n.Path, "read_text", return_value=comm), patch.object(n.os, "readlink", side_effect=namespace_link):
                peer = make_socket.return_value.__enter__.return_value
                peer.getsockopt.return_value = n.struct.pack("3i", 400, 0, 700)
                rejected = {}
                with self.assertRaisesRegex(n.UnsupportedEnvironment, "Socket peer is not the local rootful Docker daemon"):
                    n.daemon_peer("unix:///run/docker.sock", rejected=rejected)
                self.assertEqual(rejected, {
                    "pid": 400, "uid": 0, "comm": expected,
                    "namespace_matches": {"net": True, "pid": False, "user": None},
                })
                make_socket.assert_called_once()

    def test_listener_matches_newline_terminated_proc_table_rows(self):
        header = "Num       RefCount Protocol Flags    Type St Inode Path\n"
        listener = "00000000: 00000002 00000000 00010000 0001 01 912 /run/docker.sock\n"
        other = "00000000: 00000002 00000000 00010000 0001 01 913 /run/docker.sock \n"
        self.assertEqual(n.listening_inode(StringIO(header + listener + other), "/run/docker.sock"), "912")
        with self.assertRaisesRegex(n.UnsupportedEnvironment, "unique listening Docker socket inode"):
            n.listening_inode(StringIO(header + other), "/run/docker.sock")

    def test_rejected_listener_reports_only_allowlisted_counts(self):
        accepted = "0: 00000002 00000000 00010000 0001 01 912 /run/docker.sock"
        bad = "0: 00000002 00000000 00000000 0002 03 private /var/run/docker.sock"
        unrelated = accepted.replace("/run/docker.sock", "/run/unrelated.sock")
        rejected = {}
        with self.assertRaisesRegex(n.UnsupportedEnvironment, "unique listening Docker socket inode"):
            n.listening_inode([accepted, bad, unrelated], "/var/run/docker.sock", rejected)
        self.assertEqual(rejected, {
            "configured_path": "/var/run/docker.sock",
            "paths": {
                "/run/docker.sock": {"rows": 1, "accept_flag": 1, "stream_type": 1,
                                     "unconnected_state": 1, "valid_inode": 1, "listener_rows": 1},
                "/var/run/docker.sock": {"rows": 1, "accept_flag": 0, "stream_type": 0,
                                         "unconnected_state": 0, "valid_inode": 0, "listener_rows": 0},
            },
        })
        clean = {}
        self.assertEqual(n.listening_inode([accepted, bad, unrelated], "/run/docker.sock", clean), "912")
        self.assertEqual(clean, {})

    def test_systemd_properties_use_fixed_query_and_require_unique_fields(self):
        keys = ("Id", "ActiveState")
        valid = "Id=docker.socket\nActiveState=active\n"
        responses = (valid, "Id=docker.socket\nId=docker.socket\n", "Id=docker.socket\n",
                     "Id=docker.socket\nActiveState active\n", valid + "Unknown=ignored\n")
        for response in responses:
            with self.subTest(response=response), patch.object(n.subprocess, "run") as command:
                command.return_value.stdout = response
                if response == valid:
                    self.assertEqual(n.systemd_properties("docker.socket", keys),
                                     {"Id": "docker.socket", "ActiveState": "active"})
                else:
                    with self.assertRaisesRegex(n.UnsupportedEnvironment, "missing or ambiguous"):
                        n.systemd_properties("docker.socket", keys)
                command.assert_called_once_with(
                    ["/usr/bin/systemctl", "--system", "show", "--all", "--property=Id",
                     "--property=ActiveState", "docker.socket"],
                    env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
                    capture_output=True, text=True, timeout=5, check=True,
                )

    def test_socket_node_identity_requires_root_owned_socket(self):
        for uid, mode in ((0, stat.S_IFSOCK), (1000, stat.S_IFSOCK), (0, stat.S_IFREG)):
            node = SimpleNamespace(st_uid=uid, st_mode=mode, st_dev=31, st_ino=40, st_ctime_ns=41)
            with self.subTest(uid=uid, mode=mode), patch.object(n.Path, "lstat", autospec=True, return_value=node) as info:
                if (uid, mode) == (0, stat.S_IFSOCK):
                    self.assertEqual(n.socket_node_identity(), (31, 40, 41))
                else:
                    with self.assertRaisesRegex(n.UnsupportedEnvironment, "root-owned Unix socket"):
                        n.socket_node_identity()
                info.assert_called_once_with(Path("/run/docker.sock"))

    def test_systemd_socket_activation_requires_local_daemon_and_shared_listener(self):
        socket_unit = {
            "Id": "docker.socket", "LoadState": "loaded", "ActiveState": "active",
            "SubState": "running", "Accept": "no", "Triggers": "docker.service",
            "Listen": "/run/docker.sock (Stream)",
        }
        service_unit = {
            "Id": "docker.service", "LoadState": "loaded", "ActiveState": "active",
            "SubState": "running", "TriggeredBy": "docker.socket", "MainPID": "400",
        }
        inode_row = "0: 00000002 00000000 00010000 0001 01 912 /run/docker.sock"
        cases = (
            (None, None),
            ("wrong-peer", "Socket peer is not the local rootful Docker daemon"),
            ("accept", "active fixed local activation socket"),
            ("wrong-listen", "active fixed local activation socket"),
            ("wrong-triggers", "active fixed local activation socket"),
            ("wrong-triggered-by", "running activated Docker service"),
            ("inactive", "running activated Docker service"),
            ("wrong-exe", "not a rootful dockerd"),
            ("wrong-uid", "not a rootful dockerd"),
            ("foreign-namespace", "share the controller host namespaces"),
            ("ambiguous", "unique listening Docker socket inode"),
            ("not-listening", "unique listening Docker socket inode"),
            ("wrong-inode", "hold the same Docker listener"),
            ("manager-missing-inode", "hold the same Docker listener"),
            ("changing-node", "identity changed"),
            ("changing-service", "identity changed"),
        )
        for failure, expected in cases:
            with self.subTest(failure=failure):
                active_socket = dict(socket_unit)
                active_service = dict(service_unit)
                if failure == "accept":
                    active_socket["Accept"] = "yes"
                if failure == "wrong-listen":
                    active_socket["Listen"] = "/run/other.sock (Stream)"
                if failure == "wrong-triggers":
                    active_socket["Triggers"] = "other.service"
                if failure == "wrong-triggered-by":
                    active_service["TriggeredBy"] = "other.socket"
                if failure == "inactive":
                    active_service["ActiveState"] = "activating"
                rows = inode_row
                if failure == "ambiguous":
                    rows += "\n" + inode_row.replace("912 /run", "913 /var/run")
                if failure == "not-listening":
                    rows = rows.replace("00010000", "00000000")

                stat_rows = {
                    "/proc/1/comm": "systemd\n",
                    "/proc/2/comm": "systemd\n",
                    "/proc/400/comm": "dockerd\n",
                    "/proc/400/status": "Uid: 0 0 0 0\n",
                }
                if failure == "wrong-uid":
                    stat_rows["/proc/400/status"] = "Uid: 0 1000 0 0\n"
                links = {
                    "/proc/400/exe": "/usr/bin/other" if failure == "wrong-exe" else "/usr/bin/dockerd",
                    "/proc/1/fd/7": "socket:[913]" if failure == "manager-missing-inode" else "socket:[912]",
                    "/proc/400/fd/3": "socket:[913]" if failure == "wrong-inode" else "socket:[912]",
                }
                if failure == "foreign-namespace":
                    links["/proc/400/ns/net"] = "foreign"
                directories = {"/proc/1/fd": [Path("/proc/1/fd/7")], "/proc/400/fd": [Path("/proc/400/fd/3")]}
                repeated_service = dict(active_service)
                if failure == "changing-service":
                    repeated_service["MainPID"] = "401"
                node_after = (0, 2, 0) if failure == "changing-node" else (0, 1, 0)
                commands = [active_socket, active_service, repeated_service]

                with (
                    patch.object(n.socket, "SO_PEERCRED", 17, create=True),
                    patch.object(n.socket, "socket") as make_socket,
                    patch.object(n.Path, "read_text", autospec=True, side_effect=lambda path: stat_rows[str(path)]),
                    patch.object(n.Path, "iterdir", autospec=True, side_effect=lambda path: directories[str(path)]),
                    patch.object(n.Path, "open", return_value=StringIO(rows + "\n")),
                    patch.object(n.os, "readlink", side_effect=lambda path: links.get(str(path), "shared")),
                    patch.object(n, "systemd_properties", side_effect=commands) as properties,
                    patch.object(n, "socket_node_identity", side_effect=[(0, 1, 0), node_after]),
                ):
                    peer = make_socket.return_value.__enter__.return_value
                    peer_pid = 2 if failure == "wrong-peer" else 1
                    peer.getsockopt.return_value = n.struct.pack("3i", peer_pid, 0, 0)
                    if expected:
                        with self.assertRaisesRegex(n.UnsupportedEnvironment, expected):
                            n.daemon_peer("unix:///run/docker.sock")
                    else:
                        evidence = n.daemon_peer("unix:///run/docker.sock")
                        self.assertEqual(evidence, {
                            "daemon": "local-rootful-dockerd", "daemon_pid": 400,
                            "host_namespaces": "matched", "socket_activation": "systemd-verified",
                        })
                        self.assertEqual([call.args[0] for call in properties.call_args_list],
                                         ["docker.socket", "docker.service", "docker.service"])
                    if failure == "wrong-peer":
                        properties.assert_not_called()

    def test_create_has_no_published_ports_and_records_exact_id(self):
        with tempfile.TemporaryDirectory() as directory:
            harness = a.Harness(Path(directory))
            harness.image = "fixture-image-reference"
            harness.fixture = {"domain":"contract.test"}
            calls = []
            harness.docker = lambda *args: calls.append(args) or "a"*64 + "\n"
            harness.create("proxy", Path(directory) / "public-config")
            self.assertEqual(harness.container_ids, {"proxy":"a"*64})
            self.assertNotIn("--publish", calls[0])
            self.assertNotIn("--publish-all", calls[0])
            self.assertIn("--read-only", calls[0])
            self.assertEqual(calls[0][calls[0].index("--network")+1], harness.network)

    def test_target_revalidated_before_observations(self):
        with tempfile.TemporaryDirectory() as directory:
            harness = a.Harness(Path(directory))
            harness.target = {"address":"172.30.1.2", "http":80, "https":443, "transport":"owned-internal-ipv4"}
            harness.checked_target = lambda: {**harness.target, "address":"172.30.1.4"}
            with self.assertRaises(ValueError): harness.listener_manifest()

    def test_invalid_listener_stops_before_request(self):
        valid = {"schema":1, "domain":"contract.test", "listeners":{
            "address":"172.30.1.2", "http":80, "https":443, "transport":"owned-internal-ipv4"}}
        for update in ({"address":"127.0.0.1"}, {"address":"203.0.113.1"}, {"address":"fixture.test"},
                       {"http":28080}, {"https":True}, {"transport":"published"}):
            with self.subTest(update=update), patch.object(m, "request") as request:
                changed = copy.deepcopy(valid)
                changed["listeners"].update(update)
                with self.assertRaises(ValueError): m.observe(changed, {})
                request.assert_not_called()

    def test_tls_connects_only_declared_address_and_preserves_name(self):
        with patch.object(m, "fixture_socket") as connect:
            from unittest.mock import Mock
            context = Mock()
            connection = m.LocalTLS("alpha.contract.test", 443, context, {"address":"172.30.1.2"})
            connection.connect()
            connect.assert_called_once_with({"address":"172.30.1.2"}, 443)
            context.wrap_socket.assert_called_once_with(connect.return_value, server_hostname="alpha.contract.test")

    def test_peer_rejection_precedes_any_daemon_command(self):
        with tempfile.TemporaryDirectory() as directory:
            harness = a.Harness(Path(directory))
            with patch.object(a, "controller_environment", return_value={}), patch.object(harness, "pin_docker_endpoint"), patch.object(a, "daemon_peer", side_effect=n.UnsupportedEnvironment("peer unavailable")), patch.object(harness, "docker") as docker:
                with self.assertRaises(n.UnsupportedEnvironment): harness.setup()
                docker.assert_not_called()
            self.assertEqual(harness.attempted_resources, [])

    def test_owned_kernel_bridge_route(self):
        network, *_rest = self.fixture()
        target = {"address":"172.30.1.2"}
        link = {"ifname":"pc123456abcdef", "ifindex":7, "flags":["UP"], "linkinfo":{"info_kind":"bridge"}}
        address = {"ifname":"pc123456abcdef", "ifindex":7, "addr_info":[{"family":"inet", "local":"172.30.1.1", "prefixlen":24}]}
        route = {"dst":"172.30.1.2", "dev":"pc123456abcdef", "prefsrc":"172.30.1.1"}
        args = [network, target, "pc123456abcdef", [link], [address], [route]]
        self.assertEqual(n.bridge_binding(*args), {"device":"pc123456abcdef", "ifindex":7, "source":"172.30.1.1"})
        for location, changes in ((5,{"dev":"other0"}), (5,{"gateway":"172.30.1.4"}), (5,{"prefsrc":"172.30.1.5"}), (3,{"linkinfo":{"info_kind":"veth"}}), (4,{"ifindex":8})):
            changed = copy.deepcopy(args)
            changed[location][0].update(changes)
            with self.assertRaises(n.UnsupportedEnvironment): n.bridge_binding(*changed)

    def test_socket_bound_to_device_source_and_fixed_target(self):
        listeners = {"address":"172.30.1.2", "binding":{"device":"pc123456abcdef", "ifindex":7, "source":"172.30.1.1"}}
        with patch.object(m.socket, "SO_BINDTODEVICE", 25, create=True), patch.object(m.socket, "if_nametoindex", return_value=7), patch.object(m.socket, "socket") as create:
            sock = create.return_value
            sock.getsockopt.return_value = b"pc123456abcdef\0"
            sock.getsockname.return_value = ("172.30.1.1", 30200)
            self.assertIs(m.fixture_socket(listeners, 443), sock)
            sock.setsockopt.assert_called_once_with(m.socket.SOL_SOCKET, 25, b"pc123456abcdef\0")
            sock.bind.assert_called_once_with(("172.30.1.1", 0))
            sock.connect.assert_called_once_with(("172.30.1.2", 443))
            with patch.object(m.socket, "if_nametoindex", return_value=8):
                with self.assertRaises(m.TransportUnavailable): m.fixture_socket(listeners, 443)
            sock.reset_mock()
            sock.setsockopt.side_effect = PermissionError("fixture permission")
            with self.assertRaises(m.TransportUnavailable): m.fixture_socket(listeners, 80)
            sock.connect.assert_not_called()
            sock.close.assert_called_once()

    def test_bridge_name_is_unused_before_creation(self):
        with patch.object(n.socket, "if_nameindex", return_value=[(1,"lo"), (7,"pc123456abcdef")]):
            with self.assertRaises(n.UnsupportedEnvironment): n.require_unused_bridge("pc123456abcdef")
            n.require_unused_bridge("pcabcdef123456")

    def test_interruption_during_socket_binding_closes_socket(self):
        listeners = {"address":"172.30.1.2", "binding":{"device":"pc123456abcdef", "ifindex":7, "source":"172.30.1.1"}}
        with patch.object(m.socket, "SO_BINDTODEVICE", 25, create=True), patch.object(m.socket, "if_nametoindex", return_value=7), patch.object(m.socket, "socket") as create:
            create.return_value.setsockopt.side_effect = coordinator.ExecutionStopped("fixture stop")
            with self.assertRaises(coordinator.ExecutionStopped): m.fixture_socket(listeners, 443)
            create.return_value.close.assert_called_once()
            create.return_value.connect.assert_not_called()

    def test_http_uses_same_bound_transport(self):
        listeners = {"address":"172.30.1.2"}
        with patch.object(m, "fixture_socket") as connect:
            connection = m.LocalHTTP(listeners, 80)
            connection.connect()
            connect.assert_called_once_with(listeners, 80)

    def test_unsupported_receipt_and_empty_cleanup(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "evidence"
            with patch.object(sys, "argv", ["run.py", "--output", str(output)]), patch.object(coordinator.signal, "signal"), patch.object(coordinator.signal, "alarm"), patch.object(a.Harness, "setup", side_effect=n.UnsupportedEnvironment("native host unavailable")):
                self.assertEqual(coordinator.main(), 2)
            receipt = json.loads((output / "receipt.json").read_text())
            self.assertEqual(receipt["environment_state"], "unsupported")
            self.assertEqual(receipt["cases"], [])
            self.assertEqual(receipt["cleanup"], [])

if __name__ == "__main__":
    unittest.main()
