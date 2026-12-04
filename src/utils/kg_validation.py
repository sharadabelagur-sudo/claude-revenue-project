"""Layers 3-4 of the KG pipeline: parse, normalise, derive keys, validate, merge windows (spec 09 FR-5).

Pure functions: no I/O, no logging and nothing raised except :class:`ExtractionParseError` for output that
is not a JSON object at all. Every rejected item is counted under a fixed reason code so callers can log
counts without logging values.
"""

import json
import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from pydantic import ValidationError

from src.schemas.knowledge_graph import ExtractedNode, ExtractedRelationship
from src.utils.ontology import SYSTEM_PROPERTIES, NodeSpec, OntologySchema, PropertySpec

NULL_STRINGS = frozenset({"", "null", "n/a", "-"})
PROBABILITY_PROPERTIES = frozenset({"win_probability", "default_probability", "confidence_level"})
MAX_KEY_LENGTH = 200
MAX_SLUG_LENGTH = 120

_WHITESPACE = re.compile(r"\s+")
_INTEGER = re.compile(r"^[+-]?\d+(?:\.0+)?$")
_NUMBER = re.compile(r"^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$")
_DATE = re.compile(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?:[T ].*)?$")
_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_TRUE = frozenset({"true", "yes", "y", "1"})
_FALSE = frozenset({"false", "no", "n", "0"})


class ExtractionParseError(ValueError):
    """The LLM output is not a JSON object with ``nodes`` / ``relationships`` lists."""


class _Invalid:
    """Normalisation failed; ``reason`` is ``invalid_enum`` or ``invalid_value``."""

    __slots__ = ("reason",)

    def __init__(self, reason: str) -> None:
        self.reason = reason


# --------------------------------------------------------------------------- results


@dataclass(frozen=True)
class ValidNode:
    label: str
    key: str
    properties: dict[str, Any]   # includes the key property; never contains None
    key_derived: bool = False


@dataclass(frozen=True)
class ValidRelationship:
    from_label: str
    from_key: str
    type: str
    to_label: str
    to_key: str
    properties: dict[str, Any]

    @property
    def identity(self) -> tuple[str, str, str, str, str]:
        return (self.from_label, self.from_key, self.type, self.to_label, self.to_key)


@dataclass
class ParsedWindow:
    nodes: list[ExtractedNode] = field(default_factory=list)
    relationships: list[ExtractedRelationship] = field(default_factory=list)
    node_drops: Counter = field(default_factory=Counter)
    relationship_drops: Counter = field(default_factory=Counter)


@dataclass
class WindowResult:
    nodes: list[ValidNode] = field(default_factory=list)
    relationships: list[ValidRelationship] = field(default_factory=list)
    node_drops: Counter = field(default_factory=Counter)
    relationship_drops: Counter = field(default_factory=Counter)
    property_drops: Counter = field(default_factory=Counter)


@dataclass
class FileGraph:
    nodes: list[ValidNode] = field(default_factory=list)
    relationships: list[ValidRelationship] = field(default_factory=list)
    node_drops: Counter = field(default_factory=Counter)
    relationship_drops: Counter = field(default_factory=Counter)
    property_drops: Counter = field(default_factory=Counter)
    conflicts: int = 0

    @property
    def nodes_dropped(self) -> int:
        return sum(self.node_drops.values())

    @property
    def relationships_dropped(self) -> int:
        return sum(self.relationship_drops.values())


# --------------------------------------------------------------------------- layer 3: parse


def _node_item(item: Any) -> Any:
    if isinstance(item, dict):
        item = dict(item)
        if isinstance(item.get("ref"), int) and not isinstance(item.get("ref"), bool):
            item["ref"] = str(item["ref"])
        if item.get("properties") is None:
            item["properties"] = {}
    return item


def _endpoint(value: Any) -> Any:
    if isinstance(value, bool):
        return value
    if isinstance(value, (str, int)):
        return {"ref": str(value)}
    if isinstance(value, dict) and isinstance(value.get("ref"), int) and not isinstance(value.get("ref"), bool):
        return {**value, "ref": str(value["ref"])}
    return value


def _relationship_item(item: Any) -> Any:
    if isinstance(item, dict):
        item = dict(item)
        for end in ("from", "to"):
            if end in item:
                item[end] = _endpoint(item[end])
        if item.get("properties") is None:
            item["properties"] = {}
    return item


