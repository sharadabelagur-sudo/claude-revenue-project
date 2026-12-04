"""The Query AST (spec 12 FR-6, step 5): the planned query, independent of Cypher syntax.

Frozen dataclasses of plain Python values; ``IN`` lists are tuples, so an AST is hashable and comparable.
(Not named ``ast.py``, so it does not shadow the standard library module.)
"""

from dataclasses import dataclass
from typing import Any, Literal


@dataclass(frozen=True)
class NodeRef:
    var: str            # DSL var, renamed by the compiler
    label: str


@dataclass(frozen=True)
class Traversal:
    from_var: str       # already placed
    rel_var: str | None
    rel_type: str
    to: NodeRef
    direction: Literal["out", "in"]   # relative to from_var
    to_is_new: bool


@dataclass(frozen=True)
class Filter:
    var: str
    property: str
    op: str
    value: Any          # scalar, tuple of scalars, or None


@dataclass(frozen=True)
class ReturnItem:
    var: str
    property: str | None
    aggregate: str | None
    distinct: bool
    alias: str


@dataclass(frozen=True)
class OrderItem:
    alias: str
    direction: Literal["ASC", "DESC"]


@dataclass(frozen=True)
class QueryAST:
    anchor: NodeRef
    traversals: tuple[Traversal, ...]
    filters: tuple[Filter, ...]
    returns: tuple[ReturnItem, ...]
    order_by: tuple[OrderItem, ...]
    distinct: bool
    limit: int
