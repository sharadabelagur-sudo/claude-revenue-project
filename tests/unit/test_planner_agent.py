"""Spec 11 §7.2: the planner (FR-4)."""

import logging

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from src.agents.planner import (
    FALLBACK_ROUTE,
    PLANNER_HISTORY_MESSAGES,
    PLANNER_MAX_TOKENS,
    PlannerAgent,
    parse_route,
)
from src.agents.registry import AGENT_REGISTRY
from src.utils.llm import LLMError, LLMUnavailableError
from tests.agent_fakes import FakeChatLLM

QUESTION = "Which deals did we lose?"
SENTINEL = "PLANNER-OUTPUT-SENTINEL-9b1f"


def plan(raw: str | BaseException, messages=None, question: str = QUESTION) -> tuple[dict, FakeChatLLM]:
    llm = FakeChatLLM([raw])
    state = {"messages": messages if messages is not None else [HumanMessage(question)], "question": question}
    return PlannerAgent(llm)(state), llm


@pytest.mark.parametrize(("raw", "expected"), [
    ('{"agents": ["direct"]}', ["direct"]),                     # UT-PLAN-01
    ('{"agents": ["vector"]}', ["vector"]),                     # UT-PLAN-02
    ('{"agents": ["graph"]}', ["graph"]),                       # UT-PLAN-03
    ('{"agents": ["graph", "vector"]}', ["vector", "graph"]),   # UT-PLAN-04
    ('{"agents": [" Vector ", "GRAPH"]}', ["vector", "graph"]), # UT-PLAN-05
    ('{"agents": ["vector", "vector"]}', ["vector"]),           # UT-PLAN-06
    ('{"agents": ["direct", "graph"]}', ["graph"]),             # UT-PLAN-07
    ('{"agents": ["web", "graph"]}', ["graph"]),                # UT-PLAN-08
])
def test_ut_plan_01_to_08_routes(raw: str, expected: list[str]) -> None:
    assert parse_route(raw) == expected
    assert plan(raw)[0]["route"] == expected


def test_ut_plan_09_only_unknown_names_fall_back(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        result, _ = plan('{"agents": ["web"]}')
    assert result["route"] == FALLBACK_ROUTE == ["vector", "graph"]
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1 and "falling back" in warnings[0].getMessage()


@pytest.mark.parametrize("raw", [
    '{"agents": []}',                 # UT-PLAN-10
    "vector please",                  # UT-PLAN-11
    '{"agents": "vector"}',           # UT-PLAN-12
    "[]",
    '{"route": ["vector"]}',
    '{"agents": [1, null]}',
])
def test_ut_plan_10_to_12_unusable_output_falls_back(raw: str) -> None:
    assert parse_route(raw) is None
    assert plan(raw)[0]["route"] == FALLBACK_ROUTE


def test_ut_plan_13_resets_per_turn_keys() -> None:
    result, _ = plan('{"agents": ["vector"]}')
    assert result == {"route": ["vector"], "vector_context": None, "graph_context": None,
                      "draft_answer": None, "answer": ""}


def test_ut_plan_14_llm_call_arguments() -> None:
    _, llm = plan('{"agents": ["direct"]}')
    assert len(llm.json_calls) == 1
    call = llm.json_calls[0]
    assert call["max_tokens"] == PLANNER_MAX_TOKENS
    for spec in AGENT_REGISTRY:
        assert f"- {spec.route}:" in call["system"]
    assert "- direct:" in call["system"]
    assert call["user"].endswith(f"Question: {QUESTION}")
    assert not llm.chat_calls


def test_ut_plan_15_history_in_prompt() -> None:
    earlier = []
    for n in range(5):
        earlier += [HumanMessage(f"question-{n}"), AIMessage(f"answer-{n}")]
    _, llm = plan('{"agents": ["direct"]}', messages=[*earlier, HumanMessage(QUESTION)])
    user = llm.json_calls[0]["user"]
    kept = earlier[-PLANNER_HISTORY_MESSAGES:]
    for message in kept:
        prefix = "User" if isinstance(message, HumanMessage) else "Assistant"
        assert f"{prefix}: {message.content}" in user
    for message in earlier[:-PLANNER_HISTORY_MESSAGES]:
        assert message.content not in user
    assert user.count(QUESTION) == 1


@pytest.mark.parametrize("error", [LLMUnavailableError("down"), LLMError("bad")])  # UT-PLAN-16, 17
def test_ut_plan_16_17_llm_errors_propagate(error: Exception) -> None:
    with pytest.raises(type(error)):
        plan(error)


def test_ut_plan_18_no_llm_output_in_logs(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        plan(f"not json {SENTINEL}", question=f"secret {SENTINEL}-q")
    assert "falling back" in caplog.text
    assert SENTINEL not in caplog.text
