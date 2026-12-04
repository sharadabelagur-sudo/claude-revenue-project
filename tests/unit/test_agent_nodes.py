"""Spec 11 §7.2: vector, graph, direct and synthesis nodes (FR-6)."""

import logging

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from src.agents.direct_agent import DirectResponseAgent
from src.agents.graph_agent import GraphAgent
from src.agents.messages import ANSWER_MAX_TOKENS, CHAT_HISTORY_MAX_MESSAGES
from src.agents.prompts import DIRECT_SYSTEM_PROMPT, NO_CONTEXT_ANSWER, SYNTHESIS_SYSTEM_PROMPT
from src.agents.synthesis_agent import AnswerSynthesisAgent
from src.agents.vector_agent import VectorAgent
from src.utils.llm import LLMError, LLMUnavailableError
from tests.agent_fakes import FakeChatLLM, FakeTool, config_for, item

QUESTION = "Which deals did we lose?"


def state(**values) -> dict:
    return {"messages": [HumanMessage(QUESTION)], "question": QUESTION, **values}


def context(source: str, *texts: str, status: str = "ok") -> dict:
    return {"source": source, "status": status, "items": [item(text) for text in texts]}


# --- Vector / Graph -------------------------------------------------------------------------

@pytest.mark.parametrize(("agent_cls", "source", "key"), [
    (VectorAgent, "vector", "vector_context"),   # UT-NODE-01
    (GraphAgent, "graph", "graph_context"),      # UT-NODE-02
])
def test_ut_node_01_02_retrieval_calls_tool(agent_cls, source: str, key: str) -> None:
    tool = FakeTool(source, [item("fact", page=1)])
    result = agent_cls(tool)(state(), config_for("alice", "id-1"))
    assert tool.calls == [(QUESTION, "alice")]
    assert tool.user_ids == ["id-1"]  # spec 13 FR-8.3
    assert result == {key: {"source": source, "status": "ok", "items": [item("fact", page=1)]}}


@pytest.mark.parametrize("configurable", [{"thread_id": "alice"}, {"thread_id": "alice", "user_id": ""}])
def test_ut_node_14b_missing_user_id(configurable: dict) -> None:
    tool = FakeTool("vector")
    with pytest.raises(ValueError):
        VectorAgent(tool)(state(), {"configurable": configurable})
    assert tool.calls == []


def test_ut_node_03_default_tools() -> None:
    from src.db.chroma_connection import ChromaDBConnection
    from src.db.neo4j_connection import Neo4jConnection
    ChromaDBConnection.close()
    Neo4jConnection.close()
    # Spec 13: the real vector_search; with Chroma not connected it fails before any OpenAI call.
    assert VectorAgent()(state(), config_for("alice"))["vector_context"] == {
        "source": "vector", "status": "failed", "items": []}
    # Spec 12: the real graph_search; with Neo4j not connected it fails before any LLM call.
    assert GraphAgent()(state(), config_for("alice"))["graph_context"] == {
        "source": "graph", "status": "failed", "items": []}


def test_ut_node_04_tool_raises(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.ERROR):
        result = VectorAgent(FakeTool("vector", raises=RuntimeError("secret")))(state(), config_for("alice"))
    assert result == {"vector_context": {"source": "vector", "status": "failed", "items": []}}
    assert "RuntimeError" in caplog.text and "secret" not in caplog.text


@pytest.mark.parametrize("bad", [
    {"items": []},
    {"source": "graph", "status": "ok", "items": []},
    {"source": "vector", "status": "weird", "items": []},
    {"source": "vector", "status": "ok", "items": "nope"},
    {"source": "vector", "status": "ok", "items": [{"metadata": {}}]},
    "not a dict",
])
def test_ut_node_05_malformed_result_is_failed(bad) -> None:
    result = VectorAgent(FakeTool("vector", result=bad))(state(), config_for("alice"))
    assert result == {"vector_context": {"source": "vector", "status": "failed", "items": []}}


# --- Direct ---------------------------------------------------------------------------------

def test_ut_node_06_direct_agent() -> None:
    llm = FakeChatLLM(chat_responses=["  Hello \n"])
    assert DirectResponseAgent(llm)(state()) == {"draft_answer": "Hello"}
    assert len(llm.chat_calls) == 1
    call = llm.chat_calls[0]
    assert call["messages"][0] == {"role": "system", "content": DIRECT_SYSTEM_PROMPT}
    assert call["messages"][-1] == {"role": "user", "content": QUESTION}
    assert call["max_tokens"] == ANSWER_MAX_TOKENS


