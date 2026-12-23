"""
common/release.py — what goes into one locked release, and in what order.

This is the one file that names which real files are locked. Everything
else in this repo is generic machinery; this file is specific to the
"Intelligence" slice chosen in reports/A2b-edelweiss-first-slice.md.

MODULE_SOURCES gives, for every file, the exact dotted name it must load
as. That dotted name is deliberately identical to the path the open code
already imports — api.modules.catalog.functions.ontology.state_engine, and
so on — so that nothing in the Edelweiss backend's own code has to change
its import statements (option (a) in that report, over option (b)).

MODULE_SOURCES is also the load order: a module may only name an earlier
module in this list, never a later one. This was read directly out of the
real files' own imports (see reports/A2b-edelweiss-first-slice.md §1.2-1.3
and the grep in this session's own work) — it is not guessed.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

_PREFIX = "api.modules.catalog.functions.ontology"

# (dotted module name, path under logic/, loaded in this order)
MODULE_SOURCES: list[tuple[str, str]] = [
    (f"{_PREFIX}.computers.base_computer", "catalog/functions/ontology/computers/base_computer.py"),
    (f"{_PREFIX}.computers.ap_payables_health_computer", "catalog/functions/ontology/computers/ap_payables_health_computer.py"),
    (f"{_PREFIX}.computers.cash_flow_stress_computer", "catalog/functions/ontology/computers/cash_flow_stress_computer.py"),
    (f"{_PREFIX}.computers.channel_health_computer", "catalog/functions/ontology/computers/channel_health_computer.py"),
    (f"{_PREFIX}.computers.compliance_health_computer", "catalog/functions/ontology/computers/compliance_health_computer.py"),
    (f"{_PREFIX}.computers.customer_quality_computer", "catalog/functions/ontology/computers/customer_quality_computer.py"),
    (f"{_PREFIX}.computers.inventory_health_computer", "catalog/functions/ontology/computers/inventory_health_computer.py"),
    # margin_health imports _period_prev from cash_flow_stress, so it must come after it.
    (f"{_PREFIX}.computers.margin_health_computer", "catalog/functions/ontology/computers/margin_health_computer.py"),
    (f"{_PREFIX}.computers.reconciliation_integrity_computer", "catalog/functions/ontology/computers/reconciliation_integrity_computer.py"),
    (f"{_PREFIX}.computers.revenue_realization_computer", "catalog/functions/ontology/computers/revenue_realization_computer.py"),
    (f"{_PREFIX}.computers.vendor_leakage_risk_computer", "catalog/functions/ontology/computers/vendor_leakage_risk_computer.py"),
    # computer_registry imports every computer above.
    (f"{_PREFIX}.computers.computer_registry", "catalog/functions/ontology/computers/computer_registry.py"),
    # state_engine imports computer_registry.
    (f"{_PREFIX}.state_engine", "catalog/functions/ontology/state_engine.py"),
    # these three depend only on open code (state_repo / relationship_repo / core.config),
    # not on anything else in this list, so their position among themselves does not matter.
    (f"{_PREFIX}.narrative_generator", "catalog/functions/ontology/narrative_generator.py"),
    (f"{_PREFIX}.relationship_populator", "catalog/functions/ontology/relationship_populator.py"),
    (f"{_PREFIX}.cfo_report_service", "catalog/functions/ontology/cfo_report_service.py"),
]

MODULE_NAMES = [name for name, _ in MODULE_SOURCES]

# What this slice needs from OPEN code — must already be importable wherever
# this release is loaded (inside the real backend: it already is; in this
# repo's own tests: test fixtures stand in for it). Listed here so a CI
# guard can check the 16 files import nothing outside this set plus the
# standard library and the third-party packages named in requirements.txt.
OPEN_DEPENDENCIES = [
    "api.shared.schemas.ontology_schema",
    "api.modules.catalog.repository.state_repo",
    "api.modules.catalog.repository.relationship_repo",
    "core.config",
]


@dataclass(frozen=True)
class Manifest:
    version: str
    fingerprint: str
    module_count: int
    created_at: str

    def to_dict(self) -> dict:
        return {
            "version": self.version,
            "fingerprint": self.fingerprint,
            "module_count": self.module_count,
            "created_at": self.created_at,
        }

    @staticmethod
    def from_dict(d: dict) -> "Manifest":
        return Manifest(d["version"], d["fingerprint"], d["module_count"], d["created_at"])


def resolve_sources(logic_root: Path) -> list[tuple[str, Path]]:
    """MODULE_SOURCES with real, checked paths. Raises if a file is missing —
    better to fail the build than to silently ship a smaller release."""
    out = []
    for name, rel in MODULE_SOURCES:
        path = logic_root / rel
        if not path.is_file():
            raise FileNotFoundError(f"expected locked source file is missing: {path}")
        out.append((name, path))
    return out
