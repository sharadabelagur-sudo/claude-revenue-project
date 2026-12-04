"""Planner node (spec 11 FR-4): decides which agents handle the turn and resets per-turn state."""

import json
import logging
from collections.abc import Sequence
from typing import Any

from src.agents.messages import render_transcript
from src.agents.prompts import PLANNER_SYSTEM_PROMPT
from src.agents.registry import AGENT_REGISTRY, AgentSpec
from src.agents.state import ROUTE_DIRECT, AgentState

logger = logging.getLogger(__name__)

PLANNER_HISTORY_MESSAGES = 6
PLANNER_MAX_TOKENS = 100


def fallback_route(registry: Sequence[AgentSpec] = AGENT_REGISTRY) -> list[str]:
    """Every retrieval agent: a grounded attempt is safer than an ungrounded direct answer (FR-4.4)."""
    return [spec.route for spec in registry]


FALLBACK_ROUTE = fallback_route()


def build_planner_prompt(registry: Sequence[AgentSpec] = AGENT_REGISTRY) -> str:
    lines = "\n".join(f"- {spec.route}: {spec.description}" for spec in registry)
    return PLANNER_SYSTEM_PROMPT.format(agent_lines=lines)


def parse_route(raw: str, registry: Sequence[AgentSpec] = AGENT_REGISTRY) -> list[str] | None:
    """The route keys in the planner's JSON answer, checked against the allowlist; ``None`` if unusable."""
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    agents = data.get("agents") if isinstance(data, dict) else None
    if not isinstance(agents, list):
        return None
    chosen = {name.strip().lower() for name in agents if isinstance(name, str)}
    retrieval = [spec.route for spec in registry if spec.route in chosen]  # registry order, no duplicates
    if retrieval:
        return retrieval  # retrieval wins over a mixed-in "direct"
    if ROUTE_DIRECT in chosen:
        return [ROUTE_DIRECT]
    return None


class PlannerAgent:
    def __init__(self, llm: Any, registry: Sequence[AgentSpec] = AGENT_REGISTRY) -> None:
        self._llm = llm
        self._registry = tuple(registry)
        self._system = build_planner_prompt(self._registry)

    def _user_message(self, state: AgentState) -> str:
        earlier = list(state.get("messages") or [])[:-1]  # the last message is the current question
        history = render_transcript(earlier[-PLANNER_HISTORY_MESSAGES:])
        question = f"Question: {state['question']}"
        return f"Conversation so far:\n{history}\n\n{question}" if history else question

    def __call__(self, state: AgentState) -> dict[str, Any]:
        # LLMError / LLMUnavailableError propagate: ChatService turns them into a 500 (FR-4.6).
        raw = self._llm.complete_json(self._system, self._user_message(state), max_tokens=PLANNER_MAX_TOKENS)
        route = parse_route(raw, self._registry)
        if route is None:
            route = fallback_route(self._registry)
            logger.warning("Planner output unusable: falling back to %s", route)
        logger.info("Planner route: %s", route)
        # Reset every per-turn key, so nothing from an earlier turn on this thread reaches synthesis (FR-4.5).
        reset: dict[str, Any] = {"route": route}
        reset.update({spec.state_key: None for spec in self._registry})
        reset.update({"draft_answer": None, "answer": ""})
        return reset
