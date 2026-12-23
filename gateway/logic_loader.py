"""
gateway/logic_loader.py — called once at startup to activate (or renew) a
licence and load the locked Intelligence slice into memory.

This file is identical to the one proposed for client-edelweiss-backend in
../edelweiss-gate-patch/src/core/logic_loader.py (that patch is documented
but not applied — see this workspace's DEPLOY-GUIDE.md for why this round
uses a standalone demo app instead). It is generic: nothing in it is
specific to this app, only to the `common` package it imports, which this
repo vendors a copy of at ./common/ (same files as canvas-logic-poc's own
common/ — see that folder's README for why duplication across the two
independent repos is the accepted tradeoff here, over a shared package
dependency neither repo's pipeline needs yet).

What this does, in order, on startup:
  1. Load (or, on first run, create) this site's identity — a persistent
     X25519 key pair sealed to this machine's MEMINTEL_SITE_FINGERPRINT.
  2. If not yet activated, redeem MEMINTEL_ACTIVATION_TOKEN against the
     licence service named by MEMINTEL_LICENCE_SERVICE_URL.
  3. Verify the returned licence, unwrap the release key.
  4. Read the encrypted release file (path from MEMINTEL_RELEASE_PATH —
     shipped alongside this backend's own deploy, not fetched over the
     network at startup, so a network blip does not block boot) and decrypt
     it with the unwrapped key.
  5. Load all 16 modules into sys.modules under their real names.
  6. Start a background task that renews on a timer and, if the server
     starts refusing renewal (licence revoked), simply stops renewing —
     consistent with reports/A4-licence-poc.md's documented limit: a
     revoke does not reach into a running process and erase already-loaded
     code; it only stops the NEXT hand-out. The feature stays correct and
     working until the current licence's expires_at, then stops renewing
     and the slice is gone on the next restart.

What this deliberately does NOT do: fall back to "run anyway" on any
error. If activation or decryption fails, this backend should start with
the Intelligence slice simply absent (every route served by it returns
503 via logic_gate.locked_http_exception) — not crash the whole app, and
not run unlicensed. Call `startup()` and swallow its exceptions at the
call site for exactly this reason; see PATCH.md.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import structlog

from common import bundle, crypto, licence, multiloader, site_identity

log = structlog.get_logger(__name__)

_STATE_DIR = Path(os.environ.get("MEMINTEL_STATE_DIR", "/data/memintel"))
_LICENCE_SERVICE_URL = os.environ.get("MEMINTEL_LICENCE_SERVICE_URL", "")
_RELEASE_PATH = Path(os.environ.get("MEMINTEL_RELEASE_PATH", "/opt/memintel/release.enc"))
_RENEW_EVERY_SECONDS = float(os.environ.get("MEMINTEL_RENEW_INTERVAL_SECONDS", str(4 * 3600)))

_loaded_module_names: list[str] = []


class StartupError(Exception):
    pass


async def startup() -> None:
    """Call once from this backend's FastAPI startup event. Raises
    StartupError on any failure — catch it at the call site and continue
    booting without the slice; do not let this take the whole app down."""
    if not _LICENCE_SERVICE_URL:
        raise StartupError("MEMINTEL_LICENCE_SERVICE_URL is not set")

    import httpx

    identity = site_identity.load(_STATE_DIR)
    site_id = os.environ.get("MEMINTEL_SITE_ID", "")

    async with httpx.AsyncClient(base_url=_LICENCE_SERVICE_URL, timeout=10.0) as client:
        if identity is None:
            token = os.environ.get("MEMINTEL_ACTIVATION_TOKEN", "")
            if not token:
                raise StartupError("no stored identity and MEMINTEL_ACTIVATION_TOKEN is not set")
            # The activation token is single-use (closes F1 — see
            # cloud/store.py's redeem_activation) so there is exactly ONE
            # /v1/activate call: the real key pair is generated first, then
            # activated with its own public half, then sealed to disk
            # together with the site_secret the response carries — every
            # later /renew call needs that exact secret.
            private = crypto.new_exchange_key()
            resp = await client.post(
                "/v1/activate",
                json={"activation_token": token, "exchange_public_b64": crypto.exchange_public_b64(private)},
            )
            resp.raise_for_status()
            body = resp.json()
            identity = site_identity.create(
                _STATE_DIR, body["site_id"], site_secret=body["site_secret"], private=private
            )
            site_id = identity.site_id
            envelope = body["licence"]
            trust_public_b64 = body["trust_public_key"]
        else:
            site_id = identity.site_id
            resp = await client.get("/v1/trust")
            resp.raise_for_status()
            trust_public_b64 = resp.json()["trust_public_key"]
            resp = await client.post(f"/v1/sites/{site_id}/renew", headers=_site_auth_headers(identity))
            resp.raise_for_status()
            envelope = resp.json()["licence"]

    trust_public = crypto.load_public_key(trust_public_b64)
    lic, release_key = licence.verify_and_open(
        envelope,
        trust_public_key=trust_public,
        site_id=site_id,
        site_exchange_private=identity.exchange_private,
        last_seen_nonce=identity.last_seen_nonce,
    )
    if not licence.is_live(lic):
        raise StartupError("received licence is already expired")
    site_identity.remember_nonce(_STATE_DIR, identity, lic.nonce)

    if not _RELEASE_PATH.is_file():
        raise StartupError(f"release file not found at {_RELEASE_PATH}")
    encrypted = _RELEASE_PATH.read_bytes()
    code_by_name = bundle.open_release(encrypted, release_key, lic.release_version)

    global _loaded_module_names
    _loaded_module_names = multiloader.load(code_by_name)
    log.info("intelligence_slice_loaded", version=lic.release_version, modules=len(_loaded_module_names))

    asyncio.create_task(_renew_loop(lic))


def _site_auth_headers(identity) -> dict[str, str]:
    """PoC-grade: the per-site secret from activation, sealed alongside the
    rest of the identity (see common/site_identity.py) — a real secret
    store would hold this in production instead; see
    ip_lock_rnd_docs/12-decisions-needed.md."""
    return {"Authorization": f"Bearer {identity.site_secret or ''}"}


async def _renew_loop(current_licence) -> None:
    import httpx

    lic = current_licence
    while True:
        await asyncio.sleep(_RENEW_EVERY_SECONDS)
        try:
            identity = site_identity.load(_STATE_DIR)
            async with httpx.AsyncClient(base_url=_LICENCE_SERVICE_URL, timeout=10.0) as client:
                resp = await client.post(f"/v1/sites/{identity.site_id}/renew", headers=_site_auth_headers(identity))
                resp.raise_for_status()
                body = resp.json()
                trust_public = crypto.load_public_key(body["trust_public_key"])
                new_lic, _key = licence.verify_and_open(
                    body["licence"],
                    trust_public_key=trust_public,
                    site_id=identity.site_id,
                    site_exchange_private=identity.exchange_private,
                    last_seen_nonce=identity.last_seen_nonce,
                )
            site_identity.remember_nonce(_STATE_DIR, identity, new_lic.nonce)
            lic = new_lic
            log.info("licence_renewed", expires_at=lic.expires_at)
        except Exception as exc:
            # Deliberately does not unload the already-running slice here —
            # see this file's own module docstring for why that is correct,
            # not an oversight. It just stops getting fresher licences.
            log.warning("licence_renew_failed", error=str(exc))
