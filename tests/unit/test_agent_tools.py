"""Spec 13 §7.2: the ``vector_search`` adapter (FR-7); spec 12 §7.2: the ``graph_search`` adapter (FR-11)."""

import logging
import subprocess
import sys
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from src.agents.graph_agent import GraphAgent
from src.agents.tools import graph_search, make_graph_search, make_vector_search, vector_search
from src.agents.vector_agent import VectorAgent
from src.db.chroma_connection import ChromaDBConnection
from src.db.neo4j_connection import Neo4jConnection
from src.services.graph_retrieval import GraphRetrievalService, GraphSearchResult
from src.services.vector_retrieval import VectorRetrievalService, VectorSearchResult, VectorSource
from src.utils.embeddings import EmbeddingClient
from src.utils.exception import AppException
from src.utils.llm import LLMClient
from tests.agent_fakes import config_for

QUERY_SENTINEL = "QUERY-SENTINEL-41c9"
USER_SENTINEL = "user-sentinel-8d2e"
USER_ID_SENTINEL = "userid-sentinel-19fa"


# --- vector_search adapter (spec 13 FR-7) ----------------------------------------------------------

def fake_vector_service(result: Any = None, *, raises: BaseException | None = None) -> MagicMock:
    service = MagicMock(spec=VectorRetrievalService)
    if raises is not None:
        service.search.side_effect = raises
    else:
        service.search.return_value = result
    return service


VECTOR_OK = VectorSearchResult("ok", "alpha\n\nbeta",
                               (VectorSource("a.pdf", 1, 2), VectorSource("b.pdf", 4, 4)), hits=3)


def test_ut_tool_v01_ok_result() -> None:
    tool = make_vector_search(lambda: fake_vector_service(VECTOR_OK))
    assert tool("q", username="u", user_id="u1") == {
        "source": "vector", "status": "ok",
        "items": [{"text": "alpha\n\nbeta", "metadata": {
            "sources": [{"filename": "a.pdf", "page_start": 1, "page_end": 2},
                        {"filename": "b.pdf", "page_start": 4, "page_end": 4}],
            "chunks": 3}}],
    }


def test_ut_tool_v02_empty_result() -> None:
    tool = make_vector_search(lambda: fake_vector_service(VectorSearchResult("empty", "")))
    assert tool("q", username="u", user_id="u1") == {"source": "vector", "status": "empty", "items": []}


@pytest.mark.parametrize("status", [503, 500])
def test_ut_tool_v03_app_exception_is_failed(status: int, caplog: pytest.LogCaptureFixture) -> None:
    tool = make_vector_search(lambda: fake_vector_service(raises=AppException("x", status)))
    with caplog.at_level(logging.WARNING):
        assert tool("q", username="u", user_id="u1") == {"source": "vector", "status": "failed", "items": []}
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert warnings == [f"vector_search failed: status={status}"]


def test_ut_tool_v04_other_exceptions_propagate() -> None:
    with pytest.raises(RuntimeError):
        make_vector_search(lambda: fake_vector_service(raises=RuntimeError("boom")))("q", username="u", user_id="u1")


def test_ut_tool_v05_arguments() -> None:
    service = fake_vector_service(VECTOR_OK)
    make_vector_search(lambda: service)("q?", username="alice", user_id="u1")
    service.search.assert_called_once_with("q?", user_id="u1")


def test_ut_tool_v06_interface() -> None:
    tool = make_vector_search(lambda: fake_vector_service(VECTOR_OK))
    with pytest.raises(TypeError):
        tool("q", "u", "id")  # keyword-only
    with pytest.raises(TypeError):
        tool("q", username="u")  # user_id is required


def test_ut_tool_v07_lazy_default_service() -> None:
    code = ("import os; os.environ.pop('OPENAI_API_KEY', None)\n"
            "import src.agents\n"
            "from src.agents import tools\n"
            "print(tools._default_vector_service.cache_info().currsize)\n"
            "print(tools._default_vector_service() is tools._default_vector_service())\n")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120,
                         cwd=Path(__file__).resolve().parents[2])
    assert out.returncode == 0, out.stderr[-2000:]
    assert out.stdout.split() == ["0", "True"]


def test_ut_tool_v08_chroma_off_with_the_real_default(monkeypatch: pytest.MonkeyPatch) -> None:
    ChromaDBConnection.close()
    used = []
    monkeypatch.setattr(EmbeddingClient, "embed", lambda *a, **k: used.append(1) or (_ for _ in ()).throw(
        AssertionError("embedder used")))
    assert vector_search("q", username="u", user_id="u1") == {"source": "vector", "status": "failed", "items": []}
    assert used == []