def test_ut_node_07_direct_history_cap() -> None:
    earlier = [HumanMessage(f"h{n}") if n % 2 == 0 else AIMessage(f"a{n}") for n in range(30)]
    llm = FakeChatLLM()
    DirectResponseAgent(llm)({"messages": [*earlier, HumanMessage(QUESTION)], "question": QUESTION})
    sent = [m for m in llm.chat_calls[0]["messages"] if m["role"] != "system"]
    assert len(sent) == CHAT_HISTORY_MAX_MESSAGES
    assert sent[-1]["content"] == QUESTION


def test_ut_node_08_direct_llm_error_propagates() -> None:
    with pytest.raises(LLMUnavailableError):
        DirectResponseAgent(FakeChatLLM(chat_responses=[LLMUnavailableError("down")]))(state())


# --- Synthesis ------------------------------------------------------------------------------

def test_ut_node_09_synthesis_direct_route() -> None:
    llm = FakeChatLLM()
    result = AnswerSynthesisAgent(llm)(state(route=["direct"], draft_answer="Hi"))
    assert result["answer"] == "Hi"
    assert [(type(m), m.content) for m in result["messages"]] == [(AIMessage, "Hi")]
    assert not llm.chat_calls and not llm.json_calls


@pytest.mark.parametrize(("vector", "graph"), [
    (context("vector", status="not_implemented"), context("graph", status="not_implemented")),  # UT-NODE-10
    (context("vector", status="empty"), context("graph", status="failed")),                    # UT-NODE-11
])
def test_ut_node_10_11_synthesis_no_context(vector: dict, graph: dict) -> None:
    llm = FakeChatLLM()
    result = AnswerSynthesisAgent(llm)(state(route=["vector", "graph"], vector_context=vector, graph_context=graph))
    assert result["answer"] == NO_CONTEXT_ANSWER
    assert not llm.chat_calls


def test_ut_node_12_synthesis_with_vector_context() -> None:
    llm = FakeChatLLM(chat_responses=["  The answer. "])
    result = AnswerSynthesisAgent(llm)(state(route=["vector"], vector_context=context("vector", "alpha", "beta"),
                                             graph_context=None))
    assert result["answer"] == "The answer."
    assert len(llm.chat_calls) == 1
    messages = llm.chat_calls[0]["messages"]
    assert messages[0] == {"role": "system", "content": SYNTHESIS_SYSTEM_PROMPT}
    last = messages[-1]
    assert last["role"] == "user"
    assert QUESTION in last["content"]
    assert "<vector_context>" in last["content"] and "</vector_context>" in last["content"]
    assert "[1] alpha" in last["content"] and "[2] beta" in last["content"]
    assert "<graph_context>" not in last["content"]


def test_ut_node_13_synthesis_both_contexts_vector_first() -> None:
    llm = FakeChatLLM()
    AnswerSynthesisAgent(llm)(state(route=["vector", "graph"], vector_context=context("vector", "v-fact"),
                                    graph_context=context("graph", "g-fact")))
    prompt = llm.chat_calls[0]["messages"][-1]["content"]
    assert prompt.index("<vector_context>") < prompt.index("<graph_context>")
    assert "v-fact" in prompt and "g-fact" in prompt


def test_ut_node_14_synthesis_appends_one_ai_message() -> None:
    result = AnswerSynthesisAgent(FakeChatLLM())(state(route=["vector"], vector_context=context("vector", "x")))
    assert len(result["messages"]) == 1
    assert isinstance(result["messages"][0], AIMessage)
    assert result["messages"][0].content == result["answer"]


def test_ut_node_15_synthesis_blank_answer() -> None:
    with pytest.raises(ValueError):
        AnswerSynthesisAgent(FakeChatLLM(chat_responses=["   "]))(
            state(route=["vector"], vector_context=context("vector", "x")))


@pytest.mark.parametrize("draft", ["", "   ", None])
def test_ut_node_16_synthesis_blank_draft(draft) -> None:
    with pytest.raises(ValueError):
        AnswerSynthesisAgent(FakeChatLLM())(state(route=["direct"], draft_answer=draft))


@pytest.mark.parametrize("error", [LLMError("bad"), LLMUnavailableError("down")])
def test_ut_node_17_synthesis_llm_error_propagates(error: Exception) -> None:
    with pytest.raises(type(error)):
        AnswerSynthesisAgent(FakeChatLLM(chat_responses=[error]))(
            state(route=["graph"], graph_context=context("graph", "x")))