def parse_window(content: str, *, max_nodes: int, max_relationships: int) -> ParsedWindow:
    """Layer 3 (FR-5.1): decode the JSON, then validate each item on its own."""
    try:
        data = json.loads(content)
    except (TypeError, ValueError):
        raise ExtractionParseError("output is not JSON") from None
    if not isinstance(data, dict):
        raise ExtractionParseError("output is not a JSON object")
    raw_nodes = data.get("nodes")
    raw_relationships = data.get("relationships")
    raw_nodes = [] if raw_nodes is None else raw_nodes
    raw_relationships = [] if raw_relationships is None else raw_relationships
    if not isinstance(raw_nodes, list) or not isinstance(raw_relationships, list):
        raise ExtractionParseError("nodes and relationships must be lists")

    parsed = ParsedWindow()
    for index, item in enumerate(raw_nodes):
        if index >= max_nodes:
            parsed.node_drops["over_limit"] += 1
            continue
        try:
            parsed.nodes.append(ExtractedNode.model_validate(_node_item(item)))
        except ValidationError:
            parsed.node_drops["malformed"] += 1
    for index, item in enumerate(raw_relationships):
        if index >= max_relationships:
            parsed.relationship_drops["over_limit"] += 1
            continue
        try:
            parsed.relationships.append(ExtractedRelationship.model_validate(_relationship_item(item)))
        except ValidationError:
            parsed.relationship_drops["malformed"] += 1
    return parsed


# --------------------------------------------------------------------------- normalise (FR-5.2)


def _collapse(text: str) -> str:
    return _WHITESPACE.sub(" ", text).strip()


def _is_null(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str) and _collapse(value).lower() in NULL_STRINGS:
        return True
    if isinstance(value, (list, dict)) and not value:
        return True
    return False


def _to_date(value: Any) -> str | _Invalid:
    if not isinstance(value, str):
        return _Invalid("invalid_value")
    match = _DATE.match(value.strip())
    if not match:
        return _Invalid("invalid_value")
    try:
        return date(int(match[1]), int(match[2]), int(match[3])).isoformat()
    except ValueError:
        return _Invalid("invalid_value")


def _to_number(value: Any, name: str) -> float | _Invalid:
    if isinstance(value, bool):
        return _Invalid("invalid_value")
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        text = value.strip().replace(",", "").lstrip("$€£").strip()
        if name.endswith("_pct") and text.endswith("%"):
            text = text[:-1].strip()
        if not _NUMBER.match(text):
            return _Invalid("invalid_value")
        number = float(text)
    else:
        return _Invalid("invalid_value")
    return number if math.isfinite(number) else _Invalid("invalid_value")


def _in_range(name: str, number: float) -> bool:
    if name.endswith("_pct"):
        return 0 <= number <= 100
    if name in PROBABILITY_PROPERTIES:
        return 0 <= number <= 1
    if name == "quarter_number":
        return 1 <= number <= 4
    return True


def normalise_value(spec: PropertySpec, value: Any) -> Any:
    """One property value in its ontology type. Returns ``None`` for empty, ``_Invalid`` on failure."""
    if _is_null(value):
        return None
    kind = spec.data_type
    if kind == "STRING":
        if isinstance(value, bool) or not isinstance(value, (str, int, float)):
            return _Invalid("invalid_value")
        text = _collapse(str(value))
        if spec.name.endswith("_date"):
            return _to_date(text)
        if spec.enum_values:
            canonical = {v.lower(): v for v in spec.enum_values}.get(text.lower())
            return canonical if canonical is not None else _Invalid("invalid_enum")
        return text
    if kind == "INTEGER":
        if isinstance(value, bool):
            return _Invalid("invalid_value")
        if isinstance(value, float):
            if not value.is_integer():
                return _Invalid("invalid_value")
            value = int(value)
        elif isinstance(value, str):
            text = value.strip().replace(",", "")
            if not _INTEGER.match(text):
                return _Invalid("invalid_value")
            value = int(float(text))
        elif not isinstance(value, int):
            return _Invalid("invalid_value")
        return value if _in_range(spec.name, value) else _Invalid("invalid_value")
    if kind == "FLOAT":
        number = _to_number(value, spec.name)
        if isinstance(number, _Invalid):
            return number
        return number if _in_range(spec.name, number) else _Invalid("invalid_value")
    if kind == "BOOLEAN":
        if isinstance(value, bool):
            return value
        if isinstance(value, int) and value in (0, 1):
            return bool(value)
        if isinstance(value, str):
            text = value.strip().lower()
            if text in _TRUE:
                return True
            if text in _FALSE:
                return False
        return _Invalid("invalid_value")
    if kind == "LIST":
        items = value if isinstance(value, list) else [value]
        cleaned = []
        for item in items:
            if _is_null(item):
                continue
            if not isinstance(item, (str, int, float, bool)):
                return _Invalid("invalid_value")
            cleaned.append(_collapse(item) if isinstance(item, str) else item)
        return cleaned or None
    return _Invalid("invalid_value")


def _normalise_properties(raw: dict[str, Any], specs: dict[str, PropertySpec],
                          property_drops: Counter) -> tuple[dict[str, Any], str | None]:
    """Clean properties. Returns ``(properties, reason)``; ``reason`` is set when a *required* one fails."""
    cleaned: dict[str, Any] = {}
    reason = None
    for name, value in raw.items():
        spec = specs.get(name) if isinstance(name, str) and name not in SYSTEM_PROPERTIES else None
        if spec is None:
            property_drops["unknown_property"] += 1
            continue
        result = normalise_value(spec, value)
        if isinstance(result, _Invalid):
            if spec.required:
                reason = reason or result.reason
            else:
                property_drops["invalid_property"] += 1
            continue
        if result is not None:
            cleaned[name] = result
    return cleaned, reason


