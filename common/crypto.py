"""
common/crypto.py — the cryptographic primitives this PoC uses.

Four things, each with one job:
  1. seal/open one secret file with a passphrase-like value (AES-256-GCM).
  2. sign/verify a JSON payload (Ed25519) — used for licences.
  3. wrap/unwrap a short secret (the release key) to one recipient's public
     key, so only that recipient can open it (X25519 + HKDF + AES-256-GCM).
  4. a SHA-256 fingerprint, used to prove a file was not changed by one byte.

Nothing here is invented: AES-256-GCM, Ed25519, X25519 and HKDF-SHA256 are
all from the `cryptography` library, the same one already in canvas-backend's
own requirements. See reports/A4-licence-poc.md for why this shape was
chosen and what it does and does not protect.

This is a PoC. It proves the mechanism. It does not by itself stop someone
who controls the machine this runs on from reading the open secrets while
the program is running — see the README's "what this does not do" section.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
from dataclasses import dataclass
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.asymmetric import ed25519, x25519
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

KEY_BYTES = 32           # AES-256
NONCE_BYTES = 12         # 96-bit GCM nonce, the size the algorithm expects
SALT_BYTES = 16


class CryptoError(Exception):
    """Any failed decrypt, verify or unwrap. Deliberately one broad type:
    the caller should never branch on *why* a cryptographic check failed."""


# ── small helpers ──────────────────────────────────────────────────────────


def b64e(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def b64d(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"))


def canonical_json(payload: dict[str, Any]) -> bytes:
    """The exact bytes that get signed or verified. Sorted keys, no
    whitespace, so the same payload always produces the same bytes."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def fingerprint(data: bytes) -> str:
    """SHA-256 of a file's bytes, as hex. Changing one byte changes this
    completely — this is what a licence names, not a version number."""
    return hashlib.sha256(data).hexdigest()


# ── 1. Symmetric encrypt / decrypt (AES-256-GCM) ────────────────────────────


def new_key() -> bytes:
    return os.urandom(KEY_BYTES)


def encrypt(key: bytes, plaintext: bytes, *, aad: bytes = b"") -> bytes:
    """nonce || ciphertext-with-tag. `aad` is authenticated but not secret —
    use it to bind the ciphertext to context (e.g. the release version), so
    a correctly-decrypting file from the wrong context is still refused."""
    nonce = os.urandom(NONCE_BYTES)
    ct = AESGCM(key).encrypt(nonce, plaintext, aad)
    return nonce + ct


def decrypt(key: bytes, blob: bytes, *, aad: bytes = b"") -> bytes:
    if len(blob) <= NONCE_BYTES:
        raise CryptoError("ciphertext too short")
    nonce, ct = blob[:NONCE_BYTES], blob[NONCE_BYTES:]
    try:
        return AESGCM(key).decrypt(nonce, ct, aad)
    except Exception as exc:  # the library raises InvalidTag; narrow it on purpose
        raise CryptoError("decrypt refused: wrong key, wrong context, or the data was changed") from exc


# ── 2. Signing (Ed25519) ────────────────────────────────────────────────────


def new_signing_key() -> ed25519.Ed25519PrivateKey:
    return ed25519.Ed25519PrivateKey.generate()


def signing_public_b64(key: ed25519.Ed25519PrivateKey) -> str:
    from cryptography.hazmat.primitives import serialization

    raw = key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw
    )
    return b64e(raw)


def load_public_key(b64: str) -> ed25519.Ed25519PublicKey:
    return ed25519.Ed25519PublicKey.from_public_bytes(b64d(b64))


def sign(key: ed25519.Ed25519PrivateKey, payload: dict[str, Any]) -> dict[str, Any]:
    """Returns {"payload": payload, "sig": base64}. The payload travels in
    the clear (it is not secret) — only its origin and integrity are proved."""
    sig = key.sign(canonical_json(payload))
    return {"payload": payload, "sig": b64e(sig)}


def verify(public_key: ed25519.Ed25519PublicKey, envelope: dict[str, Any]) -> dict[str, Any]:
    try:
        payload, sig = envelope["payload"], b64d(envelope["sig"])
    except (KeyError, TypeError) as exc:
        raise CryptoError("not a signed envelope") from exc
    try:
        public_key.verify(sig, canonical_json(payload))
    except InvalidSignature as exc:
        raise CryptoError("signature refused: forged, edited, or signed by another key") from exc
    return payload


# ── 3. Wrapping a secret to one recipient (X25519 + HKDF + AES-256-GCM) ────


@dataclass
class Wrapped:
    ephemeral_public_b64: str
    nonce_and_ciphertext_b64: str

    def to_dict(self) -> dict[str, str]:
        return {"ephemeral_public": self.ephemeral_public_b64, "box": self.nonce_and_ciphertext_b64}

    @staticmethod
    def from_dict(d: dict[str, str]) -> "Wrapped":
        return Wrapped(d["ephemeral_public"], d["box"])


def new_exchange_key() -> x25519.X25519PrivateKey:
    return x25519.X25519PrivateKey.generate()


def exchange_public_b64(key: x25519.X25519PrivateKey) -> str:
    from cryptography.hazmat.primitives import serialization

    raw = key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw
    )
    return b64e(raw)


def _derive(shared_secret: bytes, context: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=KEY_BYTES, salt=None, info=context).derive(shared_secret)


def wrap(secret: bytes, recipient_public_b64: str, *, context: bytes) -> Wrapped:
    """Only the holder of the recipient's private key can recover `secret`.
    A fresh ephemeral key pair is used every time, so wrapping the same
    secret twice produces different bytes."""
    recipient_pub = x25519.X25519PublicKey.from_public_bytes(b64d(recipient_public_b64))
    ephemeral = new_exchange_key()
    shared = ephemeral.exchange(recipient_pub)
    key = _derive(shared, context)
    box = encrypt(key, secret, aad=context)
    return Wrapped(exchange_public_b64(ephemeral), b64e(box))


def unwrap(wrapped: Wrapped, recipient_private: x25519.X25519PrivateKey, *, context: bytes) -> bytes:
    ephemeral_pub = x25519.X25519PublicKey.from_public_bytes(b64d(wrapped.ephemeral_public_b64))
    shared = recipient_private.exchange(ephemeral_pub)
    key = _derive(shared, context)
    return decrypt(key, b64d(wrapped.nonce_and_ciphertext_b64), aad=context)


# ── 4. Sealing a file to this machine (weak — see the README) ──────────────


def _seal_key(secret_value: str, salt: bytes) -> bytes:
    return HKDF(
        algorithm=hashes.SHA256(), length=KEY_BYTES, salt=salt, info=b"memintel-poc/seal/v1"
    ).derive(secret_value.encode("utf-8"))


def seal(data: bytes, secret_value: str) -> bytes:
    """salt || AES-GCM(data). `secret_value` is whatever this machine can
    prove about itself today — see common/fingerprint.py. This is a
    deterrent, not a defence against the machine's own administrator:
    reports/A4-licence-poc.md explains exactly why, and what a real fix
    (an enclave or hardware key) would need instead."""
    salt = os.urandom(SALT_BYTES)
    return salt + encrypt(_seal_key(secret_value, salt), data)


def unseal(blob: bytes, secret_value: str) -> bytes:
    if len(blob) <= SALT_BYTES:
        raise CryptoError("sealed blob too short")
    salt = blob[:SALT_BYTES]
    return decrypt(_seal_key(secret_value, salt), blob[SALT_BYTES:])
