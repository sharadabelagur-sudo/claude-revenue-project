"""End-to-end tests for ``POST /api/chat`` (spec 11 §7.3).

Real app and lifespan via the e2e ``client`` fixture; the router, auth, service, graph and checkpointer are
real. Only the LLM is fake (``FakeChatLLM``). Skipped if MongoDB cannot be reached.
"""

import uuid
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from src.agents.prompts import NO_CONTEXT_ANSWER
from src.agents.tools import make_graph_search, make_vector_search
from src.api import chat as chat_api
from src.repository.chunking import ChildChunkVectorRepository, ChunkingRepository
from src.services.graph_retrieval import GraphSearchResult
from src.services.vector_retrieval import VectorRetrievalService
from src.utils.exception import AppException
from src.db.chroma_connection import ChromaDBConnection
from src.db.mongo_connection import MongoDBConnection
from src.db.neo4j_connection import Neo4jConnection
from src.utils.auth import AuthUtils
from src.utils.embeddings import EmbeddingClient, EmbeddingUnavailableError
from src.utils.llm import LLMUnavailableError
from tests.agent_fakes import FakeChatLLM, FakeTool, make_workflow, route
from tests.chunking_fakes import FakeEmbeddingClient, fake_vector
from tests.e2e.test_signup_api import _mongo_available

pytestmark = pytest.mark.skipif(not _mongo_available(), reason="MongoDB test instance not reachable")

URL = "/api/chat"


