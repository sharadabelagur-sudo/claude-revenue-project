"""Spec 11 §7.2: graph shape, routing, parallelism and memory (FR-7)."""

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from src.agents import workflow as workflow_module
from src.agents.prompts import NO_CONTEXT_ANSWER
from src.agents.registry import AGENT_REGISTRY, AgentSpec
from src.agents.retrieval_agent import RetrievalAgent
from src.agents.state import AgentState, RetrievalResult
from src.agents.workflow import RECURSION_LIMIT, get_chat_workflow, route_after_planner
from src.utils.llm import LLMUnavailableError
from tests.agent_fakes import FakeChatLLM, FakeTool, ask, config_for, item, make_workflow, route

NODES = {"planner", "vector_agent", "graph_agent", "direct_agent", "answer_synthesis"}


def contents(messages) -> list[tuple[type, str]]:
    return [(type(m), m.content) for m in messages]


# --- Shape ----------------------------------------------------------------------------------

def test_ut_wf_01_node_set() -> None:
    assert set(make_workflow().get_graph().nodes) >= NODES


def test_ut_wf_02_edges() -> None:
    edges = {(e.source, e.target, e.conditional) for e in make_workflow().get_graph().edges}
    assert ("__start__", "planner", False) in edges
    for node in ("vector_agent", "graph_agent", "direct_agent"):
        assert ("planner", node, True) in edges
        assert (node, "answer_synthesis", False) in edges
    assert ("answer_synthesis", "__end__", False) in edges


@pytest.mark.parametrize(("keys", "nodes"), [
    (["vector"], ["vector_agent"]),
    (["graph"], ["graph_agent"]),
    (["vector", "graph"], ["vector_agent", "graph_agent"]),
    (["direct"], ["direct_agent"]),
])
def test_ut_wf_03_route_after_planner(keys: list[str], nodes: list[str]) -> None:
    assert route_after_planner({"route": keys}) == nodes


@pytest.mark.parametrize("keys", [["web"], [], None])
def test_ut_wf_04_route_after_planner_unknown_key(keys) -> None:
    with pytest.raises(ValueError):
        route_after_planner({"route": keys})


# --- Routing --------------------------------------------------------------------------------

def test_ut_wf_05_direct_route() -> None:
    vector, graph = FakeTool("vector"), FakeTool("graph")
    llm = FakeChatLLM([route("direct")], ["Hello!"])
    result = ask(make_workflow(llm, vector, graph), "hi")
    assert result["answer"] == "Hello!"
    assert vector.calls == [] and graph.calls == []


def test_ut_wf_06_vector_only() -> None:
    vector, graph = FakeTool("vector", [item("v")]), FakeTool("graph")
    result = ask(make_workflow(FakeChatLLM([route("vector")]), vector, graph), "q")
    assert len(vector.calls) == 1 and graph.calls == []
    assert result["graph_context"] is None


def test_ut_wf_07_graph_only() -> None:
    vector, graph = FakeTool("vector"), FakeTool("graph", [item("g")])
    result = ask(make_workflow(FakeChatLLM([route("graph")]), vector, graph), "q")
    assert vector.calls == [] and len(graph.calls) == 1
    assert result["vector_context"] is None


def test_ut_wf_08_parallel_execution() -> None:
    barrier = threading.Barrier(2, timeout=2)  # a sequential run breaks it with BrokenBarrierError
    vector = FakeTool("vector", [item("v")], barrier=barrier)
    graph = FakeTool("graph", [item("g")], barrier=barrier)
    ask(make_workflow(FakeChatLLM([route("vector", "graph")]), vector, graph), "q")
    assert len(vector.calls) == 1 and len(graph.calls) == 1


def test_ut_wf_09_synthesis_runs_once_after_fan_in() -> None:
    llm = FakeChatLLM([route("vector", "graph")])
    result = ask(make_workflow(llm, FakeTool("vector", [item("v-fact")]), FakeTool("graph", [item("g-fact")])), "q")
    assert len(llm.chat_calls) == 1
    prompt = llm.chat_calls[0]["messages"][-1]["content"]
    assert "v-fact" in prompt and "g-fact" in prompt
    assert {"route", "vector_context", "graph_context", "answer"} <= result.keys()  # AC-5


