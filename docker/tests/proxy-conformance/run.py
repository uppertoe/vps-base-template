#!/usr/bin/env python3
"""Coordinate the sole reference adapter and implementation-blind observations."""
import argparse
import json
from pathlib import Path
import signal
import ssl
import sys
import time

from adapter import Harness
from native import UnsupportedEnvironment
from observations import coverage, failure_line, observe, outcome, TransportUnavailable


class ExecutionStopped(RuntimeError):
    """Controller interruption must not be swallowed by recoverable I/O handlers."""


def stop(_number, _frame):
    raise ExecutionStopped("Interrupted or exceeded the 300-second execution bound")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New empty local evidence directory")
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    harness = Harness(output)
    report = {"cases": [], "observations": []}

    signal.signal(signal.SIGALRM, stop)
    signal.signal(signal.SIGTERM, stop)
    signal.alarm(300)
    try:
        harness.setup()
        manifest = harness.listener_manifest()
        (output / "listener-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        observe(manifest, report)
    except (UnsupportedEnvironment, TransportUnavailable) as error:
        harness.receipt["environment_state"] = "unsupported"
        harness.receipt["harness_error"] = str(error)
    except (Exception, KeyboardInterrupt) as error:
        harness.receipt["harness_error"] = str(error)
    finally:
        signal.alarm(0)
        cleanup_start = time.monotonic()
        harness.receipt["execution_seconds"] = round(cleanup_start - harness.started, 4)
        harness.cleanup()
        receipt = harness.receipt
        receipt.update(report)
        try:
            receipt["coverage"] = coverage(receipt["cases"])
        except ValueError as error:
            receipt["harness_error"] = str(error)
            receipt["coverage"] = {"full_contract": "unverified", "selected_scope": "invalid case mapping"}
        receipt["client"] = {"python": sys.version, "openssl": ssl.OPENSSL_VERSION}
        receipt["cleanup_seconds"] = round(time.monotonic() - cleanup_start, 4)
        receipt["finished_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        receipt["result"], exit_code = outcome(receipt)
        (output / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")
    for case in receipt["cases"]:
        if case["state"] != "pass":
            print(failure_line(case))
    print(json.dumps({"result": receipt["result"], "receipt": str(output / "receipt.json")}))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
