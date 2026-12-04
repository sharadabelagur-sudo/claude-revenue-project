"""Test doubles for the knowledge-graph retrieval (spec 12 §7.1). No test calls OpenAI or needs Neo4j."""

import copy
import json
from collections.abc import Iterable
from typing import Any

from src.services.graph_retrieval import GraphRetrievalService
from src.utils.graph_query import GraphQueryDSL, parse_dsl
from src.utils.ontology import load_ontology_schema
from tests.agent_fakes import FakeChatLLM

SENTINEL_Q = "QUESTION-SENTINEL-6b1f"
SENTINEL_V = "VALUE-SENTINEL-93ac"
SENTINEL_A = "ANSWER-SENTINEL-27de"

GOLDEN_CYPHER = (
    "MATCH (n0:`Deal`)-[r0:`LOST_DUE_TO`]->(n1:`LossReason`) "
    "WHERE n0.`status` = $p0 AND r0.`is_primary` = $p1 "
    "RETURN n1.`name` AS c0, count(DISTINCT n0) AS c1, sum(n0.`deal_value`) AS c2 "
    "ORDER BY c1 DESC LIMIT $limit"
)
GOLDEN_PARAMS = {"p0": "Lost", "p1": True, "limit": 10}

_BASE: dict[str, Any] = {
    "match": {
        "nodes": [{"var": "d", "label": "Deal"}, {"var": "r", "label": "LossReason"}],
        "relationships": [{"var": "l", "from": "d", "type": "LOST_DUE_TO", "to": "r"}],
    },
    "where": [
        {"var": "d", "property": "status", "op": "=", "value": "Lost"},
        {"var": "l", "property": "is_primary", "op": "=", "value": True},
    ],
    "return": [
        {"var": "r", "property": "name", "alias": "reason"},
        {"var": "d", "aggregate": "count", "distinct": True, "alias": "lost_deals"},
        {"var": "d", "property": "deal_value", "aggregate": "sum", "alias": "lost_value"},
    ],
    "order_by": [{"alias": "lost_deals", "direction": "DESC"}],
    "distinct": False,
    "limit": 10,
}


def dsl(**overrides: Any) -> dict[str, Any]:
    """The spec §3.1 DSL as a dict (a fresh deep copy), with top-level overrides. ``return_`` -> ``return``."""
    data = copy.deepcopy(_BASE)
    for key, value in overrides.items():
        data["return" if key == "return_" else key] = value
    return data


def dsl_json(**overrides: Any) -> str:
    return json.dumps(dsl(**overrides))


def parsed(data: dict[str, Any] | None = None, **overrides: Any) -> GraphQueryDSL:
    result = parse_dsl(json.dumps(data if data is not None else dsl(**overrides)))
    assert isinstance(result, GraphQueryDSL)
    return result


def nodes(*pairs: tuple[str, str]) -> list[dict[str, str]]:
    return [{"var": var, "label": label} for var, label in pairs]


def rel(from_: str, type_: str, to: str, var: str | None = None) -> dict[str, Any]:
    data: dict[str, Any] = {"from": from_, "type": type_, "to": to}
    if var is not None:
        data["var"] = var
    return data


def flt(var: str, prop: str, op: str, *value: Any) -> dict[str, Any]:
    data: dict[str, Any] = {"var": var, "property": prop, "op": op}
    if value:
        data["value"] = value[0]
    return data


def ret(var: str, alias: str, prop: str | None = None, aggregate: str | None = None,
        distinct: bool = False) -> dict[str, Any]:
    data: dict[str, Any] = {"var": var, "alias": alias}
    if prop is not None:
        data["property"] = prop
    if aggregate is not None:
        data["aggregate"] = aggregate
    if distinct:
        data["distinct"] = True
    return data


def query(node_pairs: list[tuple[str, str]], rels: list[dict] = (), where: list[dict] = (),
          returns: list[dict] | None = None, **extra: Any) -> dict[str, Any]:
    """A DSL dict built from parts; the default return counts the first node."""
    data = {"match": {"nodes": nodes(*node_pairs), "relationships": list(rels)}, "where": list(where),
            "return": returns if returns is not None else [ret(node_pairs[0][0], "n", aggregate="count")]}
    data.update(extra)
    return data


class FakeGraphRepository:
    """Stands in for ``KnowledgeGraphRepository``: records ``run_query`` calls, raises or returns records."""

    def __init__(self, records: Iterable[dict[str, Any]] = (), *, raises: BaseException | None = None,
                 available: bool = True) -> None:
        self.records = list(records)
        self.raises = raises
        self.available = available
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def is_available(self) -> bool:
        return self.available

    def run_query(self, cypher: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        self.calls.append((cypher, dict(params)))
        if self.raises is not None:
            raise self.raises
        return [dict(r) for r in self.records]


def make_service(json_responses: Iterable[str | BaseException] = (), chat_responses: Iterable[str | BaseException] = (),
                 repo: FakeGraphRepository | None = None) -> GraphRetrievalService:
    llm = FakeChatLLM(json_responses, chat_responses, default_route=dsl_json())
    return GraphRetrievalService(llm=llm, repo=repo or FakeGraphRepository(), schema=load_ontology_schema())
