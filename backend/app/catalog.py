"""Loads the declarative configuration: canonical schema, sources and business rules."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

from app.config import get_settings

FieldType = Literal["string", "email", "phone", "country", "currency", "datetime", "integer", "decimal", "enum", "customer_ref", "boolean"]


class FieldDef(BaseModel):
    name: str
    type: FieldType
    required: bool = False
    description: str = ""
    synonyms: list[str] = Field(default_factory=list)
    values: list[str] | None = None
    value_synonyms: dict[str, list[str]] = Field(default_factory=dict)
    min: float | None = None
    max: float | None = None


class EntityDef(BaseModel):
    name: str
    description: str = ""
    natural_key: list[str]
    fields: dict[str, FieldDef]

    @property
    def required_fields(self) -> list[str]:
        return [f.name for f in self.fields.values() if f.required]

    @property
    def references_customer(self) -> bool:
        return any(f.type == "customer_ref" for f in self.fields.values())


class CanonicalSchema(BaseModel):
    version: int
    entities: dict[str, EntityDef]

    def entity(self, name: str) -> EntityDef:
        if name not in self.entities:
            raise KeyError(f"Unknown canonical entity '{name}'")
        return self.entities[name]


class ConnectorDef(BaseModel):
    type: str
    options: dict[str, Any] = Field(default_factory=dict)


class SourceDef(BaseModel):
    name: str
    display_name: str
    entity: str
    connector: ConnectorDef
    load_order: int = 100


class FixDef(BaseModel):
    swap: list[str] | None = None
    set: dict[str, Any] | None = None
    note: str | None = None


class BusinessRuleDef(BaseModel):
    id: str
    entity: str
    description: str
    when: str | None = None
    check: str
    severity: Literal["error", "warn"] = "error"
    fix: FixDef | None = None


def _config_dir() -> Path:
    return Path(get_settings().config_dir)


def _read_yaml(path: Path) -> Any:
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


@lru_cache
def load_canonical_schema() -> CanonicalSchema:
    raw = _read_yaml(_config_dir() / "canonical_schema.yaml")
    entities: dict[str, EntityDef] = {}
    for ename, edef in raw["entities"].items():
        fields = {fname: FieldDef(name=fname, **fdef) for fname, fdef in edef["fields"].items()}
        entities[ename] = EntityDef(
            name=ename, description=edef.get("description", ""), natural_key=edef["natural_key"], fields=fields
        )
    return CanonicalSchema(version=raw.get("version", 1), entities=entities)


@lru_cache
def load_sources() -> dict[str, SourceDef]:
    sources: dict[str, SourceDef] = {}
    for path in sorted((_config_dir() / "sources").glob("*.yaml")):
        sdef = SourceDef(**_read_yaml(path))
        sources[sdef.name] = sdef
    return dict(sorted(sources.items(), key=lambda kv: kv[1].load_order))


def get_source(name: str) -> SourceDef:
    sources = load_sources()
    if name not in sources:
        raise KeyError(f"Unknown source '{name}'. Known: {', '.join(sources)}")
    return sources[name]


@lru_cache
def load_business_rules() -> list[BusinessRuleDef]:
    path = _config_dir() / "rules" / "business_rules.yaml"
    raw = _read_yaml(path) or {}
    return [BusinessRuleDef(**r) for r in raw.get("rules", [])]


def reload_catalog() -> None:
    """Clear caches (used by tests and after config changes)."""
    load_canonical_schema.cache_clear()
    load_sources.cache_clear()
    load_business_rules.cache_clear()
