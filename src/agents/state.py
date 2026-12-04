"""Shared LangGraph state for the chat workflow (spec 11 FR-3).

Every value is a plain type (str, list, dict, TypedDict, LangChain messages), so ``MemorySaver`` can
serialise it without registering custom classes (FR-3.2).
"""

from typing import Annotated, Any, Literal, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages

ROUTE_VECTOR = "vector"
ROUTE_GRAPH = "graph"
ROUTE_DIRECT = "direct"

RETRIEVAL_STATUSES = ("ok", "empty", "not_implemented", "failed")

# Keys that belong to one turn only. The planner resets them at the start of every turn (FR-4.5),
# because the checkpointer would otherwise carry them into the next turn on the same thread.
PER_TURN_KEYS = ("route", "vector_context", "graph_context", "draft_answer", "answer")


class ContextItem(TypedDict):
    text: str
    metadata: dict[str, Any]  # e.g. document_id, filename, page / node labels; free-form for specs 12/13


class RetrievalResult(TypedDict):
    source: Literal["vector", "graph"]
    status: Literal["ok", "empty", "not_implemented", "failed"]
    items: list[ContextItem]


class AgentState(TypedDict):
    # ``messages`` is the only key with a reducer; every other key is last-write-wins (FR-3.1).
    messages: Annotated[list[AnyMessage], add_messages]  # conversation memory, persisted per thread
    question: str                                        # current turn's question
    route: list[str]                                     # planner decision: subset of {vector, graph} or [direct]
    vector_context: RetrievalResult | None               # written only by VectorAgent
    graph_context: RetrievalResult | None                # written only by GraphAgent
    draft_answer: str | None                             # written only by DirectResponseAgent
    answer: str                                          # written only by AnswerSynthesisAgent
