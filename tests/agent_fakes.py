"""Test doubles for the chat workflow (spec 11 §7.1). No test calls OpenAI."""

import json
import threading
from collections.abc import Iterable
from typing import Any

from langgraph.checkpoint.memory import MemorySaver

from src.agents.workflow import build_workflow

DEFAULT_ANSWER = "Fake answer."


def route(*keys: str) -> str:
    """The planner's JSON answer for ``keys``."""
    return json.dumps({"agents": list(keys)})


def config_for(username: str, user_id: str | None = None) -> dict[str, Any]:
    """The run config ``ChatService`` builds; ``user_id`` defaults to ``"id-" + username`` (spec 13)."""
    return {"configurable": {"thread_id": username, "user_id": user_id or f"id-{username}"}}


def item(text: str, **metadata: Any) -> dict[str, Any]:
    return {"text": text, "metadata": metadata}


class FakeChatLLM:
    """Stands in for ``LLMClient`` in the chat workflow. Thread-safe: parallel branches may call it.

    ``complete_json`` (planner) and ``complete_chat`` (direct, synthesis) each answer from their own queue
    of strings or exceptions, then fall back to ``default_route`` / ``default_answer``.
    """

    def __init__(self, json_responses: Iterable[str | BaseException] = (),
                 chat_responses: Iterable[str | BaseException] = (), *,
                 default_route: str = route("direct"), default_answer: str = DEFAULT_ANSWER) -> None:
        self.json_responses: list[str | BaseException] = list(json_responses)
        self.chat_responses: list[str | BaseException] = list(chat_responses)
        self.default_route = default_route
        self.default_answer = default_answer
        self.json_calls: list[dict[str, Any]] = []
        self.chat_calls: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    def complete_json(self, system: str, user: str, *, max_tokens: int) -> str:
        with self._lock:
            self.json_calls.append({"system": system, "user": user, "max_tokens": max_tokens})
            outcome = self.json_responses.pop(0) if self.json_responses else self.default_route
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    def complete_chat(self, messages: list[dict[str, str]], *, max_tokens: int, temperature: float = 0.0) -> str:
        with self._lock:
            self.chat_calls.append({"messages": [dict(m) for m in messages], "max_tokens": max_tokens,
                                    "temperature": temperature})
            outcome = self.chat_responses.pop(0) if self.chat_responses else self.default_answer
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class FakeTool:
    """A ``RetrievalTool``: records ``(query, username)`` (and ``user_ids``), can wait on a barrier, raise or
    return a result."""

    def __init__(self, source: str, items: Iterable[dict[str, Any]] = (), status: str = "ok", *,
                 raises: BaseException | None = None, barrier: threading.Barrier | None = None,
                 result: Any = None) -> None:
        self.source = source
        self.items = list(items)
        self.status = status
        self.raises = raises
        self.barrier = barrier
        self.result = result  # returned as is when set (malformed-result tests)
        self.calls: list[tuple[str, str]] = []
        self.user_ids: list[str] = []
        self._lock = threading.Lock()

    def __call__(self, query: str, *, username: str, user_id: str) -> Any:
        with self._lock:
            self.calls.append((query, username))
            self.user_ids.append(user_id)
        if self.barrier is not None:
            self.barrier.wait()
        if self.raises is not None:
            raise self.raises
        if self.result is not None:
            return self.result
        return {"source": self.source, "status": self.status, "items": [dict(i) for i in self.items]}


def make_workflow(llm: FakeChatLLM | None = None, vector: Any = None, graph: Any = None, **kwargs: Any):
    """``build_workflow`` with fakes and a fresh ``MemorySaver``. Omitted tools keep the real defaults."""
    tools = {key: tool for key, tool in (("vector", vector), ("graph", graph)) if tool is not None}
    return build_workflow(llm=llm or FakeChatLLM(), tools=tools, checkpointer=MemorySaver(), **kwargs)


def ask(workflow: Any, question: str, username: str = "alice") -> dict[str, Any]:
    """One turn, invoked the way ``ChatService`` does it."""
    from langchain_core.messages import HumanMessage

    from src.agents.workflow import RECURSION_LIMIT
    return workflow.invoke({"messages": [HumanMessage(content=question)], "question": question},
                           config={**config_for(username), "recursion_limit": RECURSION_LIMIT})
