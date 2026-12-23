"""
tests/test_demo_app.py — exercises app.py's own two endpoints in both
states: slice not loaded (503) and slice loaded (a real computed score).

This test does NOT start a real licence service over HTTP — that full
activate/renew/revoke lifecycle is already proven end to end in
canvas-logic-poc's own tests/test_licence_service.py. Here, the app's
real startup event is left to fail closed (no MEMINTEL_LICENCE_SERVICE_URL
set, matching a real misconfigured or not-yet-licensed deploy), then the
slice is loaded directly via common.bundle + common.multiloader — the same
two calls logic_loader.startup() makes internally — to reach the "loaded"
state without a second running service. What this proves: app.py's own
route logic (the safe_import/503 pattern, and the real compute call)
behaves correctly in both states.

Local-dev-only note: building a real release needs the plaintext 16 files,
which live in the SIBLING repo, ../canvas-logic-poc/logic/. That path
reference is fine for this local test (both are on this machine, inside
the same throwaway poc_workspace/, before either becomes its own pushed
repo) but this app's own deploy never does this — it only ever receives
release.enc, already built and encrypted, from canvas-logic-poc's own
pipeline. See DEPLOY-GUIDE.md.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

SIBLING_LOGIC_ROOT = ROOT.parent / "canvas-logic-poc" / "logic"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMINTEL_SITE_FINGERPRINT", "demo-test-fingerprint")
    monkeypatch.setenv("MEMINTEL_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("MEMINTEL_LICENCE_SERVICE_URL", raising=False)  # startup() fails closed, on purpose

    for name in list(sys.modules):
        if name in ("app", "fixtures") or name.startswith(("gateway.", "common.", "api.", "core.")):
            del sys.modules[name]

    from fastapi.testclient import TestClient
    import app as app_module

    with TestClient(app_module.app) as c:
        yield c


def test_dashboard_serves_html(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
    assert "canvas-logic-poc" in r.text


@pytest.mark.skipif(not SIBLING_LOGIC_ROOT.is_dir(), reason="sibling canvas-logic-poc/logic not present on this machine")
def test_locked_then_loaded_then_locked_again(client):
    import fixtures
    from common import bundle, multiloader

    # 1. Slice not loaded (no licence service reachable) — the real,
    #    unmodified failure mode a fresh deploy with no licence yet has.
    r = client.get("/health")
    assert r.json()["intelligence_slice_loaded"] is False

    r = client.post("/demo/compliance-score")
    assert r.status_code == 503
    assert r.json()["detail"]["error"] == "feature_locked"

    # 2. Load the slice directly — same two calls logic_loader.startup()
    #    makes once it has a real licence and release key.
    fixtures.install()
    built = bundle.build(SIBLING_LOGIC_ROOT, "demo-test")
    code_by_name = bundle.open_release(built.encrypted, built.key, "demo-test")
    loaded = multiloader.load(code_by_name)

    try:
        r = client.get("/health")
        assert r.json()["intelligence_slice_loaded"] is True

        r = client.post("/demo/compliance-score", params={"account_id": "acct-1", "period": "2026-12"})
        assert r.status_code == 200
        body = r.json()
        assert body["account_id"] == "acct-1"
        # Same fixed inputs as canvas-logic-poc's own test_roundtrip.py —
        # same expected score, computed independently here for the same reason.
        assert body["score"] == pytest.approx(round(
            0.30 * (9 / 10 * 100.0)
            + 0.25 * (95000.0 / 100000.0 * 100.0)
            + 0.25 * (18 / 20 * 100.0)
            + 0.20 * (100.0 - (40000.0 / (2000000.0 * 0.05) * 100.0)),
            1,
        ))
    finally:
        multiloader.unload(loaded)

    # 3. Unloaded again — a restart (or a never-renewed licence) leaves it locked.
    r = client.get("/health")
    assert r.json()["intelligence_slice_loaded"] is False
    r = client.post("/demo/compliance-score")
    assert r.status_code == 503
