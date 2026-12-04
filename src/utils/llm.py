"""OpenAI chat completions: JSON mode for knowledge-graph extraction (spec 09 FR-4.2) and free text for
the chat agents (spec 11 FR-2).

Built like ``src.utils.embeddings.EmbeddingClient``: the client is created lazily, ``OPENAI_API_KEY`` and
the model variable (``OPENAI_KG_MODEL`` by default) are read from the environment, and prompts, completions and the key are never logged.
OpenAI error text never reaches our messages.

The request goes through the SDK's documented low-level ``client.post`` and the JSON body is read with
the standard library. The typed ``client.chat.completions`` resource is deliberately not used: importing it
loads the native ``jiter`` extension, which Windows Application Control (Smart App Control) can block, and
that made every knowledge-graph window fail with ``ImportError``. Retries, timeouts and the OpenAI error
classes are the same either way.
"""

import logging
import os
import threading
import time
from typing import Any

import httpx
import openai

logger = logging.getLogger(__name__)

DEFAULT_KG_MODEL = "gpt-4.1-mini"
REQUEST_TIMEOUT_SECONDS = 30.0
MAX_RETRIES = 1
CHAT_COMPLETIONS_PATH = "/chat/completions"

_UNAVAILABLE = (openai.APIConnectionError, openai.RateLimitError, openai.InternalServerError)


class LLMError(RuntimeError):
    """The completion could not be produced (configuration, rejected request, empty response)."""


class LLMUnavailableError(LLMError):
    """OpenAI is unreachable, timed out, rate-limited or failing."""


class LLMClient:
    def __init__(self, model_env: str = "OPENAI_KG_MODEL") -> None:
        self._model_env = model_env
        self._client: openai.OpenAI | None = None
        self._lock = threading.Lock()

    @property
    def model(self) -> str:
        return os.getenv(self._model_env, "").strip() or DEFAULT_KG_MODEL

    def _get_client(self) -> openai.OpenAI:
        with self._lock:
            if self._client is None:
                api_key = os.getenv("OPENAI_API_KEY", "").strip()
                if not api_key:
                    raise LLMError("OpenAI API key is not configured")
                self._client = openai.OpenAI(api_key=api_key, timeout=REQUEST_TIMEOUT_SECONDS,
                                             max_retries=MAX_RETRIES)
            return self._client

    def complete_json(self, system: str, user: str, *, max_tokens: int) -> str:
        """The model's JSON-mode answer as a string. A ``length`` cut-off is returned as is."""
        return self._complete(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            max_tokens=max_tokens, temperature=0, response_format={"type": "json_object"},
        )

    def complete_chat(self, messages: list[dict[str, str]], *, max_tokens: int, temperature: float = 0.0) -> str:
        """The model's free-text answer to ``messages`` (OpenAI ``role``/``content`` dicts), spec 11 FR-2.2."""
        return self._complete(messages, max_tokens=max_tokens, temperature=temperature)

    def _complete(self, messages: list[dict[str, str]], *, max_tokens: int, temperature: float,
                  response_format: dict[str, str] | None = None) -> str:
        """One chat-completions request. Never logs messages or content."""
        client = self._get_client()
        model = self.model
        body: dict[str, Any] = {"model": model, "temperature": temperature}
        if response_format is not None:
            body["response_format"] = response_format
        body["max_completion_tokens"] = max_tokens
        body["messages"] = messages
        started = time.perf_counter()
        try:
            response = client.post(CHAT_COMPLETIONS_PATH, cast_to=httpx.Response, body=body)
        except _UNAVAILABLE as e:
            logger.error("LLM request failed: %s status=%s", type(e).__name__, getattr(e, "status_code", None))
            raise LLMUnavailableError("LLM service unavailable") from None
        except openai.OpenAIError as e:
            logger.error("LLM request rejected: %s status=%s", type(e).__name__, getattr(e, "status_code", None))
            raise LLMError("LLM request failed") from None
        except (ImportError, OSError) as e:
            # A dependency of the OpenAI SDK could not be loaded (e.g. a native module blocked by policy).
            logger.error("LLM client could not be loaded: %s module=%s", type(e).__name__, getattr(e, "name", None))
            raise LLMError("LLM client unavailable") from None

        try:
            data: Any = response.json()
        except ValueError:
            logger.error("LLM response is not JSON: status=%s", response.status_code)
            raise LLMError("unexpected LLM response") from None
        choices = data.get("choices") if isinstance(data, dict) else None
        choice = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
        message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
        content = message.get("content")
        usage = data.get("usage") if isinstance(data, dict) and isinstance(data.get("usage"), dict) else {}
        logger.info(
            "LLM completion: model=%s input_tokens=%s output_tokens=%s finish=%s seconds=%.2f",
            model, usage.get("prompt_tokens"), usage.get("completion_tokens"), choice.get("finish_reason"),
            time.perf_counter() - started,
        )
        if not isinstance(content, str) or not content:
            raise LLMError("empty LLM response")
        return content
