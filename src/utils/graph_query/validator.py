"""Ontology validator for the Graph Query DSL (spec 12 FR-4, step 3).

Checks every label, relationship triple and property against ``OntologySchema`` (the source of truth,
not the shorter ``ontology_context.md``), then the operator, value, aggregate and pattern rules. All
problems are collected before one ``OntologyValidationError`` is raised. Problem texts name positions
(``where[1]``), never values. The input DSL is never mutated.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from src.utils.graph_query.dsl import MAX_IN_VALUES, MAX_VALUE_CHARS, GraphQueryDSL
from src.utils.graph_query.errors import OntologyValidationError
from src.utils.ontology import META_LABELS, SYSTEM_PROPERTIES, OntologySchema, PropertySpec

NULL_OPS = frozenset({"IS NULL", "IS NOT NULL"})
STRING_OPS = frozenset({"CONTAINS", "STARTS WITH"})
RANGE_OPS = frozenset({"<", "<=", ">", ">="})
NUMERIC_TYPES = frozenset({"INTEGER", "FLOAT"})

Owner = tuple[str, Any]  # ("node", label) | ("rel", (from_label, type, to_label))


@dataclass(frozen=True)
class ValidatedQuery:
    dsl: GraphQueryDSL                 # after V2 flips and V7 enum canonicalisation (a copy)
    var_owner: Mapping[str, Owner]
    schema: OntologySchema


def _is_scalar(value: Any) -> bool:
    if isinstance(value, str):
        return len(value) <= MAX_VALUE_CHARS
    return isinstance(value, (bool, int, float))


def _type_matches(value: Any, data_type: str) -> bool:
    if data_type == "STRING":
        return isinstance(value, str)
    if data_type == "INTEGER":
        return isinstance(value, int) and not isinstance(value, bool)
    if data_type == "FLOAT":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if data_type == "BOOLEAN":
        return isinstance(value, bool)
    return False


def _canonical_enum(value: Any, enum_values: tuple[str, ...]) -> str | None:
    if not isinstance(value, str):
        return None
    lowered = value.casefold()
    return next((e for e in enum_values if e.casefold() == lowered), None)


class _Validator:
    def __init__(self, dsl: GraphQueryDSL, schema: OntologySchema) -> None:
        self.dsl = dsl.model_copy(deep=True)
        self.schema = schema
        self.unknown: list[str] = []
        self.problems: list[str] = []
        self.node_label: dict[str, str | None] = {}     # declared node var -> valid label (or None)
        self.var_owner: dict[str, Owner] = {}
        self.rel_vars: set[str] = set()
        self.invalid_owner_vars: set[str] = set()       # declared vars whose label / triple is unknown

    def run(self) -> ValidatedQuery:
        self._nodes()
        self._relationships()
        self._filters()
        self._returns()
        self._order_by()
        self._connected()
        if self.unknown or self.problems:
            raise OntologyValidationError(
                f"graph DSL failed validation: {len(set(self.unknown))} unknown terms, "
                f"{len(self.problems)} problems",
                unknown_terms=self.unknown, problems=self.problems)
        return ValidatedQuery(self.dsl, dict(self.var_owner), self.schema)

    # V1, V4 -------------------------------------------------------------------------------------
    def _nodes(self) -> None:
        for i, node in enumerate(self.dsl.match.nodes):
            if node.var in self.node_label:
                self.problems.append(f"match.nodes[{i}]: duplicate variable")
                continue
            if node.label in self.schema.labels and node.label not in META_LABELS:
                self.node_label[node.var] = node.label
                self.var_owner[node.var] = ("node", node.label)
            else:
                self.unknown.append(f"Label:{node.label}")
                self.node_label[node.var] = None
                self.invalid_owner_vars.add(node.var)

    # V2, V4 -------------------------------------------------------------------------------------
    def _relationships(self) -> None:
        for i, rel in enumerate(self.dsl.match.relationships):
            where = f"match.relationships[{i}]"
            if rel.var is not None:
                if rel.var in self.node_label or rel.var in self.rel_vars:
                    self.problems.append(f"{where}: duplicate variable")
                self.rel_vars.add(rel.var)
            if rel.from_ not in self.node_label or rel.to not in self.node_label:
                self.problems.append(f"{where}: undeclared node variable")
                if rel.var is not None:
                    self.invalid_owner_vars.add(rel.var)
                continue
            from_label, to_label = self.node_label[rel.from_], self.node_label[rel.to]
            if from_label is None or to_label is None:  # the label is already reported
                if rel.var is not None:
                    self.invalid_owner_vars.add(rel.var)
                continue
            if self.schema.relationship(from_label, rel.type, to_label) is not None:
                triple = (from_label, rel.type, to_label)
            elif self.schema.relationship(to_label, rel.type, from_label) is not None:
                rel.from_, rel.to = rel.to, rel.from_  # a direction mistake: flip it
                triple = (to_label, rel.type, from_label)
            else:
                self.unknown.append(f"Rel:{from_label}-{rel.type}->{to_label}")
                if rel.var is not None:
                    self.invalid_owner_vars.add(rel.var)
                continue
            if rel.var is not None and rel.var not in self.var_owner:
                self.var_owner[rel.var] = ("rel", triple)

    # V3 -----------------------------------------------------------------------------------------
    def _property(self, where: str, var: str, prop: str) -> PropertySpec | None:
        """The property spec, or ``None`` after recording the problem / unknown term."""
        owner = self.var_owner.get(var)
        if owner is None:
            if var not in self.invalid_owner_vars:
                self.problems.append(f"{where}: undeclared variable")
            return None
        if owner[0] == "node":
            properties, owner_name = self.schema.labels[owner[1]].properties, owner[1]
        else:
            from_label, rel_type, to_label = owner[1]
            properties = self.schema.relationship(from_label, rel_type, to_label).properties
            owner_name = f"{from_label}-{rel_type}->{to_label}"
        spec = properties.get(prop)
        if spec is None or prop in SYSTEM_PROPERTIES:
            self.unknown.append(f"{owner_name}.{prop}")
            return None
        return spec

    def _var_known(self, where: str, var: str) -> bool:
        if var in self.var_owner:
            return True
        if var not in self.invalid_owner_vars:
            self.problems.append(f"{where}: undeclared variable")
        return False

    # V5, V6, V7 ---------------------------------------------------------------------------------
    def _filters(self) -> None:
        for i, flt in enumerate(self.dsl.where):
            where = f"where[{i}]"
            spec = self._property(where, flt.var, flt.property)
            if spec is None:
                continue
            op, value = flt.op, flt.value
            if op in NULL_OPS:
                if value is not None:
                    self.problems.append(f"{where}: {op} takes no value")
                continue
            if spec.data_type == "LIST":
                self.problems.append(f"{where}: list properties allow only IS NULL / IS NOT NULL")
                continue
            if op == "IN":
                if not isinstance(value, list) or not value or len(value) > MAX_IN_VALUES:
                    self.problems.append(f"{where}: IN needs a list of 1 to {MAX_IN_VALUES} values")
                    continue
                if not all(_is_scalar(v) for v in value):
                    self.problems.append(f"{where}: IN values must be scalars")
                    continue
                values = value
            else:
                if value is None or isinstance(value, list):
                    self.problems.append(f"{where}: {op} needs one scalar value")
                    continue
                values = [value]
            if op in STRING_OPS and (spec.data_type != "STRING" or not isinstance(value, str)):
                self.problems.append(f"{where}: {op} needs a string property and a string value")
                continue
            if op in RANGE_OPS and spec.data_type == "BOOLEAN":
                self.problems.append(f"{where}: {op} is not allowed on a boolean property")
                continue
            if not all(_type_matches(v, spec.data_type) for v in values):
                self.problems.append(f"{where}: value type does not match {spec.data_type}")
                continue
            if spec.enum_values:
                canonical = [_canonical_enum(v, spec.enum_values) for v in values]
                if any(c is None for c in canonical):
                    self.problems.append(f"{where}: value is not one of the allowed enum values")
                    continue
                flt.value = canonical if op == "IN" else canonical[0]

    # V8 -----------------------------------------------------------------------------------------
    def _returns(self) -> None:
        aliases: set[str] = set()
        for i, ret in enumerate(self.dsl.return_):
            where = f"return[{i}]"
            if ret.alias in aliases:
                self.problems.append(f"{where}: duplicate alias")
            aliases.add(ret.alias)
            if ret.distinct and ret.aggregate != "count":
                self.problems.append(f"{where}: distinct is only allowed with count")
            if ret.property is None:
                if ret.aggregate != "count":
                    self.problems.append(f"{where}: needs a property (whole nodes are never returned)")
                self._var_known(where, ret.var)
                continue
            spec = self._property(where, ret.var, ret.property)
            if spec is None:
                continue
            if ret.aggregate in ("sum", "avg") and spec.data_type not in NUMERIC_TYPES:
                self.problems.append(f"{where}: {ret.aggregate} needs a numeric property")
            elif ret.aggregate in ("min", "max") and spec.data_type == "LIST":
                self.problems.append(f"{where}: {ret.aggregate} needs a scalar property")

    # V9 -----------------------------------------------------------------------------------------
    def _order_by(self) -> None:
        aliases = {ret.alias for ret in self.dsl.return_}
        for i, order in enumerate(self.dsl.order_by):
            if order.alias not in aliases:
                self.problems.append(f"order_by[{i}]: alias is not a return alias")

    # V10 ----------------------------------------------------------------------------------------
    def _connected(self) -> None:
        nodes = list(self.node_label)
        if len(nodes) <= 1:
            return
        neighbours: dict[str, set[str]] = {var: set() for var in nodes}
        for rel in self.dsl.match.relationships:
            if rel.from_ in neighbours and rel.to in neighbours:
                neighbours[rel.from_].add(rel.to)
                neighbours[rel.to].add(rel.from_)
        seen, stack = {nodes[0]}, [nodes[0]]
        while stack:
            for other in neighbours[stack.pop()] - seen:
                seen.add(other)
                stack.append(other)
        if len(seen) != len(nodes):
            self.problems.append("match: the pattern is not connected")


def validate_dsl(dsl: GraphQueryDSL, schema: OntologySchema) -> ValidatedQuery:
    """Validate ``dsl`` against ``schema``; raises ``OntologyValidationError`` with every problem found."""
    return _Validator(dsl, schema).run()
