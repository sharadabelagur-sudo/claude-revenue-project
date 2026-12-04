"""Spec 11 §7.2: shared state and message helpers (FR-3, FR-6.5)."""

import typing

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages

from src.agents.messages import recent_history, to_openai_messages
from src.agents.state import PER_TURN_KEYS, AgentState
from tests.agent_fakes import config_for, item


def test_ut_state_01_only_messages_has_reducer() -> None:
    hints = typing.get_type_hints(AgentState, include_extras=True)
    reducers = {key: hint.__metadata__ for key, hint in hints.items() if hasattr(hint, "__metadata__")}
    assert reducers == {"messages": (add_messages,)}


def test_ut_state_02_per_turn_keys() -> None:
    assert PER_TURN_KEYS == ("route", "vector_context", "graph_context", "draft_answer", "answer")
    assert set(PER_TURN_KEYS) <= set(AgentState.__annotations__)


def test_ut_state_03_add_messages_appends() -> None:
    merged = add_messages([HumanMessage("H1")], [AIMessage("A1")])
    assert [m.content for m in merged] == ["H1", "A1"]
    assert all(m.id for m in merged)


def test_ut_state_04_to_openai_messages() -> None:
    messages = [HumanMessage("a"), SystemMessage("sys"), AIMessage("b"), ToolMessage("t", tool_call_id="1")]
    assert to_openai_messages(messages) == [
        {"role": "user", "content": "a"}, {"role": "assistant", "content": "b"},
    ]


def test_ut_state_05_recent_history() -> None:
    messages = [HumanMessage(str(n)) for n in range(5)]
    assert [m.content for m in recent_history(messages, 3)] == ["2", "3", "4"]
    assert recent_history(messages[:2], 3) == messages[:2]
    assert recent_history(messages, 0) == []


def test_ut_state_06_checkpoint_round_trip() -> None:
    context = {"source": "vector", "status": "ok", "items": [item("fact", filename="a.pdf", page=2)]}
    graph = StateGraph(AgentState)
    graph.add_node("write", lambda _state: {"vector_context": context, "messages": [AIMessage("A1")],
                                            "route": ["vector"], "answer": "A1"})
    graph.add_edge(START, "write")
    graph.add_edge("write", END)
    workflow = graph.compile(checkpointer=MemorySaver())
    workflow.invoke({"messages": [HumanMessage("H1")], "question": "H1"}, config=config_for("alice"))

    values = workflow.get_state(config_for("alice")).values
    assert values["vector_context"] == context
    assert [(type(m), m.content) for m in values["messages"]] == [(HumanMessage, "H1"), (AIMessage, "A1")]
    assert values["route"] == ["vector"] and values["answer"] == "A1"
