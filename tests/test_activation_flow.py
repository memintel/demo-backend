"""
tests/test_activation_flow.py — runs a REAL licence service (canvas-logic-poc's
cloud/api.py, over an actual TCP socket, not an in-memory ASGI transport)
and drives logic_loader.startup() against it for real, twice: once to
activate from nothing, once more to renew using the persisted identity.

This exists because the first version of logic_loader.py had a real bug
found by reading the code closely: it called the single-use /v1/activate
endpoint twice with two different, throwaway key pairs, and discarded the
site_secret every /renew call needs — meaning renewal would always have
failed with 401 the first time it was tried. Reading code finds that kind
of bug; only running it proves the fix. See common/site_identity.py and
gateway/logic_loader.py's own comments for the fix itself.

Local-dev-only, like test_demo_app.py: needs the sibling canvas-logic-poc
repo on disk to import its licence service. Skips cleanly if absent.
"""

from __future__ import annotations

import socket
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SIBLING_ROOT = ROOT.parent / "canvas-logic-poc"
sys.path.insert(0, str(ROOT))

pytestmark = pytest.mark.skipif(
    not SIBLING_ROOT.is_dir(), reason="sibling canvas-logic-poc repo not present on this machine"
)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture()
def licence_service_url(tmp_path, monkeypatch):
    sys.path.insert(0, str(SIBLING_ROOT))
    for name in list(sys.modules):
        if name == "cloud" or name.startswith("cloud."):
            del sys.modules[name]

    monkeypatch.setenv("ADMIN_TOKEN", "test-admin-token")
    monkeypatch.setenv("LICENCE_SERVICE_DATA", str(tmp_path / "licence-data"))
    monkeypatch.setenv("LICENCE_TTL_SECONDS", "3600")

    import uvicorn
    import cloud.api as api_module

    port = _free_port()
    config = uvicorn.Config(api_module.app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(50):
        if server.started:
            break
        time.sleep(0.05)
    else:
        raise RuntimeError("licence service did not start in time")

    base_url = f"http://127.0.0.1:{port}"
    yield base_url, api_module

    server.should_exit = True
    thread.join(timeout=5)


@pytest.mark.asyncio
async def test_activate_then_renew_against_a_real_service(tmp_path, monkeypatch, licence_service_url):
    base_url, api_module = licence_service_url

    import httpx
    from common import crypto

    admin_headers = {"Authorization": "Bearer test-admin-token"}
    async with httpx.AsyncClient(base_url=base_url, timeout=10.0) as client:
        r = await client.post(
            "/admin/releases",
            headers=admin_headers,
            json={"version": "v1", "fingerprint": "deadbeef", "key_b64": crypto.b64e(crypto.new_key())},
        )
        assert r.status_code == 200

        r = await client.post("/admin/sites", headers=admin_headers, json={"label": "activation-flow-test"})
        assert r.status_code == 200
        activation_token = r.json()["activation_token"]

    # Point gateway.logic_loader at this real, running service.
    monkeypatch.setenv("MEMINTEL_LICENCE_SERVICE_URL", base_url)
    monkeypatch.setenv("MEMINTEL_SITE_FINGERPRINT", "activation-flow-test-fingerprint")
    monkeypatch.setenv("MEMINTEL_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("MEMINTEL_ACTIVATION_TOKEN", activation_token)
    monkeypatch.setenv("MEMINTEL_RELEASE_PATH", str(tmp_path / "release.enc"))
    (tmp_path / "release.enc").write_bytes(b"not-a-real-release-file")

    for name in list(sys.modules):
        if name.startswith("gateway.") or name.startswith("common."):
            del sys.modules[name]
    from gateway import logic_loader
    from common import site_identity

    # First call: activates from nothing. Expected to fail at the release
    # file step (it's not a real encrypted release in this test) — that's
    # fine; this test is about the ACTIVATION call succeeding and the
    # identity being persisted correctly, not about loading real modules
    # (tests/test_demo_app.py already covers that, separately).
    with pytest.raises(Exception):
        await logic_loader.startup()

    identity = site_identity.load(Path(tmp_path / "state"))
    assert identity is not None, "activation did not persist an identity at all"
    assert identity.site_secret, "activation succeeded but did not persist the site_secret — the exact bug this test guards against"

    # Second call: no MEMINTEL_ACTIVATION_TOKEN needed this time (the
    # token is single-use and already spent) — this exercises the /renew
    # path using the persisted site_secret.
    monkeypatch.delenv("MEMINTEL_ACTIVATION_TOKEN", raising=False)
    with pytest.raises(Exception):
        await logic_loader.startup()  # fails at the release-file step again, which is fine

    # If the site_secret had been lost or wrong, this /renew call would
    # have failed with 401 before ever reaching the release-file step —
    # confirm it actually got past authentication by checking the licence
    # service's own event log for a second licence_issued event.
    import cloud.store as store_module

    db = store_module.Store(Path(tmp_path / "licence-data") / "licence.db")
    events = [e["kind"] for e in db.events(identity.site_id)]
    assert events.count("licence_issued") == 2, f"expected 2 licences issued (activate + renew), got: {events}"
