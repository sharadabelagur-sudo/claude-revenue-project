"""LangChain message helpers for the chat agents (spec 11 FR-6.5)."""

from collections.abc import Sequence

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage

CHAT_HISTORY_MAX_MESSAGES = 20
ANSWER_MAX_TOKENS = 1024

_ROLES: tuple[tuple[type[BaseMessage], str, str], ...] = (
    (HumanMessage, "user", "User"),
    (AIMessage, "assistant", "Assistant"),
)


def _role(message: BaseMessage) -> tuple[str, str] | None:
    """``(openai_role, label)`` for a human or AI message with string content, else ``None``."""
    if not isinstance(message.content, str):
        return None
    for message_type, role, label in _ROLES:
        if isinstance(message, message_type):
            return role, label
    return None


def recent_history(messages: Sequence[BaseMessage], limit: int) -> list[BaseMessage]:
    """The last ``limit`` messages, in order."""
    if limit <= 0:
        return []
    return list(messages[-limit:])


def to_openai_messages(messages: Sequence[BaseMessage]) -> list[dict[str, str]]:
    """``HumanMessage`` → ``user``, ``AIMessage`` → ``assistant``. Other types are skipped."""
    result = []
    for message in messages:
        role = _role(message)
        if role is not None:
            result.append({"role": role[0], "content": message.content})
    return result


def render_transcript(messages: Sequence[BaseMessage]) -> str:
    """``User: …`` / ``Assistant: …`` lines, for prompts that take history as plain text."""
    lines = []
    for message in messages:
        role = _role(message)
        if role is not None:
            lines.append(f"{role[1]}: {message.content}")
    return "\n".join(lines)
