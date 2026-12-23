"""
gateway/logic_gate.py — the helper a route uses to ask "is the locked
slice loaded right now", and to turn "it isn't" into a clean response.

This file is identical to the one proposed for client-edelweiss-backend in
../edelweiss-gate-patch/src/core/logic_gate.py — fully generic, nothing in
it is specific to this demo app. See that folder's PATCH.md for why a real
backend needs this at 3 of its 4 touch points (a plain top-level
`from X import Y` on a sometimes-absent module crashes the whole file, not
just one route) — this app's own app.py uses the same pattern once, in its
one real endpoint.
"""

from __future__ import annotations

import importlib
from typing import Any


class LogicLocked(Exception):
    """Raised by safe_import/require_module when a locked module is not
    currently loaded — no licence, licence expired/revoked, or this build
    was never given the release at all. Callers turn this into whatever
    their layer's "not available" shape is (an HTTP 503, a skipped job, a
    tool left unregistered) — this module does not assume which."""

    def __init__(self, module_name: str):
        self.module_name = module_name
        super().__init__(f"locked: {module_name} is not loaded on this install")


def is_licensed(module_name: str) -> bool:
    import sys

    return module_name in sys.modules


def safe_import(module_name: str) -> Any:
    """Use this in place of a top-level `from X import Y` for anything
    under the locked slice, called from inside a request handler or a
    registration function — never at module import time. Returns the
    module (not a specific attribute), so callers do `mod = safe_import(...)`
    then `mod.StateEngine(...)`."""
    try:
        return importlib.import_module(module_name)
    except ModuleNotFoundError as exc:
        # When NOTHING of the slice is loaded yet, Python fails on the
        # first missing ANCESTOR package, not on module_name itself —
        # e.g. importing "a.b.c" with none of a/a.b/a.b.c present names
        # "a" in the exception, not "a.b.c". Checking the structured
        # exc.name (not the message text) catches both that case and the
        # case where the leaf itself is what's missing.
        missing = exc.name or ""
        if module_name == missing or module_name.startswith(missing + "."):
            raise LogicLocked(module_name) from exc
        raise  # a different, real ModuleNotFoundError — do not hide it


LOCKED_RESPONSE_BODY = {
    "error": "feature_locked",
    "message": "This feature is not available on this install.",
}


def locked_http_exception(module_name: str):
    """FastAPI-flavoured convenience: an HTTPException ontology_api.py and
    similar routers can raise straight from a `except LogicLocked:` clause.
    Imported lazily inside this function so this file has no hard
    dependency on fastapi for callers that do not need it (e.g. scheduler_job.py)."""
    from fastapi import HTTPException, status

    return HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=LOCKED_RESPONSE_BODY)
