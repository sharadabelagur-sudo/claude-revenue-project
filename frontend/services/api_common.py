"""HTTP helpers shared by the signup and login API clients (login spec NFR-5).

``requests`` is blocking; callers on the NiceGUI event loop must wrap these calls in
``nicegui.run.io_bound``.
"""

import logging
from typing import Any

import requests

from frontend import config

logger = logging.getLogger(__name__)

MSG_SERVER_ERROR = 'Something went wrong. Please try again later.'
MSG_CONNECTION_ERROR = 'Unable to reach the server. Please check your connection and try again.'


def is_success(status_code: int) -> bool:
    """Return whether ``status_code`` is a 2xx status."""
    return 200 <= status_code < 300


def non_empty_str(value: Any) -> str | None:
    """Return ``value`` stripped if it is a non-blank string, else ``None``."""
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def safe_json(response: requests.Response) -> Any | None:
    """Parse the response body as JSON, or return ``None`` for an empty or non-JSON body."""
    if not response.content:
        return None
    try:
        return response.json()
    except ValueError:  # covers JSONDecodeError for HTML/plain-text bodies
        return None


def post_json(url: str, payload: dict[str, Any], *, action: str) -> requests.Response | None:
    """POST ``payload`` as a JSON body and return the response, or ``None`` on a network failure.

    Credentials travel only in the JSON body. On failure only the exception *type* is logged,
    because the exception text may contain internal URLs. ``action`` names the operation in logs.
    """
    try:
        return requests.post(url, json=payload, timeout=config.REQUEST_TIMEOUT)
    except requests.RequestException as exc:
        logger.warning('%s request failed: username=%r error=%s', action, payload.get('username'), type(exc).__name__)
        return None


def post_body(
    url: str, body: Any, *, headers: dict[str, str], timeout: float, action: str,
) -> requests.Response | None:
    """POST a prepared ``body`` (bytes or a file-like object) with ``headers``.

    Returns the response, or ``None`` on a network failure. Neither the headers (which may carry
    a bearer token) nor the body is ever logged: only ``action`` and the exception *type*.
    Redirects are not followed, because a streamed body cannot be sent a second time.
    """
    try:
        return requests.post(url, data=body, headers=headers, timeout=timeout, allow_redirects=False)
    except requests.RequestException as exc:
        logger.warning('%s request failed: error=%s', action, type(exc).__name__)
        return None
