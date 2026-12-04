"""Spec 12 §7.2: ``GraphRetrievalService`` (FR-2, FR-10). No OpenAI, no Neo4j."""

import json
import logging
from collections.abc import Iterator

import pytest
from neo4j.exceptions import ClientError

from src.repository.knowledge_graph import GraphUnavailableError, KnowledgeGraphRepository
from src.services import graph_retrieval
from src.services.graph_retrieval import (
    GRAPH_UNSUPPORTED_MESSAGE,
    MSG_GRAPH_LLM_UNAVAILABLE,
    MSG_GRAPH_QUERY_INVALID,
    MSG_GRAPH_SEARCH_FAILED,
    MSG_GRAPH_UNAVAILABLE,
    GraphRetrievalService,
    GraphSearchResult,
)
from src.utils import ontology
from src.utils.exception import AppException
from src.utils.graph_query import (
    GRAPH_ANSWER_MAX_TOKENS,
    GRAPH_ANSWER_SYSTEM_PROMPT,
    GRAPH_PARSER_MAX_TOKENS,
    MAX_RESULT_CHARS,
    parser_system_prompt,
)
from src.utils.llm import LLMClient, LLMError, LLMUnavailableError
from src.utils.ontology import OntologyError, load_ontology_context, load_ontology_schema
from tests.graph_query_fakes import (
    GOLDEN_CYPHER,
    GOLDEN_PARAMS,
    SENTINEL_A,
    SENTINEL_Q,
    SENTINEL_V,
    FakeGraphRepository,
    dsl,
    dsl_json,
    flt,
    make_service,
    query,
    rel,
)

QUESTION = "Why do we lose deals?"
ROWS = [{"c0": "Price", "c1": 3, "c2": 300.0}, {"c0": "Timing", "c1": 1, "c2": 50.0}]


@pytest.fixture(autouse=True)
def _fresh_prompt_cache() -> Iterator[None]:
    parser_system_prompt.cache_clear()
    yield
    parser_system_prompt.cache_clear()


def raises(service: GraphRetrievalService, status: int, message: str | None = None) -> AppException:
    with pytest.raises(AppException) as info:
        service.search(QUESTION)
    assert info.value.status_code == status
    if message is not None:
        assert info.value.message == message
    return info.value


def test_ut_gsvc_01_happy_path() -> None:
    service = make_service(chat_responses=["  Two reasons. \n"], repo=FakeGraphRepository(ROWS))
    assert service.search(QUESTION) == GraphSearchResult(
        status="ok", answer="Two reasons.", rows=2, truncated=False, labels=("Deal", "LossReason"),
        relationships=("LOST_DUE_TO",))


def test_ut_gsvc_02_parser_prompt() -> None:
    service = make_service(repo=FakeGraphRepository(ROWS))
    service.search(QUESTION)
    (call,) = service._llm.json_calls
    assert load_ontology_context() in call["system"]
    assert load_ontology_schema().prompt_appendix() in call["system"]
    assert call["user"] == f"Question: {QUESTION}"
    assert call["max_tokens"] == GRAPH_PARSER_MAX_TOKENS


