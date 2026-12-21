"""Every API path the frontend calls (bits-lost-found/src/lib/api.ts) must exist on the
backend with the same HTTP method. Catches drift like the old /api/claim vs /api/claims."""
import re
from pathlib import Path

import main

API_TS = Path(__file__).resolve().parents[2] / "bits-lost-found" / "src" / "lib" / "api.ts"
CALL_START = re.compile(r"request(?:<[^>]*>)?\(")


def _call_args(source: str):
    """Yield the argument text of every request(...) call (balanced parentheses)."""
    for m in CALL_START.finditer(source):
        depth, i = 1, m.end()
        while depth and i < len(source):
            depth += {"(": 1, ")": -1}.get(source[i], 0)
            i += 1
        yield source[m.end(): i - 1]


def frontend_calls():
    calls = set()
    for args in _call_args(API_TS.read_text()):
        url = re.match(r"\s*[`\"](/api/[^`\"]*)", args)
        if not url:
            continue
        path = re.sub(r"\$\{[^}]*\}", "{param}", url.group(1)).split("?")[0]
        method = re.search(r"method:\s*\"(\w+)\"", args)
        calls.add((method.group(1) if method else "GET", path))
    return calls


def backend_routes():
    routes = set()
    for r in main.app.routes:
        for m in getattr(r, "methods", set()) or set():
            routes.add((m, re.sub(r"\{[^}]+\}", "{param}", r.path)))
    return routes


def test_frontend_calls_match_backend_routes():
    calls = frontend_calls()
    assert len(calls) >= 11, calls  # sanity: the regex found the client functions
    missing = calls - backend_routes()
    assert not missing, f"frontend calls routes the backend does not serve: {missing}"
