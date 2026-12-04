"""Pluggable retrieval agents (spec 11 FR-7.5).

The workflow builder, the planner prompt, ``parse_route`` and synthesis's context collection all iterate
this registry. Adding a retrieval agent = a node class + an ``AgentSpec`` + a state key on ``AgentState``.
"""

from collections.abc import Callable
from dataclasses import dataclass

from src.agents.graph_agent import GraphAgent
from src.agents.state import ROUTE_GRAPH, ROUTE_VECTOR
from src.agents.tools import RetrievalTool, graph_search, vector_search
from src.agents.vector_agent import VectorAgent


@dataclass(frozen=True)
class AgentSpec:
    route: str                                     # key the planner returns, e.g. "vector"
    node: str                                      # graph node name, e.g. "vector_agent"
    description: str                               # one line for the planner prompt
    state_key: str                                 # the state key the node writes, e.g. "vector_context"
    factory: Callable[[RetrievalTool], Callable]   # builds the node from its tool
    default_tool: RetrievalTool


VECTOR_SPEC = AgentSpec(
    route=ROUTE_VECTOR,
    node="vector_agent",
    description="content of uploaded documents (proposals, contracts, reports, free text).",
    state_key="vector_context",
    factory=VectorAgent,
    default_tool=vector_search,
)

GRAPH_SPEC = AgentSpec(
    route=ROUTE_GRAPH,
    node="graph_agent",
    description=("structured facts and relationships across accounts, deals, projects, employees, skills "
                 "and revenue (counts, totals, joins, \"which ... because of ...\")."),
    state_key="graph_context",
    factory=GraphAgent,
    default_tool=graph_search,
)

AGENT_REGISTRY: tuple[AgentSpec, ...] = (VECTOR_SPEC, GRAPH_SPEC)
