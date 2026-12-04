"""Neo4j data access for the knowledge-graph pipeline (spec 09 FR-8.2, FR-8.3).

Cypher only. Labels, relationship types and property keys cannot be query parameters, so they are put in
the query text only after :func:`_identifier` checks them; every value is a parameter. Node keys and
property values are never logged: only labels, types and counts.
"""

import logging
import re
from dataclasses import dataclass, field
from typing import Any

from neo4j import unit_of_work
from neo4j.exceptions import ServiceUnavailable, SessionExpired

from src.db.neo4j_connection import Neo4jConnection

logger = logging.getLogger(__name__)

DEFAULT_BATCH_SIZE = 500
QUERY_TIMEOUT_SECONDS = 10.0  # server-side timeout of a retrieval read query (spec 12 FR-8)
_IDENTIFIER = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")


class GraphUnavailableError(RuntimeError):
    """Neo4j could not be reached (the driver's ``ServiceUnavailable`` / ``SessionExpired``)."""


def _reraise(e: Exception, what: str) -> None:
    logger.error("%s failed: %s", what, type(e).__name__)
    if isinstance(e, (ServiceUnavailable, SessionExpired)):
        raise GraphUnavailableError("graph database unavailable") from None
    raise e


def _identifier(name: str) -> str:
    """Backtick-quoted identifier; anything but ``[A-Za-z][A-Za-z0-9_]*`` is refused."""
    if not isinstance(name, str) or not _IDENTIFIER.match(name):
        raise ValueError("unsafe Cypher identifier")
    return f"`{name}`"


def _batches(rows: list, size: int):
    size = max(size, 1)
    for start in range(0, len(rows), size):
        yield rows[start:start + size]


@dataclass
class NodeWriteGroup:
    label: str
    key_property: str
    rows: list[dict[str, Any]] = field(default_factory=list)  # {key, props, document_id, user_id}


@dataclass
class RelWriteGroup:
    from_label: str
    from_key_property: str
    type: str
    to_label: str
    to_key_property: str
    rows: list[dict[str, Any]] = field(default_factory=list)  # {from_key, to_key, props, document_id, user_id}


@dataclass(frozen=True)
class WriteCounters:
    nodes_created: int = 0
    relationships_created: int = 0
    properties_set: int = 0


def node_merge_query(label: str, key_property: str) -> str:
    return (
        "UNWIND $rows AS row "
        f"MERGE (n:{_identifier(label)} {{{_identifier(key_property)}: row.key}}) "
        "ON CREATE SET n.kg_created_at = $now, n.source_document_ids = [], n.source_user_ids = [] "
        "SET n += row.props, n.kg_updated_at = $now, "
        "n.source_document_ids = CASE WHEN row.document_id IN coalesce(n.source_document_ids, []) "
        "THEN n.source_document_ids ELSE coalesce(n.source_document_ids, []) + row.document_id END, "
        "n.source_user_ids = CASE WHEN row.user_id IN coalesce(n.source_user_ids, []) "
        "THEN n.source_user_ids ELSE coalesce(n.source_user_ids, []) + row.user_id END"
    )


def relationship_merge_query(group: RelWriteGroup) -> str:
    return (
        "UNWIND $rows AS row "
        f"MATCH (a:{_identifier(group.from_label)} {{{_identifier(group.from_key_property)}: row.from_key}}) "
        f"MATCH (b:{_identifier(group.to_label)} {{{_identifier(group.to_key_property)}: row.to_key}}) "
        f"MERGE (a)-[r:{_identifier(group.type)}]->(b) "
        "ON CREATE SET r += row.props, r.kg_created_at = $now, "
        "r.source_document_ids = [row.document_id], r.source_user_ids = [row.user_id]"
    )


