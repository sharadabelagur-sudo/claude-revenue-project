"""Auth session helpers shared by the signup and login pages (signup spec FR-8, login specs 02 FR-6.2 and 04 FR-6).

The JWT is kept in NiceGUI's per-browser ``app.storage.user``: the browser holds only a signed
session-ID cookie, and the token itself stays on the NiceGUI server.

After a login, the token is **also** written to the browser tab's ``sessionStorage``
(:func:`store_browser_token`, spec 04 FR-6). That copy is readable by page scripts, so it is
the only place the token leaves the server; it is never put in a URL or rendered markup.
The token is treated as opaque: it is never decoded, logged or rendered.
"""

import json
import logging

from nicegui import app, ui

logger = logging.getLogger(__name__)

DEFAULT_TOKEN_TYPE = 'bearer'
AUTH_KEYS = ('access_token', 'token_type', 'username')
BROWSER_STORAGE_TIMEOUT = 2.0  # seconds


def clear_auth_session() -> None:
    """Remove every auth key from the current user's session (FR-8.3)."""
    for key in AUTH_KEYS:
        app.storage.user.pop(key, None)


def store_auth_session(access_token: str, token_type: str | None, username: str) -> None:
    """Replace the current user's auth session with a new token (FR-8.2, FR-8.3)."""
    clear_auth_session()
    app.storage.user.update({
        'access_token': access_token,
        'token_type': token_type or DEFAULT_TOKEN_TYPE,
        'username': username.strip(),
    })


async def store_browser_token(access_token: str, token_type: str | None) -> bool:
    """Write the token to the browser tab's ``sessionStorage`` (spec 04 FR-6.1).

    Values go through ``json.dumps`` so they are escaped JS string literals. Returns False (and
    logs a warning without the token) if the browser does not confirm; the caller still redirects.
    """
    code = (
        f'sessionStorage.setItem("access_token", {json.dumps(access_token)});'
        f'sessionStorage.setItem("token_type", {json.dumps(token_type or DEFAULT_TOKEN_TYPE)});'
        'true'
    )
    try:
        await ui.run_javascript(code, timeout=BROWSER_STORAGE_TIMEOUT)
    except Exception as exc:  # pylint: disable=broad-except
        logger.warning('Could not store the token in sessionStorage: %s', type(exc).__name__)
        return False
    return True
