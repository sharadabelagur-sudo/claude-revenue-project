"""Unit tests for ``Neo4jConnection`` and the Cypher builders (spec 09 FR-8). No server needed."""

from unittest.mock import MagicMock

import pytest

from src.db import neo4j_connection
from src.db.neo4j_connection import Neo4jConnection
from src.repository.knowledge_graph import (
    KnowledgeGraphRepository,
    RelWriteGroup,
    _identifier,
    node_merge_query,
    relationship_merge_query,
)
from src.utils.exception import AppException


@pytest.fixture(autouse=True)
def _closed():
    Neo4jConnection.close()
    yield
    Neo4jConnection.close()


def test_get_driver_before_connect_is_500() -> None:
    with pytest.raises(AppException) as info:
        Neo4jConnection.get_driver()
    assert info.value.status_code == 500
    assert not Neo4jConnection.is_connected()
    assert not KnowledgeGraphRepository().is_available()


def test_connect_replaces_previous_driver(monkeypatch: pytest.MonkeyPatch) -> None:
    drivers = [MagicMock(), MagicMock()]
    factory = MagicMock(side_effect=drivers)
    monkeypatch.setattr(neo4j_connection.GraphDatabase, "driver", factory)
    Neo4jConnection.connect("neo4j://a:7687", "u", "p", "db1")
    Neo4jConnection.connect("neo4j://b:7687", "u", "p", "")
    drivers[0].close.assert_called_once()
    assert Neo4jConnection.get_driver() is drivers[1]
    assert Neo4jConnection.get_database() is None
    assert factory.call_args.kwargs == {"auth": ("u", "p"), "connection_timeout": 5.0,
                                        "max_transaction_retry_time": neo4j_connection.MAX_TRANSACTION_RETRY_SECONDS}
    assert KnowledgeGraphRepository().is_available()


def test_close_is_idempotent_and_survives_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    driver = MagicMock()
    driver.close.side_effect = RuntimeError("x")
    monkeypatch.setattr(neo4j_connection.GraphDatabase, "driver", lambda *a, **k: driver)
    Neo4jConnection.connect("neo4j://a:7687", "u", "p")
    Neo4jConnection.close()
    Neo4jConnection.close()
    assert not Neo4jConnection.is_connected()


@pytest.mark.parametrize("name", ["neo4j", "neo4j.io", "openai", "openai._base_client", "httpcore"])
def test_library_debug_logs_are_capped(name: str) -> None:
    """Spec 09 NFR-1: these libraries log Cypher parameters / prompts at DEBUG."""
    import logging

    from src.logging.logger import setup_logging
    setup_logging()
    assert logging.getLogger(name).getEffectiveLevel() >= logging.INFO


def test_connect_does_not_contact_the_server() -> None:
    Neo4jConnection.connect("neo4j://127.0.0.1:1", "u", "p")  # nothing listens on port 1
    assert Neo4jConnection.is_connected()


@pytest.mark.parametrize("name", ["Deal` DELETE", "a b", "1abc", "", "x;y", "name})", "Déal", None])
def test_identifier_refuses_unsafe_names(name) -> None:
    with pytest.raises(ValueError):
        _identifier(name)


def test_queries_quote_identifiers_and_parameterise_values() -> None:
    query = node_merge_query("Deal", "deal_id")
    assert "MERGE (n:`Deal` {`deal_id`: row.key})" in query
    assert "SET n += row.props" in query and "$now" in query
    rel = relationship_merge_query(RelWriteGroup("Deal", "deal_id", "TARGETS_ACCOUNT", "Account", "account_id"))
    assert "MERGE (a)-[r:`TARGETS_ACCOUNT`]->(b)" in rel
    assert "ON CREATE SET r += row.props" in rel and "ON MATCH" not in rel
    with pytest.raises(ValueError):
        node_merge_query("Deal`) DETACH DELETE n //", "deal_id")
