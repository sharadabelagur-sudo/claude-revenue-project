"""Shared request guards for protected endpoints (spec 06 FR-2.3, FR-3).

``get_current_user_id`` and ``get_current_username`` are generic: any protected endpoint can depend on them.
"""

import logging
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Any

from fastapi import Depends, Request, Response
from fastapi.routing import APIRoute
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError

from src.services.upload import MAX_REQUEST_BYTES, MSG_AUTH_REQUIRED, MSG_LENGTH_REQUIRED, MSG_TOO_LARGE
from src.utils.auth import AuthUtils
from src.utils.exception import AppException

logger = logging.getLogger(__name__)

WWW_AUTHENTICATE = {"WWW-Authenticate": "Bearer"}

# auto_error=False: FastAPI's own error is a 403 {"detail": ...}, which breaks the global error shape
# and the frontend's 401 handling (FR-3.2).
_bearer = HTTPBearer(auto_error=False)


def _unauthorized() -> AppException:
    return AppException(MSG_AUTH_REQUIRED, status_code=401, headers=WWW_AUTHENTICATE)


def _decode_claims(credentials: HTTPAuthorizationCredentials | None) -> dict[str, Any]:
    """The verified claims of a Bearer token, else raise a 401. The token is never logged (FR-3.4)."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        logger.warning("Request rejected: missing bearer token")
        raise _unauthorized()
    try:
        return AuthUtils.decode_access_token(credentials.credentials)
    except (JWTError, ValueError) as e:
        logger.warning("Request rejected: invalid token: %s", type(e).__name__)
        raise _unauthorized() from None


def get_current_user_id(credentials: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> str:
    """Return the ``sub`` claim of a valid Bearer token, else raise a 401 (FR-3.1).

    The ``users`` collection is not queried: the signed token is the proof (FR-3.3).
    """
    subject = _decode_claims(credentials).get("sub")
    if not isinstance(subject, str) or not subject:
        logger.warning("Request rejected: token has no subject")
        raise _unauthorized()
    return subject


def get_current_username(credentials: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> str:
    """Return the ``username`` claim of a valid Bearer token, else raise a 401 (spec 11 FR-9.2)."""
    username = _decode_claims(credentials).get("username")
    if not isinstance(username, str) or not username:
        logger.warning("Request rejected: token has no username")
        raise _unauthorized()
    return username


@dataclass(frozen=True)
class CurrentUser:
    user_id: str
    username: str


def get_current_user(credentials: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> CurrentUser:
    """Both the ``sub`` and ``username`` claims of one valid Bearer token, else a 401 (spec 13 FR-8.1)."""
    claims = _decode_claims(credentials)
    user_id, username = claims.get("sub"), claims.get("username")
    if not isinstance(user_id, str) or not user_id:
        logger.warning("Request rejected: token has no subject")
        raise _unauthorized()
    if not isinstance(username, str) or not username:
        logger.warning("Request rejected: token has no username")
        raise _unauthorized()
    return CurrentUser(user_id=user_id, username=username)


def limit_request_size(request: Request, max_bytes: int = MAX_REQUEST_BYTES) -> None:
    """Reject a body that is missing ``Content-Length`` (411) or declares too many bytes (413)."""
    declared = request.headers.get("content-length")
    if declared is None:
        logger.warning("Request rejected: no Content-Length: path=%s", request.url.path)
        raise AppException(MSG_LENGTH_REQUIRED, status_code=411)
    try:
        length = int(declared)
    except ValueError:
        logger.warning("Request rejected: bad Content-Length: path=%s", request.url.path)
        raise AppException(MSG_LENGTH_REQUIRED, status_code=411) from None
    if length > max_bytes:
        logger.warning("Request rejected: Content-Length %d over %d: path=%s", length, max_bytes, request.url.path)
        raise AppException(MSG_TOO_LARGE, status_code=413)


class SizeLimitedRoute(APIRoute):
    """Runs :func:`limit_request_size` before FastAPI reads the body (FR-2.3).

    A ``Depends`` guard is not enough: FastAPI reads and parses the JSON body *before* it solves
    dependencies, so a huge body would already be in memory. This route class checks the header first.
    """

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def guarded(request: Request) -> Response:
            limit_request_size(request)
            return await handler(request)

        return guarded
