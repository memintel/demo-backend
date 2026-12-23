"""
fixtures.py — stand-ins for the open code the locked slice imports.

This repo is deliberately standalone: it never contains the real
client-edelweiss-backend code, so it has no real
`api.shared.schemas.ontology_schema`, `state_repo`, `relationship_repo` or
`core.config` to import. These four small stand-ins give the locked
modules just enough to load and run, matching the real shape exactly as
read from base_computer.py and compliance_health_computer.py (see
canvas-logic-poc's own tests/test_roundtrip.py, which this is copied from).

When this slice is ever wired into the real backend instead of this demo,
these stand-ins are simply not installed — the real modules already exist
there under these same names.
"""

from __future__ import annotations

import sys
import types


def install() -> None:
    if "api.shared.schemas.ontology_schema" in sys.modules:
        return  # already installed — safe to call more than once

    import pydantic

    def _ensure_namespace_ancestors(dotted_name: str) -> None:
        parts = dotted_name.split(".")
        for i in range(1, len(parts)):
            parent = ".".join(parts[:i])
            if parent not in sys.modules:
                mod = types.ModuleType(parent)
                mod.__path__ = []
                sys.modules[parent] = mod

    schema_mod = types.ModuleType("api.shared.schemas.ontology_schema")

    class OperationalStateCreate(pydantic.BaseModel):
        model_config = {"extra": "allow"}
        account_id: str
        state_type: str
        scope_type: str
        scope_entity_id: str | None = None
        scope_entity_name: str | None = None
        score: float
        score_grade: str
        trend: str
        trend_velocity: float
        components: dict
        contributing_entities: dict | None = None
        narrative: str | None = None
        period: str
        previous_state_id: str | None = None
        periods_in_current_trend: int
        computation_version: str

    class EntityRelationshipCreate(pydantic.BaseModel):
        model_config = {"extra": "allow"}

    schema_mod.OperationalStateCreate = OperationalStateCreate
    schema_mod.OperationalState = OperationalStateCreate
    schema_mod.EntityRelationshipCreate = EntityRelationshipCreate

    state_repo_mod = types.ModuleType("api.modules.catalog.repository.state_repo")

    class OperationalStateStore:
        def __init__(self, pool):
            self.pool = pool

        async def get_previous(self, **kwargs):
            return None

    state_repo_mod.OperationalStateStore = OperationalStateStore

    relationship_repo_mod = types.ModuleType("api.modules.catalog.repository.relationship_repo")

    class RelationshipStore:
        def __init__(self, pool):
            self.pool = pool

    relationship_repo_mod.RelationshipStore = RelationshipStore

    config_mod = types.ModuleType("core.config")
    config_mod.anthropic_api_key = "demo-not-a-real-key"

    class _Settings:
        llm_model_default = "demo-model"

    config_mod.settings = _Settings()

    for name in (
        "api.shared.schemas.ontology_schema",
        "api.modules.catalog.repository.state_repo",
        "api.modules.catalog.repository.relationship_repo",
        "core.config",
    ):
        _ensure_namespace_ancestors(name)

    sys.modules["api.shared.schemas.ontology_schema"] = schema_mod
    sys.modules["api.modules.catalog.repository.state_repo"] = state_repo_mod
    sys.modules["api.modules.catalog.repository.relationship_repo"] = relationship_repo_mod
    sys.modules["core.config"] = config_mod
