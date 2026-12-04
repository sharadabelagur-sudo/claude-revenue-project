"""Direct-response node (spec 11 FR-6.3): answers without retrieval and writes ``draft_answer``."""

from typing import Any

from src.agents.messages import ANSWER_MAX_TOKENS, CHAT_HISTORY_MAX_MESSAGES, recent_history, to_openai_messages
from src.agents.prompts import DIRECT_SYSTEM_PROMPT
from src.agents.state import AgentState


class DirectResponseAgent:
    def __init__(self, llm: Any) -> None:
        self._llm = llm

    def __call__(self, state: AgentState) -> dict[str, Any]:
        # The history already ends with the current turn's HumanMessage. LLM errors propagate (→ 500).
        history = recent_history(state["messages"], CHAT_HISTORY_MAX_MESSAGES)
        messages = [{"role": "system", "content": DIRECT_SYSTEM_PROMPT}, *to_openai_messages(history)]
        text = self._llm.complete_chat(messages, max_tokens=ANSWER_MAX_TOKENS)
        return {"draft_answer": text.strip() if isinstance(text, str) else text}
