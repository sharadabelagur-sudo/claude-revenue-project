"""Spec 12 §7.2: ``KnowledgeGraphRepository.run_query`` with a mocked driver (FR-8)."""

import logging
from typing import Any
from unittest.mock import MagicMock

import pytest
from neo4j.exceptions import ClientError, ServiceUnavailable, SessionExpired

from src.db.neo4j_connection import Neo4jConnection
from src.repository.knowledge_graph import QUERY_TIMEOUT_SECONDS, GraphUnavailableError, KnowledgeGraphRepository
from tests.graph_query_fakes import GOLDEN_CYPHER, SENTINEL_A, SENTINEL_V

PARAMS = {"p0": "Lost", "limit": 10}


class Record:
    def __init__(self, data: dict[str, Any]) -> None:
        self._data = data

    def data(self) -> dict[str, Any]:
        return dict(self._data)


@pytest.fixture
def driver(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """A driver whose ``session().execute_read(fn)`` runs ``fn(tx)``; ``tx.run`` yields ``driver.records``."""
    driver = MagicMock()
    driver.records = []
    driver.work = []
    tx = MagicMock()
    tx.run.side_effect = lambda *_a, **_k: iter([Record(r) for r in driver.records])
    driver.tx = tx
    session = driver.session.return_value.__enter__.return_value

    def execute_read(fn):
        driver.work.append(fn)
        return fn(tx)

    session.execute_read.side_effect = execute_read
    driver.session_obj = session
    monkeypatch.setattr(Neo4jConnection, "get_driver", classmethod(lambda cls: driver))
    monkeypatch.setattr(Neo4jConnection, "get_database", classmethod(lambda cls: "kgdb"))
    return driver


def test_ut_kgr_rq_01_returns_dicts(driver: MagicMock) -> None:
    driver.records = [{"a": 1}, {"a": 2}]
    assert KnowledgeGraphRepository().run_query(GOLDEN_CYPHER, PARAMS) == [{"a": 1}, {"a": 2}]


def test_ut_kgr_rq_02_read_transaction(driver: MagicMock) -> None:
    KnowledgeGraphRepository().run_query(GOLDEN_CYPHER, PARAMS)
    assert driver.session_obj.execute_read.call_count == 1
    driver.session_obj.execute_write.assert_not_called()


def test_ut_kgr_rq_03_parameters_passed_separately(driver: MagicMock) -> None:
    KnowledgeGraphRepository().run_query(GOLDEN_CYPHER, PARAMS)
    driver.tx.run.assert_called_once_with(GOLDEN_CYPHER, PARAMS)


def test_ut_kgr_rq_04_timeout(driver: MagicMock) -> None:
    KnowledgeGraphRepository().run_query(GOLDEN_CYPHER, PARAMS)
    assert driver.work[0].timeout == QUERY_TIMEOUT_SECONDS == 10.0


def test_ut_kgr_rq_05_database_selection(driver: MagicMock) -> None:
    KnowledgeGraphRepository().run_query(GOLDEN_CYPHER, PARAMS)
    driver.session.assert_called_once_with(database="kgdb")


@pytest.mark.parametrize("error", [ServiceUnavailable("down"), SessionExpired("gone")])
def test_ut_kgr_rq_06_unavailable(driver: MagicMock, error: Exception, caplog: pytest.LogCaptureFixture) -> None:
    driver.session_obj.execute_read.side_effect = error
    with caplog.at_level(logging.ERROR), pytest.raises(GraphUnavailableError):
        KnowledgeGraphRepository().run_query(GOLDEN_CYPHER, PARAMS)
    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert errors == [f"Running read query failed: {type(error).__name__}"]


def test_ut_kgr_rq_07_other_driver_error(driver: MagicMock) -> None:
    driver.session_obj.execute_read.side_effect = ClientError("syntax")
    with pytest.raises(ClientError):
        KnowledgeGraphRepository().run_query(GOLDEN_CYPHER, PARAMS)


def test_ut_kgr_rq_08_empty_result(driver: MagicMock) -> None:
    assert KnowledgeGraphRepository().run_query(GOLDEN_CYPHER, PARAMS) == []


def test_ut_kgr_rq_09_no_content_logging(driver: MagicMock, caplog: pytest.LogCaptureFixture) -> None:
    driver.records = [{"a": SENTINEL_A}]
    with caplog.at_level(logging.DEBUG, logger="src.repository.knowledge_graph"):
        KnowledgeGraphRepository().run_query(GOLDEN_CYPHER, {"p0": SENTINEL_V, "limit": 1})
    assert SENTINEL_V not in caplog.text and SENTINEL_A not in caplog.text
    assert "MATCH" not in caplog.text
    assert "Running read query: params=2" in caplog.text and "Read query returned 1 records" in caplog.text
