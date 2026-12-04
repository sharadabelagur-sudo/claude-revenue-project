"""LangGraph workflow construction and compilation (spec 11 FR-7).

``START → planner → (retrieval agents… | direct_agent) → answer_synthesis → END``. Retrieval nodes come
from the agent registry; when the planner picks several, they run in the same superstep and synthesis
runs once, after all of them.
"""

import functools
from collections.abc import Mapping, Sequence
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from src.agents.direct_agent import DirectResponseAgent
from src.agents.planner import PlannerAgent
from src.agents.registry import AGENT_REGISTRY, AgentSpec
from src.agents.state import ROUTE_DIRECT, AgentState
from src.agents.synthesis_agent import AnswerSynthesisAgent
from src.agents.tools import RetrievalTool
from src.utils.llm import LLMClient

PLANNER = "planner"
VECTOR_AGENT = "vector_agent"
GRAPH_AGENT = "graph_agent"
DIRECT_AGENT = "direct_agent"
ANSWER_SYNTHESIS = "answer_synthesis"

# Longest path: planner → retrieval agents (one superstep) → synthesis. 10 leaves room but stops a loop.
RECURSION_LIMIT = 10
CHAT_MODEL_ENV = "OPENAI_CHAT_MODEL"


def route_after_planner(state: AgentState, registry: Sequence[AgentSpec] = AGENT_REGISTRY) -> list[str]:
    """Map the planner's route keys to node names. An unknown key raises ``ValueError`` (→ 500)."""
    nodes = {spec.route: spec.node for spec in registry}
    nodes[ROUTE_DIRECT] = DIRECT_AGENT
    route = state.get("route") or []
    if not route or any(key not in nodes for key in route):
        raise ValueError("unknown route")
    return [nodes[key] for key in route]


def build_workflow(
    *,
    llm: Any,
    tools: Mapping[str, RetrievalTool] | None = None,
    checkpointer: BaseCheckpointSaver | None = None,
    registry: Sequence[AgentSpec] = AGENT_REGISTRY,
    state_schema: type = AgentState,
) -> CompiledStateGraph:
    """Build and compile the chat graph. ``tools`` maps a route key to a replacement for its default tool."""
    registry = tuple(registry)
    tools = dict(tools or {})
    graph = StateGraph(state_schema)

    def add(name: str, node: Any) -> None:
        # input_schema is explicit: LangGraph otherwise infers it from the node's ``state: AgentState`` hint
        # and would hide keys of an extended state schema (e.g. a new agent's context) from the node.
        graph.add_node(name, node, input_schema=state_schema)

    add(PLANNER, PlannerAgent(llm, registry=registry))
    for spec in registry:
        add(spec.node, spec.factory(tools.get(spec.route, spec.default_tool)))
    add(DIRECT_AGENT, DirectResponseAgent(llm))
    add(ANSWER_SYNTHESIS, AnswerSynthesisAgent(llm, registry=registry))

    def router(state: AgentState) -> list[str]:
        return route_after_planner(state, registry)

    # path_map lists every target, so the compiled graph (and its drawing) shows every edge.
    path_map = [spec.node for spec in registry] + [DIRECT_AGENT]
    graph.add_edge(START, PLANNER)
    graph.add_conditional_edges(PLANNER, router, path_map)
    for node in path_map:
        graph.add_edge(node, ANSWER_SYNTHESIS)  # fan-in: synthesis runs once, after every chosen branch
    graph.add_edge(ANSWER_SYNTHESIS, END)

    return graph.compile(checkpointer=checkpointer if checkpointer is not None else MemorySaver())


@functools.cache
def get_chat_workflow() -> CompiledStateGraph:
    """The app's workflow, compiled once per process.

    Every request shares it and its ``MemorySaver``; conversations are isolated by ``thread_id``.
    No network I/O here: the LLM client is created lazily on the first call.
    """
    return build_workflow(llm=LLMClient(model_env=CHAT_MODEL_ENV))