class KnowledgeGraphRepository:

    def __init__(self, batch_size: int = DEFAULT_BATCH_SIZE) -> None:
        self._batch_size = batch_size

    def _session(self):
        return Neo4jConnection.get_driver().session(database=Neo4jConnection.get_database())

    def is_available(self) -> bool:
        return Neo4jConnection.is_connected()

    def ensure_constraints(self) -> None:
        """Uniqueness constraints from the ontology seed (``IF NOT EXISTS``, so idempotent)."""
        from ontology.seed.ontology_seed import CONSTRAINTS

        logger.info("Ensuring %d Neo4j constraints", len(CONSTRAINTS))
        try:
            with self._session() as session:
                for statement in CONSTRAINTS:
                    session.run(statement).consume()
        except Exception as e:  # noqa: BLE001
            _reraise(e, "Ensuring Neo4j constraints")

    def find_existing_node_keys(self, label: str, key_property: str, keys: list[str]) -> set[str]:
        logger.info("Resolving nodes: label=%s keys=%d", label, len(keys))
        query = (f"UNWIND $keys AS key MATCH (n:{_identifier(label)} {{{_identifier(key_property)}: key}}) "
                 "RETURN DISTINCT key")
        found: set[str] = set()
        try:
            with self._session() as session:
                for batch in _batches(list(keys), self._batch_size):
                    records = session.execute_read(lambda tx, b=batch: list(tx.run(query, keys=b)))
                    found.update(record["key"] for record in records)
        except Exception as e:  # noqa: BLE001 - logged, then re-raised (unavailable -> GraphUnavailableError)
            _reraise(e, f"Resolving nodes (label={label})")
        return found

    def find_existing_relationships(self, from_label: str, from_key: str, rel_type: str, to_label: str,
                                    to_key: str, pairs: list[tuple[str, str]]) -> set[tuple[str, str]]:
        logger.info("Resolving relationships: %s-%s->%s pairs=%d", from_label, rel_type, to_label, len(pairs))
        query = (
            "UNWIND $pairs AS p "
            f"MATCH (a:{_identifier(from_label)} {{{_identifier(from_key)}: p.from_key}})"
            f"-[:{_identifier(rel_type)}]->"
            f"(b:{_identifier(to_label)} {{{_identifier(to_key)}: p.to_key}}) "
            "RETURN DISTINCT p.from_key AS from_key, p.to_key AS to_key"
        )
        found: set[tuple[str, str]] = set()
        rows = [{"from_key": a, "to_key": b} for a, b in pairs]
        try:
            with self._session() as session:
                for batch in _batches(rows, self._batch_size):
                    records = session.execute_read(lambda tx, b=batch: list(tx.run(query, pairs=b)))
                    found.update((record["from_key"], record["to_key"]) for record in records)
        except Exception as e:  # noqa: BLE001
            _reraise(e, f"Resolving relationships (type={rel_type})")
        return found

    def run_query(self, cypher: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        """Spec 12 FR-8: one compiled retrieval query in a **read** transaction (Neo4j refuses writes).

        Logs counts only: never the Cypher text, the parameter values or the records.
        """
        logger.info("Running read query: params=%d", len(params))

        @unit_of_work(timeout=QUERY_TIMEOUT_SECONDS)
        def work(tx) -> list[dict[str, Any]]:
            return [record.data() for record in tx.run(cypher, params)]

        try:
            with self._session() as session:
                records = session.execute_read(work)
        except Exception as e:  # noqa: BLE001 - logged, then re-raised (unavailable -> GraphUnavailableError)
            _reraise(e, "Running read query")
        logger.info("Read query returned %d records", len(records))
        return records

    def write_graph(self, node_groups: list[NodeWriteGroup], rel_groups: list[RelWriteGroup], *,
                    now: str) -> WriteCounters:
        """All nodes, then all relationships, in one write transaction."""
        logger.info("Writing graph: node_groups=%d nodes=%d rel_groups=%d relationships=%d",
                    len(node_groups), sum(len(g.rows) for g in node_groups),
                    len(rel_groups), sum(len(g.rows) for g in rel_groups))
        statements = [(node_merge_query(g.label, g.key_property), batch)
                      for g in node_groups for batch in _batches(g.rows, self._batch_size)]
        statements += [(relationship_merge_query(g), batch)
                       for g in rel_groups for batch in _batches(g.rows, self._batch_size)]

        def work(tx) -> WriteCounters:
            nodes = relationships = properties = 0
            for query, rows in statements:
                counters = tx.run(query, rows=rows, now=now).consume().counters
                nodes += counters.nodes_created
                relationships += counters.relationships_created
                properties += counters.properties_set
            return WriteCounters(nodes, relationships, properties)

        try:
            with self._session() as session:
                counters = session.execute_write(work)
        except Exception as e:  # noqa: BLE001
            _reraise(e, "Writing graph")
        logger.info("Graph written: nodes_created=%d relationships_created=%d properties_set=%d",
                    counters.nodes_created, counters.relationships_created, counters.properties_set)
        return counters
