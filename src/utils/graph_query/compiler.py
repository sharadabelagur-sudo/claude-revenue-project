"""Graph Compiler (spec 12 FR-7, step 6): ``QueryAST`` -> parameterised, read-only Cypher.

Only ``MATCH … WHERE … RETURN … ORDER BY … LIMIT $limit`` is emitted. Labels, relationship types and
property keys are identifier-checked and backtick-quoted; variables and aliases are renamed (``n0``,
``r0``, ``c0``), so no DSL string reaches the text; every value is a parameter ``$pN``.
"""

from dataclasses import dataclass, field
from typing import Any

from src.utils.graph_query.query_ast import QueryAST
from src.utils.ontology import IDENTIFIER

NO_VALUE_OPS = frozenset({"IS NULL", "IS NOT NULL"})
VALUE_OPS = frozenset({"=", "<>", "<", "<=", ">", ">=", "IN", "CONTAINS", "STARTS WITH"})
AGGREGATES = frozenset({"count", "sum", "avg", "min", "max"})
DIRECTIONS = frozenset({"ASC", "DESC"})


@dataclass(frozen=True)
class CompiledQuery:
    cypher: str
    params: dict[str, Any]
    columns: dict[str, str] = field(default_factory=dict)  # "c0" -> DSL alias


def _ident(name: Any) -> str:
    """Defence in depth: the names passed the ontology already, but the compiler does not trust its input."""
    if not isinstance(name, str) or not IDENTIFIER.match(name):
        raise ValueError("unsafe Cypher identifier")
    return f"`{name}`"


def compile_query(ast: QueryAST) -> CompiledQuery:
    nodes: dict[str, str] = {ast.anchor.var: "n0"}
    for traversal in ast.traversals:
        if traversal.to_is_new and traversal.to.var not in nodes:
            nodes[traversal.to.var] = f"n{len(nodes)}"

    referenced = {f.var for f in ast.filters} | {r.var for r in ast.returns}
    rels: dict[str, str] = {}
    for traversal in ast.traversals:
        if traversal.rel_var is not None and traversal.rel_var in referenced and traversal.rel_var not in rels:
            rels[traversal.rel_var] = f"r{len(rels)}"
    names = {**nodes, **rels}

    def var(name: str) -> str:
        if name not in names:
            raise ValueError("unknown query variable")
        return names[name]

    # MATCH
    first = f"({nodes[ast.anchor.var]}:{_ident(ast.anchor.label)})"
    patterns: list[str] = []
    for i, t in enumerate(ast.traversals):
        rel_name = rels.get(t.rel_var, "") if t.rel_var is not None else ""
        rel = f"[{rel_name}:{_ident(t.rel_type)}]"
        if t.direction == "out":
            arrow = f"-{rel}->"
        elif t.direction == "in":
            arrow = f"<-{rel}-"
        else:
            raise ValueError("unknown traversal direction")
        to = f"({var(t.to.var)}:{_ident(t.to.label)})" if t.to_is_new else f"({var(t.to.var)})"
        if i == 0:
            first += arrow + to
        else:
            patterns.append(f"({var(t.from_var)}){arrow}{to}")
    clauses = ["MATCH " + ", ".join([first, *patterns])]

    # WHERE
    params: dict[str, Any] = {}
    conditions = []
    for f in ast.filters:
        target = f"{var(f.var)}.{_ident(f.property)}"
        if f.op in NO_VALUE_OPS:
            conditions.append(f"{target} {f.op}")
        elif f.op in VALUE_OPS:
            name = f"p{len(params)}"
            params[name] = list(f.value) if isinstance(f.value, tuple) else f.value
            conditions.append(f"{target} {f.op} ${name}")
        else:
            raise ValueError("unknown filter operator")
    if conditions:
        clauses.append("WHERE " + " AND ".join(conditions))

    # RETURN
    columns: dict[str, str] = {}
    alias_columns: dict[str, str] = {}
    items = []
    for i, r in enumerate(ast.returns):
        column = f"c{i}"
        columns[column] = r.alias
        alias_columns[r.alias] = column
        operand = f"{var(r.var)}.{_ident(r.property)}" if r.property is not None else var(r.var)
        if r.aggregate is None:
            if r.property is None:
                raise ValueError("whole nodes are never returned")
            expression = operand
        elif r.aggregate in AGGREGATES:
            expression = f"{r.aggregate}({'DISTINCT ' if r.distinct else ''}{operand})"
        else:
            raise ValueError("unknown aggregate")
        items.append(f"{expression} AS {column}")
    clauses.append("RETURN " + ("DISTINCT " if ast.distinct else "") + ", ".join(items))

    # ORDER BY
    if ast.order_by:
        order = []
        for o in ast.order_by:
            if o.alias not in alias_columns or o.direction not in DIRECTIONS:
                raise ValueError("invalid order")
            order.append(f"{alias_columns[o.alias]} {o.direction}")
        clauses.append("ORDER BY " + ", ".join(order))

    if not isinstance(ast.limit, int) or isinstance(ast.limit, bool):
        raise ValueError("invalid limit")
    clauses.append("LIMIT $limit")
    params["limit"] = ast.limit
    return CompiledQuery(" ".join(clauses), params, columns)