def test_ut_tool_v09_no_sensitive_logging(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        make_vector_search(lambda: fake_vector_service(VECTOR_OK))(
            QUERY_SENTINEL, username=USER_SENTINEL, user_id=USER_ID_SENTINEL)
        make_vector_search(lambda: fake_vector_service(raises=AppException("x", 503)))(
            QUERY_SENTINEL, username=USER_SENTINEL, user_id=USER_ID_SENTINEL)
    for secret in (QUERY_SENTINEL, USER_SENTINEL, USER_ID_SENTINEL):
        assert secret not in caplog.text


def test_ut_tool_v10_result_through_vector_agent() -> None:
    agent = VectorAgent(make_vector_search(lambda: fake_vector_service(VECTOR_OK)))
    result = agent({"messages": [], "question": "q"}, config_for("alice"))["vector_context"]
    assert result == make_vector_search(lambda: fake_vector_service(VECTOR_OK))(
        "q", username="alice", user_id="id-alice")


def test_ut_tool_g11_graph_search_accepts_user_id() -> None:
    service = fake_service(OK)
    assert make_graph_search(lambda: service)("q", username="u", user_id="id")["status"] == "ok"
    service.search.assert_called_once_with("q")


# --- graph_search adapter (spec 12 FR-11) ----------------------------------------------------------

def fake_service(result: Any = None, *, raises: BaseException | None = None) -> MagicMock:
    service = MagicMock(spec=GraphRetrievalService)
    if raises is not None:
        service.search.side_effect = raises
    else:
        service.search.return_value = result
    return service


OK = GraphSearchResult("ok", "3 deals", rows=3, labels=("Deal",), relationships=())


def test_ut_tool_g01_ok_result() -> None:
    tool = make_graph_search(lambda: fake_service(OK))
    assert tool("q", username="u", user_id="u1") == {
        "source": "graph", "status": "ok",
        "items": [{"text": "3 deals", "metadata": {"rows": 3, "truncated": False, "labels": ["Deal"],
                                                   "relationships": []}}],
    }


def test_ut_tool_g02_empty_result() -> None:
    result = make_graph_search(lambda: fake_service(GraphSearchResult("empty", "No records …")))("q", username="u", user_id="u1")
    assert result["status"] == "empty"
    assert [i["text"] for i in result["items"]] == ["No records …"]


@pytest.mark.parametrize("status", [400, 503, 500])
def test_ut_tool_g03_app_exception_is_failed(status: int, caplog: pytest.LogCaptureFixture) -> None:
    tool = make_graph_search(lambda: fake_service(raises=AppException("x", status)))
    with caplog.at_level(logging.WARNING):
        assert tool("q", username="u", user_id="u1") == {"source": "graph", "status": "failed", "items": []}
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert warnings == [f"graph_search failed: status={status}"]


def test_ut_tool_g04_other_exceptions_propagate() -> None:
    with pytest.raises(RuntimeError):
        make_graph_search(lambda: fake_service(raises=RuntimeError("boom")))("q", username="u", user_id="u1")


def test_ut_tool_g05_question_passed_unchanged() -> None:
    service = fake_service(OK)
    make_graph_search(lambda: service)("q?", username="u", user_id="u1")
    service.search.assert_called_once_with("q?")


def test_ut_tool_g06_interface() -> None:
    with pytest.raises(TypeError):
        graph_search("q", "u")  # username is keyword-only


def test_ut_tool_g07_lazy_default_service() -> None:
    # A fresh interpreter: importing the agents package must not build the service.
    code = ("import os; os.environ.pop('OPENAI_API_KEY', None)\n"
            "import src.agents\n"
            "from src.agents import tools\n"
            "print(tools._default_graph_service.cache_info().currsize)\n"
            "print(tools._default_graph_service() is tools._default_graph_service())\n")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120,
                         cwd=Path(__file__).resolve().parents[2])
    assert out.returncode == 0, out.stderr[-2000:]
    assert out.stdout.split() == ["0", "True"]


def test_ut_tool_g08_neo4j_off_with_the_real_default(monkeypatch: pytest.MonkeyPatch) -> None:
    Neo4jConnection.close()
    llm_used = []
    monkeypatch.setattr(LLMClient, "_get_client", lambda self: llm_used.append(1) or (_ for _ in ()).throw(
        AssertionError("LLM used")))
    assert graph_search("q", username="u", user_id="u1") == {"source": "graph", "status": "failed", "items": []}
    assert llm_used == []


def test_ut_tool_g09_no_sensitive_logging(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        make_graph_search(lambda: fake_service(OK))(QUERY_SENTINEL, username=USER_SENTINEL, user_id=USER_ID_SENTINEL)
        make_graph_search(lambda: fake_service(raises=AppException("x", 400)))(QUERY_SENTINEL, username=USER_SENTINEL, user_id=USER_ID_SENTINEL)
    assert QUERY_SENTINEL not in caplog.text and USER_SENTINEL not in caplog.text


def test_ut_tool_g10_result_through_graph_agent() -> None:
    agent = GraphAgent(make_graph_search(lambda: fake_service(OK)))
    state = {"messages": [], "question": "q"}
    result = agent(state, config_for("alice"))["graph_context"]
    assert result == make_graph_search(lambda: fake_service(OK))("q", username="alice", user_id="id-alice")