def test_ut_wf_10_no_context_gives_no_context_answer() -> None:
    # Spec 12: the default graph_search fails before any LLM call while Neo4j is not connected.
    # Spec 13: the vector branch is a fake returning ``empty`` (deterministic, no Chroma state).
    from src.db.neo4j_connection import Neo4jConnection
    Neo4jConnection.close()
    llm = FakeChatLLM([route("vector", "graph")])
    result = ask(make_workflow(llm, FakeTool("vector", status="empty")), "q")
    assert result["answer"] == NO_CONTEXT_ANSWER
    assert len(llm.json_calls) == 1 and llm.chat_calls == []


# --- Memory ---------------------------------------------------------------------------------

def test_ut_wf_11_memory_across_turns() -> None:
    workflow = make_workflow(FakeChatLLM(chat_responses=["A1", "A2"]))
    ask(workflow, "Q1")
    result = ask(workflow, "Q2")
    assert contents(result["messages"]) == [(HumanMessage, "Q1"), (AIMessage, "A1"),
                                            (HumanMessage, "Q2"), (AIMessage, "A2")]


def test_ut_wf_12_history_reaches_the_llm() -> None:
    llm = FakeChatLLM(chat_responses=["A1", "A2"])
    workflow = make_workflow(llm)
    ask(workflow, "Q1")
    ask(workflow, "Q2")
    assert llm.chat_calls[1]["messages"][1:] == [
        {"role": "user", "content": "Q1"}, {"role": "assistant", "content": "A1"},
        {"role": "user", "content": "Q2"},
    ]
    assert "User: Q1" in llm.json_calls[1]["user"] and "Assistant: A1" in llm.json_calls[1]["user"]


def test_ut_wf_13_checkpoint_snapshot() -> None:
    workflow = make_workflow(FakeChatLLM(chat_responses=["A1"]))
    ask(workflow, "Q1")
    values = workflow.get_state(config_for("alice")).values
    assert contents(values["messages"]) == [(HumanMessage, "Q1"), (AIMessage, "A1")]
    assert values["answer"] == "A1"


def test_ut_wf_14_thread_isolation() -> None:
    workflow = make_workflow(FakeChatLLM(chat_responses=["to-alice", "to-bob"]))
    ask(workflow, "from-alice", "alice")
    ask(workflow, "from-bob", "bob")
    assert contents(workflow.get_state(config_for("alice")).values["messages"]) == [
        (HumanMessage, "from-alice"), (AIMessage, "to-alice")]
    assert contents(workflow.get_state(config_for("bob")).values["messages"]) == [
        (HumanMessage, "from-bob"), (AIMessage, "to-bob")]
    assert workflow.get_state(config_for("carol")).values == {}


def test_ut_wf_15_concurrent_different_users() -> None:
    class EchoLLM(FakeChatLLM):
        def complete_chat(self, messages, *, max_tokens, temperature=0.0):
            super().complete_chat(messages, max_tokens=max_tokens, temperature=temperature)
            return "answer-to-" + messages[-1]["content"]

    workflow = make_workflow(EchoLLM())
    users = [f"user{n}" for n in range(5)]
    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(lambda user: ask(workflow, f"q-{user}", user), users))
    for user in users:
        assert contents(workflow.get_state(config_for(user)).values["messages"]) == [
            (HumanMessage, f"q-{user}"), (AIMessage, f"answer-to-q-{user}")]


def test_ut_wf_16_no_stale_per_turn_state() -> None:
    llm = FakeChatLLM([route("vector"), route("direct")], ["from-context", "from-direct"])
    workflow = make_workflow(llm, FakeTool("vector", [item("v-fact")]))
    ask(workflow, "Q1")
    result = ask(workflow, "Q2")
    assert result["vector_context"] is None
    assert result["answer"] == "from-direct"
    # Turn 1: synthesis; turn 2: direct only (synthesis used the draft, no second call).
    assert len(llm.chat_calls) == 2
    assert "v-fact" not in llm.chat_calls[1]["messages"][0]["content"]


def test_ut_wf_17_retrieval_branch_failure_is_tolerated() -> None:
    llm = FakeChatLLM([route("vector", "graph")])
    result = ask(make_workflow(llm, FakeTool("vector", raises=RuntimeError("x")), FakeTool("graph", [item("g")])),
                 "q")
    assert result["vector_context"]["status"] == "failed"
    prompt = llm.chat_calls[0]["messages"][-1]["content"]
    assert "<graph_context>" in prompt and "<vector_context>" not in prompt


def test_ut_wf_18_planner_failure_propagates() -> None:
    workflow = make_workflow(FakeChatLLM([LLMUnavailableError("down")]))
    with pytest.raises(LLMUnavailableError):
        ask(workflow, "q")
    messages = workflow.get_state(config_for("alice")).values.get("messages", [])
    assert not any(isinstance(m, AIMessage) for m in messages)


