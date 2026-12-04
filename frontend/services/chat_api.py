"""Chat API client (feature spec 10). Pure helpers with no UI code (NFR-5).

Like the login and upload pages, the chatbot page shows **fixed messages only**: the server's
error text is never surfaced (spec §2.1). Question text, answer text and the access token are
never logged, at any level (NFR-3): only the question length, status code and duration are.

``requests`` is blocking; callers on the NiceGUI event loop must wrap :func:`send_question` in
``nicegui.run.io_bound`` (FR-5.4).
"""

import logging
import time
from dataclasses import dataclass, field
from typing import Any

import requests

from frontend import config
from frontend.services.api_common import (
    MSG_CONNECTION_ERROR,
    MSG_SERVER_ERROR,
    is_success,
    non_empty_str,
    safe_json,
)
from frontend.services.upload_api import MSG_SESSION_EXPIRED, authorization_header

logger = logging.getLogger(__name__)

MAX_QUESTION_LENGTH = 2000  # characters, after trimming (FR-4.3)

MSG_TOO_LONG = 'Questions can be at most 2,000 characters.'
MSG_EMPTY_QUESTION = 'Please type a question.'
MSG_EMPTY_ANSWER = 'The assistant returned an empty response. Please try again.'
MSG_FORBIDDEN = 'You do not have permission to use the assistant.'
MSG_REJECTED = 'Your question could not be processed. Please rephrase it and try again.'
MSG_RATE_LIMITED = 'Too many questions at once. Please wait a moment and try again.'
MSG_GENERIC_FAILURE = 'The assistant could not answer. Please try again.'
MSG_UNAVAILABLE = 'The assistant is temporarily unavailable. Please try again later.'
MSG_TIMEOUT = 'The assistant took too long to respond. Please try again.'

__all__ = [
    'MAX_QUESTION_LENGTH',
    'MSG_CONNECTION_ERROR',
    'MSG_EMPTY_ANSWER',
    'MSG_EMPTY_QUESTION',
    'MSG_FORBIDDEN',
    'MSG_GENERIC_FAILURE',
    'MSG_RATE_LIMITED',
    'MSG_REJECTED',
    'MSG_SERVER_ERROR',
    'MSG_SESSION_EXPIRED',
    'MSG_TIMEOUT',
    'MSG_TOO_LONG',
    'MSG_UNAVAILABLE',
    'ChatResult',
    'extract_answer',
    'message_for_status',
    'send_question',
    'validate_question',
]

REJECTED_STATUSES = frozenset({400, 422})


@dataclass(frozen=True)
class ChatResult:
    ok: bool
    # repr=False: answers may contain confidential document content and must never reach logs (NFR-3).
    answer: str | None = field(default=None, repr=False)
    error: str | None = None
    status_code: int | None = None

    @property
    def session_expired(self) -> bool:
        """True when the backend rejected the token: the page logs the user out (FR-6.2)."""
        return not self.ok and self.status_code == 401


def validate_question(text: str | None) -> str | None:
    """Return a validation message for ``text``, or ``None`` when it can be sent (FR-4.3).

    The text is trimmed before the length check, so surrounding whitespace never counts.
    """
    question = (text or '').strip()
    if not question:
        return MSG_EMPTY_QUESTION
    if len(question) > MAX_QUESTION_LENGTH:
        return MSG_TOO_LONG
    return None


def message_for_status(status_code: int) -> str:
    """Map a non-2xx status code to the fixed user message from spec §2.1."""
    if status_code == 503:
        return MSG_UNAVAILABLE
    if status_code >= 500:
        return MSG_SERVER_ERROR
    if status_code == 401:
        return MSG_SESSION_EXPIRED
    if status_code == 403:
        return MSG_FORBIDDEN
    if status_code == 429:
        return MSG_RATE_LIMITED
    if status_code in REJECTED_STATUSES:
        return MSG_REJECTED
    return MSG_GENERIC_FAILURE


def extract_answer(body: Any) -> str | None:
    """The stripped, non-blank ``answer`` string from a parsed response body, or ``None``."""
    if not isinstance(body, dict):
        return None
    return non_empty_str(body.get('answer'))


def send_question(question: str, token: str) -> ChatResult:
    """POST ``question`` to ``config.CHAT_URL`` and map the outcome to a :class:`ChatResult`.

    Never raises on network failures or timeouts: they become failure results. ``post_body`` is not
    used because it can't tell a timeout from other network errors (NFR-5).
    """
    headers = {
        'Content-Type': 'application/json',
        'Authorization': authorization_header(token),
    }
    length = len(question)
    started = time.monotonic()
    try:
        response = requests.post(
            config.CHAT_URL,
            json={'question': question},
            headers=headers,
            timeout=config.CHAT_TIMEOUT,
            allow_redirects=False,
        )
    except requests.Timeout as exc:
        logger.warning('Chat request failed: chars=%s duration=%.2fs error=%s',
                       length, time.monotonic() - started, type(exc).__name__)
        return ChatResult(ok=False, error=MSG_TIMEOUT)
    except requests.RequestException as exc:
        logger.warning('Chat request failed: chars=%s duration=%.2fs error=%s',
                       length, time.monotonic() - started, type(exc).__name__)
        return ChatResult(ok=False, error=MSG_CONNECTION_ERROR)

    duration = time.monotonic() - started
    status_code = response.status_code
    if not is_success(status_code):
        logger.warning('Chat request failed: chars=%s status=%s duration=%.2fs', length, status_code, duration)
        return ChatResult(ok=False, error=message_for_status(status_code), status_code=status_code)

    answer = extract_answer(safe_json(response))
    if answer is None:
        logger.warning('Chat request failed: chars=%s status=%s duration=%.2fs error=EmptyAnswer',
                       length, status_code, duration)
        return ChatResult(ok=False, error=MSG_EMPTY_ANSWER, status_code=status_code)

    logger.info('Chat request succeeded: chars=%s status=%s duration=%.2fs', length, status_code, duration)
    return ChatResult(ok=True, answer=answer, status_code=status_code)
