"""Spec 12 §7.2: knowledge-graph retrieval security (NFR-1): injection, data exposure, privacy."""

import json
import logging
import re
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from src.agents.prompts import NO_CONTEXT_ANSWER
from src.agents.tools import make_graph_search
from src.api import chat as chat_api
from src.main import app
from src.services.chat import ChatService
from src.services.graph_retrieval import GraphRetrievalService
from src.utils.auth import AuthUtils
from src.utils.exception import AppException
from src.utils.graph_query import parser_system_prompt
from src.utils.llm import LLMError
from tests.agent_fakes import FakeChatLLM, make_workflow, route
from tests.graph_query_fakes import (
    GOLDEN_CYPHER,
    SENTINEL_A,
    SENTINEL_Q,
    SENTINEL_V,
    FakeGraphRepository,
    dsl,
    flt,
    make_service,
    ret,
)


@pytest.fixture(autouse=True)
def _fresh_prompt_cache() -> Iterator[None]:
    parser_system_prompt.cache_clear()
    yield


def search_rejected(service: GraphRetrievalService) -> AppException:
    with pytest.raises(AppException) as info:
        service.search("q")
    assert info.value.status_code == 400
    return info.value


@pytest.mark.parametrize("value", ["' OR 1=1 //", "`) DETACH DELETE n //", "$limit"])
def test_sec_gq_01_injection_through_values(value: str) -> None:
    repo = FakeGraphRepository([{"c0": "x", "c1": 1, "c2": 1.0}])
    data = dsl(where=[flt("d", "name", "=", value), flt("l", "is_primary", "=", True)])
    make_service([json.dumps(data)], repo=repo).search("q")
    ((cypher, params),) = repo.calls
    assert cypher == GOLDEN_CYPHER.replace("n0.`status` = $p0", "n0.`name` = $p0")
    assert params["p0"] == value
    if value != "$limit":
        assert value not in cypher


def _with(path: tuple, value: str) -> dict:
    data = dsl()
    target = data
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    return data


@pytest.mark.parametrize("data", [
    _with(("match", "nodes", 0, "label"), "Deal`) DETACH DELETE (n"),
    _with(("match", "relationships", 0, "type"), "LOST_DUE_TO]->() DELETE x//"),
    _with(("return", 0, "property"), "name} RETURN 1//"),
    _with(("where", 0, "property"), "status` = 1 DETACH DELETE n //"),
])
def test_sec_gq_02_injection_through_identifiers(data: dict) -> None:
    repo = FakeGraphRepository()
    search_rejected(make_service([json.dumps(data)], repo=repo))
    assert repo.calls == []


@pytest.mark.parametrize("data", [
    _with(("match", "nodes", 0, "var"), "d) DELETE (d"),
    _with(("return", 0, "alias"), "x DELETE"),
])
def test_sec_gq_03_injection_through_vars_and_aliases(data: dict) -> None:
    repo = FakeGraphRepository()
    search_rejected(make_service([json.dumps(data)], repo=repo))
    assert repo.calls == []


@pytest.mark.parametrize("raw", ["MATCH (n) DETACH DELETE n", json.dumps({"cypher": "MATCH (n) DETACH DELETE n"})])
def test_sec_gq_04_llm_returns_cypher(raw: str) -> None:
    repo = FakeGraphRepository()
    search_rejected(make_service([raw], repo=repo))
    assert repo.calls == []


@pytest.mark.parametrize("prop", ["source_user_ids", "source_document_ids", "kg_created_at"])
def test_sec_gq_05_no_system_properties(prop: str) -> None:
    repo = FakeGraphRepository()
    search_rejected(make_service([json.dumps(dsl(return_=[ret("d", "x", prop)], order_by=[]))], repo=repo))
    assert repo.calls == []


def test_sec_gq_06_no_whole_nodes() -> None:
    search_rejected(make_service([json.dumps(dsl(return_=[ret("d", "deal")], order_by=[]))]))


def test_sec_gq_07_privacy_end_to_end(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    record = {"c0": f"{SENTINEL_V}-record", "c1": 1, "c2": 1.0}
    data = json.dumps(dsl(where=[flt("r", "name", "=", SENTINEL_V)]))
    services = [
        make_service([data], [SENTINEL_A], repo=FakeGraphRepository([record])),           # ok
        make_service([data], repo=FakeGraphRepository([])),                               # empty
        make_service([json.dumps(dsl(where=[flt("d", "revenue", "=", SENTINEL_V)]))]),    # 400
        make_service([data], [LLMError(SENTINEL_A)], repo=FakeGraphRepository([record])),  # answer LLM 500
    ]
    chat_llm = FakeChatLLM([route("graph")] * len(services), default_answer="final")
    queue = list(services)
    workflow = make_workflow(chat_llm, graph=make_graph_search(lambda: queue[0]))
    monkeypatch.setattr(chat_api, "_service", ChatService(workflow=workflow))
    token = AuthUtils.create_access_token("id-alice", "alice")
    client = TestClient(app, follow_redirects=False)
    bodies = []
    with caplog.at_level(logging.DEBUG):
        for _ in services:
            response = client.post("/api/chat", json={"question": SENTINEL_Q},
                                   headers={"Authorization": f"Bearer {token}"})
            assert response.status_code == 200
            bodies.append(response.text)
            queue.pop(0)
    assert "Graph search" in caplog.text
    for sentinel in (SENTINEL_Q, SENTINEL_V, SENTINEL_A, token):
        assert sentinel not in caplog.text
    # ok / empty reach synthesis; failed turns get NO_CONTEXT_ANSWER. No internals in any body.
    assert [json.loads(b)["answer"] for b in bodies] == ["final", "final", NO_CONTEXT_ANSWER, NO_CONTEXT_ANSWER]
    assert not re.search(r"Error|Traceback", "".join(bodies))
