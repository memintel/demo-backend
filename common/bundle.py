"""
common/bundle.py — pack the locked modules into one file, and encrypt it.

What "compiled" means in this PoC: Python bytecode (`compile()` + `marshal`),
not Cython machine code. reports/A4-licence-poc.md and B1-external-facts.md
found that a compiled .so cannot be imported straight from memory the way
bytecode can (CPython's loader calls the OS's dlopen on a real file path).
Moving to Cython is a follow-on step that needs a Linux build environment
this plan's local test does not have — see 11-poc-plan.md step 1. Everything
else here (pack, encrypt, fingerprint, in-memory import) carries over
unchanged once that step is done; only how the bytecode gets into memory
would change.

Source text is never written to the output: `compile()` keeps only the
code object, not the text that produced it.
"""

from __future__ import annotations

import marshal
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path

from . import crypto
from .release import Manifest, resolve_sources

_ARCHIVE_ENTRY_SUFFIX = ".mcode"   # "marshalled code", not a real .pyc


@dataclass
class BuildResult:
    manifest: Manifest
    key: bytes            # the fresh AES-256 key this release was encrypted with
    encrypted: bytes       # what actually ships: nonce || ciphertext(zip-of-modules)


def _compile_one(name: str, path: Path) -> bytes:
    source = path.read_text(encoding="utf-8")
    code = compile(source, filename=f"<locked:{name}>", mode="exec")
    return marshal.dumps(code)


def pack(logic_root: Path) -> bytes:
    """One in-memory ZIP holding every locked module's bytecode, keyed by
    its dotted name. Never written to disk unencrypted."""
    buf = BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, path in resolve_sources(logic_root):
            zf.writestr(name + _ARCHIVE_ENTRY_SUFFIX, _compile_one(name, path))
    return buf.getvalue()


def build(logic_root: Path, version: str) -> BuildResult:
    """Compile → pack → encrypt → fingerprint. Does not touch any network
    or registry; registering the release and its key is a separate step
    (build/builder.py), so this function can be unit-tested on its own."""
    packed = pack(logic_root)
    key = crypto.new_key()
    # The version is bound in as AAD: a correctly-decrypting file for the
    # wrong version is still refused, not silently accepted.
    encrypted = crypto.encrypt(key, packed, aad=version.encode("utf-8"))
    fp = crypto.fingerprint(encrypted)
    manifest = Manifest(
        version=version,
        fingerprint=fp,
        module_count=packed.count(_ARCHIVE_ENTRY_SUFFIX.encode()),  # cheap sanity count
        created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )
    return BuildResult(manifest=manifest, key=key, encrypted=encrypted)


def open_release(encrypted: bytes, key: bytes, version: str) -> dict[str, bytes]:
    """The inverse of build(): decrypt, then read every module's bytecode
    back out of the zip. Returns {dotted_name: marshalled_code_bytes}.
    Raises crypto.CryptoError on any tamper, wrong key or wrong version."""
    packed = crypto.decrypt(key, encrypted, aad=version.encode("utf-8"))
    out: dict[str, bytes] = {}
    with zipfile.ZipFile(BytesIO(packed)) as zf:
        for entry in zf.namelist():
            if not entry.endswith(_ARCHIVE_ENTRY_SUFFIX):
                continue
            name = entry[: -len(_ARCHIVE_ENTRY_SUFFIX)]
            out[name] = zf.read(entry)
    return out


def code_object(marshalled: bytes):
    """The one place marshal.loads is called on the loading side. Kept as
    its own function so it is the obvious place to look if this project
    ever needs to say exactly where "bytecode becomes runnable" happens."""
    return marshal.loads(marshalled)
