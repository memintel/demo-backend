"""
common/multiloader.py — load a set of locked modules into memory, under
their real dotted names, with no file written to disk.

Why not reuse file_encryption_POC/licence_poc's loader: reports/C1-review.md
and C1b-second-pass.md found it claims one whole root package and refuses
anything missing from it. This slice locks 16 files that live *inside* an
existing open package (`api.modules.catalog.functions.ontology`), beside
open files that must stay open (see reports/A2b-edelweiss-first-slice.md
§1.1) — so a loader that owns one whole package will not do. This loader
instead registers each module individually, in a fixed order, and leaves
every other name on sys.path untouched.

How it behaves when nothing is loaded (locked): a name in MODULE_NAMES
simply does not exist in sys.modules, so `import` of it raises the normal
ModuleNotFoundError. Callers should catch that via LogicLocked (see
logic_gate.py in the Edelweiss patch), not expect a special exception type
from this file.
"""

from __future__ import annotations

import sys
import types
from typing import Iterable

from . import bundle
from .release import MODULE_NAMES


class LoadError(Exception):
    pass


def _ensure_namespace_ancestors(dotted_name: str) -> None:
    """Make sure every parent package name exists in sys.modules before a
    module under it is exec'd. In the real backend these parents are real,
    already-open packages — this only does anything on a machine (such as
    this repo's own tests) where they do not exist yet."""
    parts = dotted_name.split(".")
    for i in range(1, len(parts)):
        parent = ".".join(parts[:i])
        if parent in sys.modules:
            continue
        mod = types.ModuleType(parent)
        mod.__path__ = []  # marks it as a package, PEP 420 namespace style
        sys.modules[parent] = mod


def load(code_by_name: dict[str, bytes], *, only: Iterable[str] | None = None) -> list[str]:
    """Executes each module in MODULE_NAMES order (the dependency order is
    encoded there, not re-derived here) and installs it into sys.modules.
    Returns the list of names actually loaded. Raises LoadError, leaving
    sys.modules exactly as it was before the call, if anything is missing
    or fails to execute — a half-loaded slice is worse than none."""
    wanted = list(only) if only is not None else list(MODULE_NAMES)
    missing = [n for n in wanted if n not in code_by_name]
    if missing:
        raise LoadError(f"release is missing modules this build expects: {missing}")

    loaded: list[str] = []
    try:
        for name in MODULE_NAMES:
            if name not in wanted:
                continue
            _ensure_namespace_ancestors(name)
            module = types.ModuleType(name)
            module.__dict__["__name__"] = name
            module.__dict__["__package__"] = name.rsplit(".", 1)[0]
            module.__dict__["__loader__"] = "memintel-poc-multiloader"
            sys.modules[name] = module
            code = bundle.code_object(code_by_name[name])
            exec(code, module.__dict__)
            loaded.append(name)
    except Exception as exc:
        unload(loaded)
        raise LoadError(f"failed loading {name!r}: {exc}") from exc
    return loaded


def unload(names: Iterable[str]) -> None:
    """Removes the given names from sys.modules. Honest limit, stated
    plainly rather than implied away: this makes the *name* stop resolving
    for any *new* import. It does not reclaim the memory of function and
    class objects another part of the process already holds a reference
    to. A real "wipe on revoke" needs the worker process to restart — see
    reports/A4-licence-poc.md F7 and reports/C1-review.md finding 4."""
    for name in names:
        sys.modules.pop(name, None)


def get(name: str) -> types.ModuleType:
    try:
        return sys.modules[name]
    except KeyError as exc:
        raise LoadError(f"{name!r} is not loaded") from exc
