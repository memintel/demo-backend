"""
common/site_identity.py — the one X25519 key pair a site uses to receive
its wrapped release key, and the weak "fingerprint" it is sealed with.

Honest limit, stated once here rather than implied away everywhere else:
`machine_fingerprint()` is a value this PoC's own environment variable
asserts about itself. reports/A4-licence-poc.md (finding F2) found the
equivalent value in the earlier POC is not a secret — it sits on the same
disk as the thing it is meant to protect, so an administrator of this
machine can open the sealed key without ever touching the licence service.

What a real fix needs, not built here: a value the machine cannot simply
assert about itself — a TPM-sealed key, or an AWS Nitro Enclave attestation
checked by a KMS key policy (see reports/A5-privacy-and-threats.md §3 and
reports/B1-external-facts.md §3). Until then, treat this as a deterrent:
it stops casual copying of a data directory between machines (a different
MEMINTEL_SITE_FINGERPRINT value will not unseal it), not a determined
administrator of the one machine it runs on.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from . import crypto


class SiteIdentityError(Exception):
    pass


def machine_fingerprint() -> str:
    value = os.environ.get("MEMINTEL_SITE_FINGERPRINT", "").strip()
    if not value:
        raise SiteIdentityError("MEMINTEL_SITE_FINGERPRINT is not set")
    return value


@dataclass
class SiteIdentity:
    site_id: str
    exchange_private: object           # x25519.X25519PrivateKey
    exchange_public_b64: str
    last_seen_nonce: str | None = None
    site_secret: str | None = None     # the bearer token /v1/activate returns, needed for every /renew call


def _state_file(state_dir: Path) -> Path:
    return state_dir / "site_identity.sealed"


def _save(state_dir: Path, identity: SiteIdentity) -> None:
    from cryptography.hazmat.primitives import serialization

    raw_private = identity.exchange_private.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    record = {
        "site_id": identity.site_id,
        "private": crypto.b64e(raw_private),
        "last_seen_nonce": identity.last_seen_nonce,
        "site_secret": identity.site_secret,
    }
    sealed = crypto.seal(json.dumps(record).encode("utf-8"), machine_fingerprint())
    _state_file(state_dir).write_bytes(sealed)


def create(
    state_dir: Path, site_id: str, *, site_secret: str | None = None, private: object | None = None
) -> SiteIdentity:
    """First run at this site: seals a key pair to disk together with the
    site_secret /v1/activate returned (so every later /renew call has it).
    Pass `private` when the caller already generated the pair and
    activated with it — the activation token is single-use, so the pair
    used to activate and the pair sealed here must be the same one, not a
    second, freshly generated pair. Called once, during activation — see
    logic_loader.py."""
    state_dir.mkdir(parents=True, exist_ok=True)
    private = private or crypto.new_exchange_key()
    identity = SiteIdentity(site_id, private, crypto.exchange_public_b64(private), site_secret=site_secret)
    _save(state_dir, identity)
    return identity


def load(state_dir: Path) -> SiteIdentity | None:
    path = _state_file(state_dir)
    if not path.is_file():
        return None
    try:
        raw = crypto.unseal(path.read_bytes(), machine_fingerprint())
    except crypto.CryptoError as exc:
        raise SiteIdentityError(
            "this machine's identity does not unseal here — it was copied from "
            "another machine, or MEMINTEL_SITE_FINGERPRINT changed"
        ) from exc
    record = json.loads(raw.decode("utf-8"))
    from cryptography.hazmat.primitives.asymmetric import x25519

    private = x25519.X25519PrivateKey.from_private_bytes(crypto.b64d(record["private"]))
    return SiteIdentity(
        record["site_id"],
        private,
        crypto.exchange_public_b64(private),
        record.get("last_seen_nonce"),
        record.get("site_secret"),
    )


def remember_nonce(state_dir: Path, identity: SiteIdentity, nonce: str) -> None:
    """Persists the last licence nonce seen, so a restart cannot be used to
    replay an older, already-superseded licence (reports/A4-licence-poc.md
    F6). Called after every successful renewal."""
    identity.last_seen_nonce = nonce
    _save(state_dir, identity)
