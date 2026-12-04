"""Chat business logic (spec 11 FR-10): runs the LangGraph workflow for one user's question.

No repository: conversation state lives in the workflow's checkpointer, keyed by ``thread_id = username``.
Questions and answers are never logged; logs carry the username, route, character counts and timings.
"""

import logging
import threading
import time
from typing import Any

from langchain_core.messages import HumanMessage
from langgraph.graph.state import CompiledStateGraph

from src.agents import get_chat_workflow
from src.agents.workflow import RECURSION_LIMIT
from src.utils.exception import AppException

logger = logging.getLogger(__name__)

MSG_CHAT_FAILED = "Chat workflow failed"


class ChatService:
    def __init__(self, workflow: CompiledStateGraph | None = None) -> None:
        self._workflow = workflow if workflow is not None else get_chat_workflow()
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()

    def _lock_for(self, username: str) -> threading.Lock:
        """One lock per username: a user's turns run one after the other, different users in parallel."""
        with self._locks_guard:
            lock = self._locks.get(username)
            if lock is None:
                lock = self._locks[username] = threading.Lock()
            return lock

    def ask(self, question: str, username: str, user_id: str) -> dict[str, Any]:
        """Answer ``question`` in ``username``'s conversation. Any workflow failure becomes a 500.

        ``user_id`` (the token's ``sub``) scopes document retrieval (spec 13 FR-8.2). It goes into the run
        config, not into ``AgentState``, so it is not part of the checkpointed state.
        """
        started = time.perf_counter()
        try:
            with self._lock_for(username):
                result = self._workflow.invoke(
                    {"messages": [HumanMessage(content=question)], "question": question},
                    config={"configurable": {"thread_id": username, "user_id": user_id},
                            "recursion_limit": RECURSION_LIMIT},
                )
        except AppException:
            raise  # never re-wrapped (api-design §7)
        except Exception as e:  # noqa: BLE001 - LLM errors, node bugs, recursion limit: all a 500
            # Type name only: exception text may carry the question, prompts or LLM output.
            logger.error("Chat workflow failed: %s", type(e).__name__)
            raise AppException(MSG_CHAT_FAILED, status_code=500) from None

        answer = result.get("answer") if isinstance(result, dict) else None
        if not isinstance(answer, str) or not answer.strip():
            logger.error("Chat workflow failed: empty answer")
            raise AppException(MSG_CHAT_FAILED, status_code=500)

        logger.info(
            "Chat answered: user=%s route=%s question_chars=%d answer_chars=%d seconds=%.2f",
            username, result.get("route"), len(question), len(answer), time.perf_counter() - started,
        )
        return {"success": True, "answer": answer}
