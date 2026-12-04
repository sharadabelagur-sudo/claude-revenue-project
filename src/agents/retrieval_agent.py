"""Shared behaviour of the retrieval nodes (spec 11 FR-6.1, FR-6.2).

A retrieval node calls its tool with the turn's question, the thread's username and the run's user id
(spec 13 FR-8.3) and writes the result
to its own state key. A tool that raises or returns a malformed result gives a ``failed`` result: one
failed branch never fails the turn.
"""

import logging
from typing import Any

from langchain_core.runnables import RunnableConfig

from src.agents.state import RETRIEVAL_STATUSES, AgentState, RetrievalResult
from src.agents.tools import RetrievalTool

logger = logging.getLogger(__name__)


def thread_id_from(config: RunnableConfig | None) -> str:
    """The ``thread_id`` of the run (the username, set by ``ChatService`` from the verified token)."""
    thread_id = ((config or {}).get("configurable") or {}).get("thread_id")
    if not isinstance(thread_id, str) or not thread_id:
        raise ValueError("missing thread_id")
    return thread_id


def user_id_from(config: RunnableConfig | None) -> str:
    """The ``user_id`` of the run (the token's ``sub``, set by ``ChatService``; spec 13 FR-8.3)."""
    user_id = ((config or {}).get("configurable") or {}).get("user_id")
    if not isinstance(user_id, str) or not user_id:
        raise ValueError("missing user_id")
    return user_id


class RetrievalAgent:
    """Base class: subclasses set ``source`` (the result's ``source``), ``state_key`` and ``tool_name``."""

    source: str
    state_key: str
    tool_name: str

    def __init__(self, tool: RetrievalTool) -> None:
        self._tool = tool

    def __call__(self, state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        username = thread_id_from(config)
        user_id = user_id_from(config)
        try:
            raw = self._tool(state["question"], username=username, user_id=user_id)
        except Exception as e:  # noqa: BLE001 - a failed branch must not fail the turn
            # Type name only: the exception text may carry the query or retrieved data.
            logger.error("%s failed: %s", self.tool_name, type(e).__name__)
            return {self.state_key: self._failed()}
        result = self._validated(raw)
        if result is None:
            logger.error("%s failed: malformed result", self.tool_name)
            return {self.state_key: self._failed()}
        return {self.state_key: result}

    def _failed(self) -> RetrievalResult:
        return {"source": self.source, "status": "failed", "items": []}  # type: ignore[typeddict-item]

    def _validated(self, raw: Any) -> RetrievalResult | None:
        """A fresh, well-formed copy of ``raw``, or ``None`` when it does not match ``RetrievalResult``."""
        if not isinstance(raw, dict) or raw.get("source") != self.source:
            return None
        status, items = raw.get("status"), raw.get("items")
        if status not in RETRIEVAL_STATUSES or not isinstance(items, list):
            return None
        clean = []
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get("text"), str):
                return None
            metadata = item.get("metadata", {})
            if not isinstance(metadata, dict):
                return None
            clean.append({"text": item["text"], "metadata": dict(metadata)})
        return {"source": self.source, "status": status, "items": clean}  # type: ignore[typeddict-item]
