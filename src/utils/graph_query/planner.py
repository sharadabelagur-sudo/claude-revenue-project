"""Graph Query Planner (spec 12 FR-5, step 4): validated DSL -> ``QueryAST``. Deterministic, no LLM.

The anchor is the most selective node (an equality on its key property first); the traversals are a BFS
over the relationship pattern from the anchor, ignoring direction, in relationship declaration order.
"""

from collections import deque

from src.utils.graph_query.errors import QueryPlanError
from src.utils.graph_query.query_ast import Filter, NodeRef, OrderItem, QueryAST, ReturnItem, Traversal
from src.utils.graph_query.validator import ValidatedQuery

KEY_EQUALITY_SCORE = 100
EQUALITY_SCORE = 10
OTHER_FILTER_SCORE = 1


def _anchor(validated: ValidatedQuery) -> str:
    dsl = validated.dsl
    scores = {node.var: 0 for node in dsl.match.nodes}
    labels = {node.var: node.label for node in dsl.match.nodes}
    for flt in dsl.where:
        if flt.var not in scores:
            continue  # a relationship filter does not make a node selective
        key = validated.schema.labels[labels[flt.var]].key
        if flt.op == "=" and flt.property == key:
            scores[flt.var] += KEY_EQUALITY_SCORE
        elif flt.op in ("=", "IN"):
            scores[flt.var] += EQUALITY_SCORE
        else:
            scores[flt.var] += OTHER_FILTER_SCORE
    order = list(scores)
    return max(order, key=lambda var: (scores[var], -order.index(var)))


def plan_query(validated: ValidatedQuery) -> QueryAST:
    dsl = validated.dsl
    labels = {node.var: node.label for node in dsl.match.nodes}
    relationships = dsl.match.relationships
    anchor = _anchor(validated)

    placed = {anchor}
    position = {anchor: 0}  # plan position of every node / relationship var, for the filter order
    emitted: set[int] = set()
    traversals: list[Traversal] = []
    queue = deque([anchor])
    while queue:
        current = queue.popleft()
        for i, rel in enumerate(relationships):
            if i in emitted:
                continue
            if rel.from_ == current:
                other, direction = rel.to, "out"
            elif rel.to == current:
                other, direction = rel.from_, "in"
            else:
                continue
            emitted.add(i)
            to_is_new = other not in placed
            traversals.append(Traversal(current, rel.var, rel.type, NodeRef(other, labels[other]), direction,
                                        to_is_new))
            if rel.var is not None:
                position.setdefault(rel.var, len(position))
            if to_is_new:
                placed.add(other)
                position[other] = len(position)
                queue.append(other)
    if len(emitted) != len(relationships) or placed != set(labels):
        raise QueryPlanError("graph pattern is not connected")

    indexed = sorted(enumerate(dsl.where), key=lambda pair: (position.get(pair[1].var, len(position)), pair[0]))
    filters = tuple(
        Filter(flt.var, flt.property, flt.op, tuple(flt.value) if isinstance(flt.value, list) else flt.value)
        for _, flt in indexed
    )
    returns = tuple(ReturnItem(r.var, r.property, r.aggregate, r.distinct, r.alias) for r in dsl.return_)
    order_by = tuple(OrderItem(o.alias, o.direction) for o in dsl.order_by)
    return QueryAST(NodeRef(anchor, labels[anchor]), tuple(traversals), filters, returns, order_by,
                    dsl.distinct, dsl.limit)
