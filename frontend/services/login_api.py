"""Login API client (feature spec 02). Pure helpers with no UI code (NFR-5).

Unlike signup, the login page shows **fixed messages only**: the server's error text is never
surfaced, so the UI cannot reveal whether a username exists (spec 02, §2.1).

``requests`` is blocking; callers on the NiceGUI event loop must wrap :func:`submit_login`
in ``nicegui.run.io_bound`` (FR-5.5).
"""

import logging
from dataclasses import dataclass, field

from frontend import config
from frontend.services.api_common import (
    MSG_CONNECTION_ERROR,
    MSG_SERVER_ERROR,
    is_success,
    non_empty_str,
    post_json,
    safe_json,
)

logger = logging.getLogger(__name__)

MSG_INVALID_CREDENTIALS = 'Invalid username or password.'
MSG_GENERIC_FAILURE = 'Login failed. Please try again.'

__all__ = [
    'MSG_CONNECTION_ERROR',
    'MSG_GENERIC_FAILURE',
    'MSG_INVALID_CREDENTIALS',
    'MSG_SERVER_ERROR',
    'INVALID_CREDENTIAL_STATUSES',
    'LoginResult',
    'message_for_status',
    'submit_login',
]

# Statuses the user is told are "invalid credentials", whatever the server says (§2.1).
INVALID_CREDENTIAL_STATUSES = frozenset({400, 401, 403, 404, 422})


@dataclass(frozen=True)
class LoginResult:
    ok: bool
    error: str | None = None
    status_code: int | None = None
    # repr=False keeps the token out of repr()/str() and therefore out of logs and tracebacks.
    access_token: str | None = field(default=None, repr=False)
    token_type: str | None = None

    @property
    def invalid_credentials(self) -> bool:
        """True when the failure is the user's input (password is then cleared, FR-7.3)."""
        return not self.ok and self.status_code in INVALID_CREDENTIAL_STATUSES


def message_for_status(status_code: int) -> str:
    """Map a non-2xx status code to the fixed user message from spec 02, §2.1."""
    if status_code >= 500:
        return MSG_SERVER_ERROR
    if status_code in INVALID_CREDENTIAL_STATUSES:
        return MSG_INVALID_CREDENTIALS
    return MSG_GENERIC_FAILURE


def submit_login(username: str, password: str) -> LoginResult:
    """POST the credentials to ``config.LOGIN_URL`` and map the outcome to a :class:`LoginResult`.

    The username is trimmed; the password is sent unchanged and only in the JSON body.
    Never raises on network failures: they become a connection-error result.
    """
    clean_username = username.strip()
    response = post_json(config.LOGIN_URL, {'username': clean_username, 'password': password}, action='Login')
    if response is None:
        return LoginResult(ok=False, error=MSG_CONNECTION_ERROR)

    status_code = response.status_code
    if not is_success(status_code):
        logger.warning('Login failed: status=%s username=%r', status_code, clean_username)
        return LoginResult(ok=False, error=message_for_status(status_code), status_code=status_code)

    logger.info('Login succeeded: status=%s username=%r', status_code, clean_username)
    body = safe_json(response)
    if not isinstance(body, dict):
        return LoginResult(ok=True, status_code=status_code)
    return LoginResult(
        ok=True,
        status_code=status_code,
        access_token=non_empty_str(body.get('access_token')),
        token_type=non_empty_str(body.get('token_type')),
    )