# --- Modularity and compilation ---------------------------------------------------------------

class WebState(AgentState):
    web_context: RetrievalResult | None


class WebAgent(RetrievalAgent):
    source = "web"
    state_key = "web_context"
    tool_name = "web_search"


def test_ut_wf_19_modularity() -> None:
    web_tool = FakeTool("web", [item("web-fact")])
    web_spec = AgentSpec(route="web", node="web_agent", description="public web pages.",
                         state_key="web_context", factory=WebAgent, default_tool=web_tool)
    llm = FakeChatLLM([route("web")])
    workflow = make_workflow(llm, registry=(*AGENT_REGISTRY, web_spec), state_schema=WebState)
    result = ask(workflow, "q")
    assert web_tool.calls == [("q", "alice")]
    assert result["route"] == ["web"]
    assert "- web: public web pages." in llm.json_calls[0]["system"]
    assert "<web_context>" in llm.chat_calls[0]["messages"][-1]["content"]
    assert ("web_agent", "answer_synthesis") in {(e.source, e.target) for e in workflow.get_graph().edges}


def test_ut_wf_20_built_once_without_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    get_chat_workflow.cache_clear()  # conftest blocks openai.OpenAI: building must not create a client
    try:
        assert get_chat_workflow() is get_chat_workflow()
    finally:
        get_chat_workflow.cache_clear()


def test_ut_wf_21_recursion_limit() -> None:
    assert 4 <= RECURSION_LIMIT <= 10
    assert workflow_module.RECURSION_LIMIT == RECURSION_LIMIT


# --- Spec 12: graph_search inside the workflow ----------------------------------------------

def _graph_tool(result):
    from unittest.mock import MagicMock

    from src.agents.tools import make_graph_search
    service = MagicMock()
    service.search.return_value = result
    return make_graph_search(lambda: service)


def test_ut_wf_22_graph_answer_reaches_synthesis() -> None:
    from src.services.graph_retrieval import GraphSearchResult
    llm = FakeChatLLM([route("graph")], ["final"])
    result = ask(make_workflow(llm, graph=_graph_tool(GraphSearchResult("ok", "3 deals", rows=3))), "q")
    assert result["answer"] == "final"
    prompt = llm.chat_calls[0]["messages"][-1]["content"]
    assert "<graph_context>" in prompt and "[1] 3 deals" in prompt


def test_ut_wf_23_graph_empty_message_reaches_synthesis() -> None:
    from src.services.graph_retrieval import GRAPH_NO_RESULTS_TEMPLATE, GraphSearchResult
    message = GRAPH_NO_RESULTS_TEMPLATE.format(pattern="Deal")
    llm = FakeChatLLM([route("graph")], ["final"])
    result = ask(make_workflow(llm, graph=_graph_tool(GraphSearchResult("empty", message))), "q")
    assert result["answer"] == "final" != NO_CONTEXT_ANSWER
    assert len(llm.chat_calls) == 1
    assert message in llm.chat_calls[0]["messages"][-1]["content"]


# --- Spec 13: vector_search inside the workflow ---------------------------------------------

def _vector_tool(result):
    from unittest.mock import MagicMock

    from src.agents.tools import make_vector_search
    service = MagicMock()
    service.search.return_value = result
    return make_vector_search(lambda: service), service


def test_ut_wf_24_vector_context_reaches_synthesis() -> None:
    from src.services.vector_retrieval import VectorSearchResult, VectorSource
    tool, service = _vector_tool(VectorSearchResult("ok", "alpha", (VectorSource("a.pdf", 1, 1),), hits=1))
    llm = FakeChatLLM([route("vector")], ["final"])
    result = ask(make_workflow(llm, vector=tool), "q", "alice")
    assert result["answer"] == "final"
    prompt = llm.chat_calls[0]["messages"][-1]["content"]
    assert "<vector_context>" in prompt and "[1] alpha" in prompt and "a.pdf" in prompt
    service.search.assert_called_once_with("q", user_id="id-alice")


def test_ut_wf_25_vector_empty_gives_no_context_answer() -> None:
    from src.services.vector_retrieval import VectorSearchResult
    tool, _ = _vector_tool(VectorSearchResult("empty", ""))
    llm = FakeChatLLM([route("vector")])
    assert ask(make_workflow(llm, vector=tool), "q")["answer"] == NO_CONTEXT_ANSWER
    assert llm.chat_calls == []