def test_ut_gsvc_03_prompt_built_once(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []
    monkeypatch.setattr(ontology, "load_ontology_context", lambda: calls.append(1) or "CTX")
    service = make_service(repo=FakeGraphRepository(ROWS))
    service.search(QUESTION)
    service.search(QUESTION)
    assert len(calls) == 1
    assert parser_system_prompt() is parser_system_prompt()


def test_ut_gsvc_04_compiled_query_executed() -> None:
    repo = FakeGraphRepository(ROWS)
    make_service(repo=repo).search(QUESTION)
    assert repo.calls == [(GOLDEN_CYPHER, GOLDEN_PARAMS)]


def test_ut_gsvc_05_answer_prompt() -> None:
    service = make_service(repo=FakeGraphRepository(ROWS))
    service.search(QUESTION)
    (call,) = service._llm.chat_calls
    system, user = call["messages"]
    assert system == {"role": "system", "content": GRAPH_ANSWER_SYSTEM_PROMPT}
    assert user["role"] == "user"
    assert user["content"].startswith(f"Question: {QUESTION}\n\n<graph_results rows=2 truncated=false>\n")
    assert '{"reason": "Price", "lost_deals": 3, "lost_value": 300.0}' in user["content"]
    assert '{"reason": "Timing", "lost_deals": 1, "lost_value": 50.0}' in user["content"]
    assert call["max_tokens"] == GRAPH_ANSWER_MAX_TOKENS


def test_ut_gsvc_06_neo4j_not_available() -> None:
    service = make_service(repo=FakeGraphRepository(available=False))
    raises(service, 503, MSG_GRAPH_UNAVAILABLE)
    assert service._llm.json_calls == [] and service._llm.chat_calls == []


def test_ut_gsvc_07_unsupported() -> None:
    repo = FakeGraphRepository(ROWS)
    service = make_service(['{"unsupported": true}'], repo=repo)
    assert service.search(QUESTION) == GraphSearchResult("empty", GRAPH_UNSUPPORTED_MESSAGE)
    assert repo.calls == [] and service._llm.chat_calls == []


def test_ut_gsvc_08_malformed_dsl() -> None:
    repo = FakeGraphRepository(ROWS)
    raises(make_service(["MATCH (n) RETURN n"], repo=repo), 400, MSG_GRAPH_QUERY_INVALID)
    assert repo.calls == []


def _unknown_label() -> dict:
    data = dsl()
    data["match"]["nodes"][0]["label"] = "Customer"
    return data


def _unknown_rel() -> dict:
    data = dsl()
    data["match"]["relationships"][0]["type"] = "SOLD_TO"
    return data


@pytest.mark.parametrize("data", [_unknown_label(), dsl(where=[flt("d", "revenue", "=", 1)]), _unknown_rel()])
def test_ut_gsvc_09_unknown_terms(data: dict) -> None:
    repo = FakeGraphRepository(ROWS)
    raises(make_service([json.dumps(data)], repo=repo), 400, MSG_GRAPH_QUERY_INVALID)
    assert repo.calls == []


def test_ut_gsvc_10_disconnected_pattern() -> None:
    data = query([("d", "Deal"), ("r", "LossReason"), ("a", "Account")], [rel("d", "LOST_DUE_TO", "r")])
    raises(make_service([json.dumps(data)]), 400, MSG_GRAPH_QUERY_INVALID)


def test_ut_gsvc_11_empty_result() -> None:
    service = make_service(repo=FakeGraphRepository([]))
    result = service.search(QUESTION)
    assert result.status == "empty"
    assert result.answer.startswith("No records in the knowledge graph match this question")
    for part in ("Deal", "LOST_DUE_TO", "LossReason", "2 filters"):
        assert part in result.answer
    assert "Lost" not in result.answer.replace("LossReason", "").replace("LOST_DUE_TO", "")
    assert service._llm.chat_calls == []


def test_ut_gsvc_12_neo4j_unavailable_during_the_query() -> None:
    raises(make_service(repo=FakeGraphRepository(raises=GraphUnavailableError("x"))), 503, MSG_GRAPH_UNAVAILABLE)


def test_ut_gsvc_13_neo4j_other_error() -> None:
    err = raises(make_service(repo=FakeGraphRepository(raises=ClientError("secret"))), 500, MSG_GRAPH_SEARCH_FAILED)
    assert "secret" not in err.message


def test_ut_gsvc_14_truncated_rows() -> None:
    records = [{"c0": "r" * 50, "c1": i, "c2": float(i)} for i in range(500)]
    service = make_service(repo=FakeGraphRepository(records))
    result = service.search(QUESTION)
    assert result.truncated is True and 0 < result.rows < 500
    user = service._llm.chat_calls[0]["messages"][1]["content"]
    assert "truncated=true>" in user
    block = user.split(">\n", 1)[1].rsplit("\n</graph_results>", 1)[0]
    assert len(block) <= MAX_RESULT_CHARS


@pytest.mark.parametrize(("error", "status", "message"), [
    (LLMUnavailableError("down"), 503, MSG_GRAPH_LLM_UNAVAILABLE),   # UT-GSVC-15
    (LLMError("bad"), 500, MSG_GRAPH_SEARCH_FAILED),                 # UT-GSVC-16
])
def test_ut_gsvc_15_16_parser_llm_errors(error: Exception, status: int, message: str) -> None:
    repo = FakeGraphRepository(ROWS)
    raises(make_service([error], repo=repo), status, message)
    assert repo.calls == []


@pytest.mark.parametrize(("error", "status"), [(LLMUnavailableError("down"), 503), (LLMError("bad"), 500)])
def test_ut_gsvc_17_answer_llm_errors(error: Exception, status: int) -> None:
    raises(make_service(chat_responses=[error], repo=FakeGraphRepository(ROWS)), status)


def test_ut_gsvc_18_blank_answer() -> None:
    raises(make_service(chat_responses=["   "], repo=FakeGraphRepository(ROWS)), 500, MSG_GRAPH_SEARCH_FAILED)


def test_ut_gsvc_19_no_rewrapping() -> None:
    original = AppException("x", 418)
    assert raises(make_service(repo=FakeGraphRepository(raises=original)), 418) is original


def test_ut_gsvc_20_ontology_load_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken() -> str:
        raise OntologyError("broken")

    monkeypatch.setattr(ontology, "load_ontology_context", broken)
    service = make_service(repo=FakeGraphRepository(ROWS))
    raises(service, 500, MSG_GRAPH_SEARCH_FAILED)
    assert service._llm.json_calls == []


def test_ut_gsvc_21_enum_canonicalised_before_execution() -> None:
    repo = FakeGraphRepository(ROWS)
    make_service([dsl_json(where=[flt("d", "status", "=", "lost")])], repo=repo).search(QUESTION)
    assert repo.calls[0][1]["p0"] == "Lost"


def test_ut_gsvc_22_model_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_CHAT_MODEL", "x-model")
    service = GraphRetrievalService()  # conftest blocks openai.OpenAI: construction must not create one
    assert service._llm.model == "x-model"


def test_ut_gsvc_23_default_dependencies() -> None:
    service = GraphRetrievalService()
    assert isinstance(service._repo, KnowledgeGraphRepository) and isinstance(service._llm, LLMClient)
    assert service._llm._client is None


def _sentinel_dsl() -> str:
    return dsl_json(where=[flt("d", "name", "=", SENTINEL_V)])


def test_ut_gsvc_24_success_log(caplog: pytest.LogCaptureFixture) -> None:
    records = [{"c0": SENTINEL_V + "-record", "c1": 1, "c2": 2.0}, {"c0": "Other", "c1": 2, "c2": 1.0}]
    service = make_service([_sentinel_dsl()], [SENTINEL_A], repo=FakeGraphRepository(records))
    with caplog.at_level(logging.DEBUG):
        service.search(SENTINEL_Q)
    infos = [r.getMessage() for r in caplog.records if r.levelno == logging.INFO and "Graph search:" in r.getMessage()]
    assert len(infos) == 1 and infos[0].startswith("Graph search: status=ok rows=2 ")
    for sentinel in (SENTINEL_Q, SENTINEL_V, SENTINEL_A, "Other"):
        assert sentinel not in caplog.text


@pytest.mark.parametrize(("responses", "repo", "status"), [
    ([dsl_json(where=[flt("d", "revenue", "=", SENTINEL_V)])], FakeGraphRepository(), 400),
    ([f'{{"cypher": "{SENTINEL_V}"}}'], FakeGraphRepository(), 400),
    ([_sentinel_dsl()], FakeGraphRepository(raises=GraphUnavailableError(SENTINEL_V)), 503),
    ([_sentinel_dsl()], FakeGraphRepository(raises=ClientError(SENTINEL_V)), 500),
    ([LLMError(SENTINEL_V)], FakeGraphRepository(), 500),
])
def test_ut_gsvc_25_failure_logs(responses: list, repo: FakeGraphRepository, status: int,
                                 caplog: pytest.LogCaptureFixture) -> None:
    service = make_service(responses, repo=repo)
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(AppException) as info:
            service.search(SENTINEL_Q)
    assert info.value.status_code == status
    assert "step=" in caplog.text and "error=" in caplog.text
    for sentinel in (SENTINEL_Q, SENTINEL_V):
        assert sentinel not in caplog.text and sentinel not in info.value.message


def _imported_modules(path: str) -> set[str]:
    import ast
    tree = ast.parse(open(path, encoding="utf-8").read())
    modules = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    return modules


def test_ut_gsvc_26_import_rules() -> None:
    """FR-1: the service never imports ``src.agents``; the pure package does no I/O imports."""
    from pathlib import Path

    import src.utils.graph_query as package
    assert not any(m.startswith("src.agents") for m in _imported_modules(graph_retrieval.__file__))
    forbidden = ("openai", "neo4j", "fastapi", "src.agents", "src.services", "src.repository", "src.db")
    for path in Path(package.__file__).parent.glob("*.py"):
        assert not any(m == f or m.startswith(f + ".") for m in _imported_modules(str(path)) for f in forbidden), path
