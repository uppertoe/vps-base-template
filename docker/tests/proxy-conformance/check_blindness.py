#!/usr/bin/env python3
"""Narrow static guard for the observer module, not a proof of arbitrary Python safety."""
import ast
from pathlib import Path
import re

ALLOWED_IMPORTS = {"ipaddress", "http.client", "re", "socket", "ssl", "time", "warnings"}
FORBIDDEN_CALLS = {"open", "eval", "exec", "compile", "__import__", "globals", "locals", "getattr"}
FORBIDDEN_ATTRIBUTES = {"read_text", "read_bytes", "write_text", "write_bytes", "glob", "rglob", "iterdir",
                        "system", "popen", "Popen", "run", "getenv", "environ", "load_cert_chain"}
IMPLEMENTATION_TERMS = re.compile(r"caddy|docker|render-caddy|admin\.sock|/config/|\.caddy|source_files", re.I)


def check(text):
    failures = []
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Import):
            if any(alias.name not in ALLOWED_IMPORTS for alias in node.names):
                failures.append(f"line {node.lineno}: non-observation import")
        if isinstance(node, ast.ImportFrom):
            failures.append(f"line {node.lineno}: module import boundary must stay explicit")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_CALLS:
            failures.append(f"line {node.lineno}: filesystem or dynamic-code access")
        if isinstance(node, ast.Attribute) and node.attr in FORBIDDEN_ATTRIBUTES:
            failures.append(f"line {node.lineno}: source, environment or process access")
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and IMPLEMENTATION_TERMS.search(node.value):
            failures.append(f"line {node.lineno}: implementation-specific string")
    return failures


if __name__ == "__main__":
    failures = check(Path(__file__).with_name("observations.py").read_text())
    for failure in failures:
        print(failure)
    print("observer static boundary: " + ("FAIL" if failures else "PASS"))
    raise SystemExit(bool(failures))
