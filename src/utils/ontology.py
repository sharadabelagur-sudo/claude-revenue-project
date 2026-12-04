"""Read-only view of the Revenue Intelligence ontology for the KG pipeline (spec 09 FR-3).

The structured schema comes from ``ontology/seed/ontology_seed.py`` (the source of truth); the prose LLM
context comes from ``ontology/ontology_context.md``. Both are loaded once and cached.
"""

import re
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ONTOLOGY_CONTEXT_PATH = PROJECT_ROOT / "ontology" / "ontology_context.md"

# Schema-description labels of the meta-graph: never data (ontology_context.md "Conventions").
META_LABELS = frozenset({"NodeClass", "PropertyDef", "RelationshipType"})
# Added by the pipeline, never by the LLM (FR-7.5).
SYSTEM_PROPERTIES = frozenset({"source_document_ids", "source_user_ids", "kg_created_at", "kg_updated_at"})
IDENTIFIER = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")


class OntologyError(RuntimeError):
    """The ontology files could not be loaded."""


@dataclass(frozen=True)
class PropertySpec:
    name: str
    data_type: str          # STRING | INTEGER | FLOAT | BOOLEAN | LIST
    required: bool
    enum_values: tuple[str, ...] | None = None


@dataclass(frozen=True)
class NodeSpec:
    label: str
    key: str
    properties: dict[str, PropertySpec] = field(default_factory=dict)


@dataclass(frozen=True)
class RelSpec:
    from_label: str
    type: str
    to_label: str
    properties: dict[str, PropertySpec] = field(default_factory=dict)


def _props(raw: list[dict]) -> dict[str, PropertySpec]:
    return {
        p["name"]: PropertySpec(p["name"], p["data_type"], bool(p["required"]),
                                tuple(p["enum_values"]) if p.get("enum_values") else None)
        for p in raw
    }


@dataclass(frozen=True)
class OntologySchema:
    labels: dict[str, NodeSpec]
    relationships: dict[tuple[str, str, str], RelSpec]

    def relationship(self, from_label: str, rel_type: str, to_label: str) -> RelSpec | None:
        return self.relationships.get((from_label, rel_type, to_label))

    def prompt_appendix(self) -> str:
        """FR-3.4: deterministic compact schema listing for the system prompt."""
        lines = ["Node labels (key, required, optional, enums):"]
        for spec in self.labels.values():
            required = [p.name for p in spec.properties.values() if p.required]
            optional = [p.name for p in spec.properties.values() if not p.required]
            line = f"- {spec.label} key={spec.key} required=[{','.join(required)}] optional=[{','.join(optional)}]"
            enums = _enum_text(spec.properties)
            lines.append(line + (f" enums={{{enums}}}" if enums else ""))
        lines.append("Relationship types (from -TYPE-> to, properties):")
        for rel in self.relationships.values():
            props = [f"{p.name}{'*' if p.required else ''}" for p in rel.properties.values()]
            line = f"- ({rel.from_label})-[:{rel.type}]->({rel.to_label})"
            if props:
                line += f" props=[{','.join(props)}]"
            enums = _enum_text(rel.properties)
            lines.append(line + (f" enums={{{enums}}}" if enums else ""))
        lines.append("Properties marked * are required. Use only these labels, types and property names.")
        return "\n".join(lines)


def _enum_text(properties: dict[str, PropertySpec]) -> str:
    return ";".join(f"{p.name}:[{','.join(p.enum_values)}]" for p in properties.values() if p.enum_values)


@cache
def load_ontology_schema() -> OntologySchema:
    try:
        from ontology.seed.ontology_seed import NODE_CLASSES, RELATIONSHIP_TYPES
    except Exception as e:  # noqa: BLE001 - import errors of any kind make the KG unavailable
        raise OntologyError(f"ontology seed could not be imported: {type(e).__name__}") from None
    labels = {
        nc["name"]: NodeSpec(nc["name"], nc["identifier"], _props(nc["properties"]))
        for nc in NODE_CLASSES if nc["name"] not in META_LABELS
    }
    relationships = {
        (rt["from_class"], rt["name"], rt["to_class"]): RelSpec(rt["from_class"], rt["name"], rt["to_class"],
                                                                _props(rt["properties"]))
        for rt in RELATIONSHIP_TYPES
    }
    names = list(labels) + [rel.type for rel in relationships.values()]
    names += [p for spec in labels.values() for p in spec.properties]
    names += [p for rel in relationships.values() for p in rel.properties]
    if not all(IDENTIFIER.match(name) for name in names):
        raise OntologyError("ontology contains a name that is not a safe identifier")
    return OntologySchema(labels, relationships)


@cache
def load_ontology_context() -> str:
    try:
        return ONTOLOGY_CONTEXT_PATH.read_text(encoding="utf-8")
    except OSError as e:
        raise OntologyError(f"ontology context could not be read: {type(e).__name__}") from None