# --------------------------------------------------------------------------- keys (FR-5.3)


def slug(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    return _NON_ALNUM.sub("-", folded).strip("-")[:MAX_SLUG_LENGTH].strip("-")


def derive_key(spec: NodeSpec, properties: dict[str, Any]) -> str | None:
    """A deterministic key when the document did not state one."""
    if spec.label == "Quarter":
        year, number = properties.get("fiscal_year"), properties.get("quarter_number")
        if isinstance(year, int) and isinstance(number, int):
            return f"FY{year}-Q{number}"
        return None
    name = properties.get("name")
    if "name" in spec.properties and isinstance(name, str):
        value = slug(name)
        if value:
            return f"{spec.label.lower()}:{value}"
    return None


# --------------------------------------------------------------------------- layer 4: validate (FR-5.4)


def _validate_node(node: ExtractedNode, schema: OntologySchema, drops: Counter,
                   property_drops: Counter) -> ValidNode | None:
    spec = schema.labels.get(node.label)
    if spec is None:
        drops["unknown_label"] += 1
        return None
    properties, reason = _normalise_properties(node.properties, spec.properties, property_drops)
    if reason is not None:  # V4/V5: a required property (the key included) is present but invalid
        drops[reason] += 1
        return None
    key = properties.get(spec.key)
    derived = False
    if key is None:
        key = derive_key(spec, properties)
        derived = key is not None
    if not isinstance(key, str) or not key or len(key) > MAX_KEY_LENGTH:  # V2
        drops["missing_key"] += 1
        return None
    properties[spec.key] = key
    missing = [p.name for p in spec.properties.values() if p.required and p.name not in properties]
    if missing:
        drops["missing_required"] += 1
        return None
    return ValidNode(spec.label, key, properties, derived)


def validate_window(parsed: ParsedWindow, schema: OntologySchema) -> WindowResult:
    """Apply V1-V13 to one window's parsed output; nothing raises."""
    result = WindowResult(node_drops=Counter(parsed.node_drops),
                          relationship_drops=Counter(parsed.relationship_drops))
    by_ref: dict[str, ValidNode] = {}
    seen_refs: set[str] = set()
    for node in parsed.nodes:
        if node.ref in seen_refs:  # V9: the first node with a ref wins
            result.node_drops["duplicate_ref"] += 1
            continue
        seen_refs.add(node.ref)
        valid = _validate_node(node, schema, result.node_drops, result.property_drops)
        if valid is not None:
            by_ref[node.ref] = valid
            result.nodes.append(valid)

    for rel in parsed.relationships:
        start, end = by_ref.get(rel.from_.ref), by_ref.get(rel.to.ref)
        if start is None or end is None:  # V11
            result.relationship_drops["dangling_endpoint"] += 1
            continue
        spec = schema.relationship(start.label, rel.type, end.label)
        if spec is None or (start.label, start.key) == (end.label, end.key):  # V10, V13
            result.relationship_drops["invalid_relationship"] += 1
            continue
        properties, reason = _normalise_properties(rel.properties, spec.properties, result.property_drops)
        missing = [p.name for p in spec.properties.values() if p.required and p.name not in properties]
        if reason is not None or missing:  # V12
            result.relationship_drops["missing_required"] += 1
            continue
        result.relationships.append(ValidRelationship(start.label, start.key, spec.type, end.label, end.key,
                                                      properties))
    return result


# --------------------------------------------------------------------------- merge windows (FR-5.5)


def merge_windows(windows: list[WindowResult]) -> FileGraph:
    """Nodes by ``(label, key)``: later non-null values win. Relationships by identity: first wins."""
    graph = FileGraph()
    nodes: dict[tuple[str, str], ValidNode] = {}
    relationships: dict[tuple[str, str, str, str, str], ValidRelationship] = {}
    for window in windows:
        graph.node_drops.update(window.node_drops)
        graph.relationship_drops.update(window.relationship_drops)
        graph.property_drops.update(window.property_drops)
        for node in window.nodes:
            identity = (node.label, node.key)
            existing = nodes.get(identity)
            if existing is None:
                nodes[identity] = node
                continue
            merged = dict(existing.properties)
            for name, value in node.properties.items():
                if name in merged and merged[name] != value:
                    graph.conflicts += 1
                merged[name] = value
            nodes[identity] = ValidNode(node.label, node.key, merged, existing.key_derived and node.key_derived)
        for rel in window.relationships:
            relationships.setdefault(rel.identity, rel)
    graph.nodes = list(nodes.values())
    graph.relationships = list(relationships.values())
    return graph