def headers_for(username: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {AuthUtils.create_access_token('id-' + username, username)}"}


@pytest.fixture
def chat_llm(monkeypatch: pytest.MonkeyPatch) -> FakeChatLLM:
    """A fresh workflow (and MemorySaver) with a fake LLM behind the real service."""
    llm = FakeChatLLM()
    monkeypatch.setattr(chat_api._service, "_workflow", make_workflow(llm))
    return llm


def post(client: TestClient, question: Any, username: str = "alice") -> Any:
    return client.post(URL, json={"question": question}, headers=headers_for(username))


def test_e2e_chat_01_direct_question(client: TestClient, chat_llm: FakeChatLLM) -> None:
    chat_llm.chat_responses = ["Hello there!"]
    response = post(client, "hello")
    assert response.status_code == 200
    assert response.json() == {"success": True, "answer": "Hello there!"}


def install_graph(monkeypatch: pytest.MonkeyPatch, llm: FakeChatLLM, service: Any) -> None:
    """Spec 12: a workflow whose graph tool is ``make_graph_search`` over ``service`` (deterministic)."""
    monkeypatch.setattr(chat_api._service, "_workflow",
                        make_workflow(llm, graph=make_graph_search(lambda: service)))


def failing_graph_service(status: int = 503) -> MagicMock:
    service = MagicMock()
    service.search.side_effect = AppException("graph unavailable", status)
    return service


def test_e2e_chat_02_retrieval_question_with_placeholders(client: TestClient, chat_llm: FakeChatLLM,
                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    # Spec 13: both tools injected, so the test does not depend on Chroma or Neo4j state.
    monkeypatch.setattr(chat_api._service, "_workflow", make_workflow(
        chat_llm, vector=FakeTool("vector", status="empty"),
        graph=make_graph_search(lambda: failing_graph_service())))
    chat_llm.json_responses = [route("vector", "graph")]
    response = post(client, "Which deals did we lose?")
    assert response.status_code == 200
    assert response.json()["answer"] == NO_CONTEXT_ANSWER
    assert chat_llm.chat_calls == []


def test_e2e_chat_03_memory_over_http(client: TestClient, chat_llm: FakeChatLLM) -> None:
    chat_llm.chat_responses = ["first-answer", "second-answer"]
    assert post(client, "first-question").status_code == 200
    assert post(client, "second-question").json()["answer"] == "second-answer"
    planner_user = chat_llm.json_calls[1]["user"]
    assert "User: first-question" in planner_user and "Assistant: first-answer" in planner_user
    direct = [m["content"] for m in chat_llm.chat_calls[1]["messages"]]
    assert direct[1:] == ["first-question", "first-answer", "second-question"]


def test_e2e_chat_04_user_isolation(client: TestClient, chat_llm: FakeChatLLM) -> None:
    chat_llm.chat_responses = ["alice-answer", "bob-answer"]
    post(client, "alice-question", "alice")
    post(client, "bob-question", "bob")
    bob_calls = str(chat_llm.json_calls[1]) + str(chat_llm.chat_calls[1])
    assert "alice-question" not in bob_calls and "alice-answer" not in bob_calls


def test_e2e_chat_05_errors(client: TestClient, chat_llm: FakeChatLLM) -> None:
    # 401
    response = client.post(URL, json={"question": "hi"})
    assert response.status_code == 401 and response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json()["error"] == "Authentication required."
    # 422
    for body in ({}, {"question": ""}, {"question": "   "}, {"question": 123}, {"question": "a" * 2001},
                 {"question": "hi", "extra": 1}):
        assert client.post(URL, json=body, headers=headers_for("alice")).status_code == 422
    assert chat_llm.json_calls == []  # neither 401 nor 422 reached the workflow
    # 500
    chat_llm.json_responses = [LLMUnavailableError("down")]
    response = post(client, "hi")
    assert response.status_code == 500
    assert response.json() == {"success": False, "error": "Chat workflow failed", "message": "Chat workflow failed"}


def test_e2e_chat_06_no_external_calls(client: TestClient, chat_llm: FakeChatLLM,
                                       monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("chat request touched an external store")

    monkeypatch.setattr(ChromaDBConnection, "get_collection", boom)
    monkeypatch.setattr(Neo4jConnection, "get_driver", boom)
    monkeypatch.setattr(EmbeddingClient, "embed", boom)
    monkeypatch.setattr(MongoDBConnection, "get_collection", boom)
    # Spec 13: the real tools now do I/O, so the workflow gets fake tools; the chat path itself must not.
    monkeypatch.setattr(chat_api._service, "_workflow", make_workflow(
        chat_llm, vector=FakeTool("vector", status="empty"), graph=FakeTool("graph", status="empty")))
    chat_llm.json_responses = [route("vector", "graph"), route("direct")]
    assert post(client, "retrieval question").status_code == 200
    assert post(client, "hello").status_code == 200


def test_e2e_chat_07_graph_answer_over_http(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    llm = FakeChatLLM([route("graph")], ["The answer."])
    service = MagicMock()
    service.search.return_value = GraphSearchResult("ok", "GRAPH-ANSWER-3-deals", rows=3, labels=("Deal",))
    install_graph(monkeypatch, llm, service)
    response = post(client, "How many deals did we lose?")
    assert response.status_code == 200 and response.json()["answer"] == "The answer."
    service.search.assert_called_once_with("How many deals did we lose?")
    prompt = llm.chat_calls[0]["messages"][-1]["content"]
    assert "<graph_context>" in prompt and "GRAPH-ANSWER-3-deals" in prompt


def test_e2e_chat_08_kg_failure_does_not_fail_chat(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    llm = FakeChatLLM([route("graph")])
    install_graph(monkeypatch, llm, failing_graph_service(400))
    response = post(client, "Which deals did we lose?")
    assert response.status_code == 200
    assert response.json()["answer"] == NO_CONTEXT_ANSWER


# --- Spec 13: vector retrieval over HTTP ---------------------------------------------------------

def seed_document(user_id: str, parents: list[str], children: list[list[str]]) -> list[str]:
    """Store parents in MongoDB and their children (with ``fake_vector`` embeddings) in Chroma."""
    document_id = f"doc-{uuid.uuid4().hex}"
    docs = [{"user_id": user_id, "document_id": document_id, "batch_id": "b", "filename": f"{user_id}.pdf",
             "chunk_index": i, "text": text, "page_start": i + 1, "page_end": i + 1}
            for i, text in enumerate(parents)]
    parent_ids = ChunkingRepository().insert_many(docs)
    for parent_id, texts in zip(parent_ids, children, strict=True):
        ChildChunkVectorRepository().add(
            [f"{parent_id}:{i}" for i in range(len(texts))], [fake_vector(t) for t in texts], texts,
            [{"parent_id": parent_id, "user_id": user_id, "batch_id": "b"} for _ in texts])
    return parent_ids


def install_vector(monkeypatch: pytest.MonkeyPatch, llm: FakeChatLLM, embedder: Any = None) -> None:
    service = VectorRetrievalService(embedder=embedder or FakeEmbeddingClient())
    graph = FakeTool("graph", status="empty")
    monkeypatch.setattr(chat_api._service, "_workflow",
                        make_workflow(llm, vector=make_vector_search(lambda: service), graph=graph))


def test_e2e_chat_09_vector_answer_over_http(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    question = "what is the renewal term of the contract"
    seed_document("id-alice", ["PARENT-ONE renewal is 24 months.", "PARENT-TWO pricing appendix."],
                  [[question, "other child"], ["pricing child"]])
    llm = FakeChatLLM([route("vector")], ["The answer."])
    install_vector(monkeypatch, llm)
    response = post(client, question, "alice")
    assert response.status_code == 200 and response.json()["answer"] == "The answer."
    prompt = llm.chat_calls[0]["messages"][-1]["content"]
    assert "<vector_context>" in prompt
    context = prompt[prompt.index("<vector_context>"):prompt.index("</vector_context>")]
    assert context.index("PARENT-ONE") < context.index("PARENT-TWO")  # best-ranked parent first


def test_e2e_chat_10_isolation_over_http(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    question = "what does the alice contract say"
    seed_document("id-alice", ["ALICE-SECRET-TEXT"], [[question]])
    llm = FakeChatLLM([route("vector")])
    install_vector(monkeypatch, llm)
    response = post(client, question, "bob")
    assert response.status_code == 200 and response.json()["answer"] == NO_CONTEXT_ANSWER
    assert "ALICE-SECRET-TEXT" not in str(llm.chat_calls)


def test_e2e_chat_11_vector_failure_does_not_fail_chat(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    seed_document("id-alice", ["some text"], [["child"]])
    embedder = FakeEmbeddingClient()
    embedder.error = EmbeddingUnavailableError("down")
    llm = FakeChatLLM([route("vector")])
    install_vector(monkeypatch, llm, embedder)
    response = post(client, "question", "alice")
    assert response.status_code == 200 and response.json()["answer"] == NO_CONTEXT_ANSWER
