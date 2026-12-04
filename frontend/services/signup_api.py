"""Signup API client. Pure helpers with no UI code (NFR-5).

``requests`` is blocking; callers on the NiceGUI event loop must wrap
:func:`submit_signup` in ``nicegui.run.io_bound`` (FR-5.4).
"""

import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

import requests

from frontend import config
from frontend.services.api_common import (  # noqa: F401  # MSG_* re-exported for callers and tests
    MSG_CONNECTION_ERROR,
    MSG_SERVER_ERROR,
    is_success,
    non_empty_str,
    post_json,
    safe_json,
)

logger = logging.getLogger(__name__)

MSG_INVALID_INPUT = 'Invalid username or password format.'
MSG_USERNAME_TAKEN = 'Username is already taken.'
MSG_GENERIC_FAILURE = 'Sign up failed. Please try again.'


@dataclass(frozen=True)
class SignupResult:
    ok: bool
    error: str | None = None
    status_code: int | None = None
    # repr=False keeps the token out of repr()/str() and therefore out of logs and tracebacks (NFR-3).
    access_token: str | None = field(default=None, repr=False)
    token_type: str | None = None


def generic_message_for_status(status_code: int) -> str:
    """Fallback message for a non-2xx status code (feature spec §2.1)."""
    if status_code >= 500:
        return MSG_SERVER_ERROR
    if status_code == 409:
        return MSG_USERNAME_TAKEN
    if status_code in (400, 422):
        return MSG_INVALID_INPUT
    return MSG_GENERIC_FAILURE


def _message_from_body(body: Any) -> str | None:
    """Read ``message``, then ``detail`` (str, or first list entry's ``msg``)."""
    if not isinstance(body, dict):
        return None
    if message := non_empty_str(body.get('message')):
        return message
    detail = body.get('detail')
    if message := non_empty_str(detail):
        return message
    if isinstance(detail, list) and detail and isinstance(detail[0], dict):
        return non_empty_str(detail[0].get('msg'))
    return None


def extract_error_message(response: requests.Response, sensitive_values: Iterable[str] = ()) -> str:
    """Return a user-safe error message for a non-2xx response. Never raises, never empty.

    * 5xx responses always get the generic message, so server internals are never shown (FR-7.5).
    * A server message that contains any of ``sensitive_values`` (e.g. the password)
      is replaced by the generic message (AC-11).
    """
    status_code = response.status_code
    fallback = generic_message_for_status(status_code)
    if status_code >= 500:
        return fallback

    message = _message_from_body(safe_json(response))
    if message is None:
        return fallback
    if any(secret and secret in message for secret in sensitive_values):
        return fallback
    return message


def submit_signup(username: str, password: str) -> SignupResult:
    """POST the signup form to ``{API_URL}/api/signup`` and map the outcome to a result.

    The username is trimmed; the password is sent unchanged and only in the JSON body.
    Network failures never propagate: they become a connection-error result.
    """
    clean_username = username.strip()
    response = post_json(config.SIGNUP_URL, {'username': clean_username, 'password': password}, action='Signup')
    if response is None:
        return SignupResult(ok=False, error=MSG_CONNECTION_ERROR)

    if is_success(response.status_code):
        logger.info('Signup succeeded: status=%s username=%r', response.status_code, clean_username)
        body = safe_json(response)
        if not isinstance(body, dict):
            body = {}
        access_token = non_empty_str(body.get('access_token'))
        if access_token is None:
            # FR-8.4: still a success; the body itself is never logged.
            logger.warning('Signup response had no access token: status=%s username=%r',
                           response.status_code, clean_username)
        return SignupResult(
            ok=True,
            status_code=response.status_code,
            access_token=access_token,
            token_type=non_empty_str(body.get('token_type')),
        )

    logger.warning('Signup failed: status=%s username=%r', response.status_code, clean_username)
    return SignupResult(
        ok=False,
        error=extract_error_message(response, sensitive_values=(password,)),
        status_code=response.status_code,
    )
