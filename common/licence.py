"""
common/licence.py — the signed licence payload, and checking one.

A licence says: "this site, this release, valid until this time, and here
is the release key wrapped so only this site can open it." It is signed by
the licence service's Ed25519 key, so the backend can check it came from
us and was not edited, without trusting the network it arrived over.

Fixes folded in from reports/A4-licence-poc.md, findings F5 and F6 (not
fully fixable without a trusted clock, but made harder here):
  - every licence carries a `nonce`, and the holder must echo the nonce it
    was last issued back on the next renewal request, so a saved licence
    cannot be replayed after a restart as if it were fresh (F6).
  - expiry is still checked against the local clock (F5 is not solved by
    this file alone — a monotonic, tamper-evident clock is a hardware
    problem, out of scope for this PoC).
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from typing import Any

from . import crypto
from .crypto import Wrapped


class LicenceError(Exception):
    pass


@dataclass
class Licence:
    licence_id: str
    site_id: str
    issued_at: float
    expires_at: float
    release_version: str
    release_fingerprint: str
    nonce: str
    wrapped_key: Wrapped

    def to_payload(self) -> dict[str, Any]:
        return {
            "licence_id": self.licence_id,
            "site_id": self.site_id,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
            "release_version": self.release_version,
            "release_fingerprint": self.release_fingerprint,
            "nonce": self.nonce,
            "wrapped_key": self.wrapped_key.to_dict(),
        }

    @staticmethod
    def from_payload(p: dict[str, Any]) -> "Licence":
        return Licence(
            licence_id=p["licence_id"],
            site_id=p["site_id"],
            issued_at=p["issued_at"],
            expires_at=p["expires_at"],
            release_version=p["release_version"],
            release_fingerprint=p["release_fingerprint"],
            nonce=p["nonce"],
            wrapped_key=Wrapped.from_dict(p["wrapped_key"]),
        )


def issue(
    signing_key,
    *,
    site_id: str,
    release_version: str,
    release_fingerprint: str,
    site_exchange_public_b64: str,
    release_key: bytes,
    ttl_seconds: float,
) -> dict[str, Any]:
    """Builds and signs a new licence. `release_key` is wrapped to the
    site's own exchange public key — the licence service never sends the
    key in the clear, and a licence for site A cannot be replayed at site B
    (the wrap context binds site_id and licence_id, below)."""
    now = time.time()
    licence_id = str(uuid.uuid4())
    context = f"{site_id}|{licence_id}|{release_version}".encode("utf-8")
    wrapped = crypto.wrap(release_key, site_exchange_public_b64, context=context)
    lic = Licence(
        licence_id=licence_id,
        site_id=site_id,
        issued_at=now,
        expires_at=now + ttl_seconds,
        release_version=release_version,
        release_fingerprint=release_fingerprint,
        nonce=str(uuid.uuid4()),
        wrapped_key=wrapped,
    )
    return crypto.sign(signing_key, lic.to_payload())


def verify_and_open(
    envelope: dict[str, Any],
    *,
    trust_public_key,
    site_id: str,
    site_exchange_private,
    expected_fingerprint: str | None = None,
    last_seen_nonce: str | None = None,
) -> tuple[Licence, bytes]:
    """Checks the signature, the site, the fingerprint (if given) and the
    nonce chain (if given), then unwraps and returns the release key.
    Raises LicenceError on anything wrong. Does not check expiry — callers
    check that against their own clock, at the moment they decide whether
    to keep the feature unlocked (see the Edelweiss patch's logic_loader.py)."""
    try:
        payload = crypto.verify(trust_public_key, envelope)
        lic = Licence.from_payload(payload)
    except (crypto.CryptoError, KeyError) as exc:
        raise LicenceError(f"licence refused: {exc}") from exc

    if lic.site_id != site_id:
        raise LicenceError("licence refused: issued for a different site")
    if expected_fingerprint is not None and lic.release_fingerprint != expected_fingerprint:
        raise LicenceError("licence refused: names a different release than the one on disk")
    if last_seen_nonce is not None and lic.nonce == last_seen_nonce:
        raise LicenceError("licence refused: identical to the last one seen (possible replay)")

    context = f"{lic.site_id}|{lic.licence_id}|{lic.release_version}".encode("utf-8")
    try:
        key = crypto.unwrap(lic.wrapped_key, site_exchange_private, context=context)
    except crypto.CryptoError as exc:
        raise LicenceError(f"licence refused: could not unwrap the release key: {exc}") from exc
    return lic, key


def is_live(lic: Licence, *, now: float | None = None) -> bool:
    return (now if now is not None else time.time()) < lic.expires_at


def half_life_passed(lic: Licence, *, now: float | None = None) -> bool:
    now = now if now is not None else time.time()
    return now >= lic.issued_at + (lic.expires_at - lic.issued_at) / 2
