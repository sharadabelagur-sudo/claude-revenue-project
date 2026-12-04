"""Business logic for user authentication (spec 04 FR-4)."""

import logging
from functools import cache

from jose import JWTError
from pymongo.errors import PyMongoError

from src.repository.login import LoginRepository
from src.schemas.login import LoginRequest
from src.services.signup import MSG_SERVER_ERROR
from src.utils.auth import TOKEN_TYPE, AuthUtils
from src.utils.exception import AppException

logger = logging.getLogger(__name__)

MSG_INVALID_CREDENTIALS = "Invalid username or password."
WWW_AUTHENTICATE = {"WWW-Authenticate": "Bearer"}


@cache
def dummy_hash() -> str:
    """A bcrypt hash with the real cost, checked when there is no real one (FR-4.3).

    Created once, on first use, so importing the module stays fast.
    """
    return AuthUtils.hash_password("dummy-password-for-constant-time-login")


class LoginService:
    def __init__(self):
        self._repo = LoginRepository()

    def authenticate(self, payload: LoginRequest) -> dict:
        username_normalized = payload.username.lower()

        try:
            user = self._repo.find_by_username_normalized(username_normalized)
        except PyMongoError as e:
            logger.error("Login failed: DB lookup error %s: username=%s", type(e).__name__, payload.username)
            raise AppException(MSG_SERVER_ERROR, status_code=500)

        stored_hash = user.get("password_hash") if user else None
        if isinstance(stored_hash, str):
            password_ok = AuthUtils.validate_hash_password(payload.password, stored_hash)
        else:
            # Same bcrypt work as a wrong password, so timing doesn't reveal which usernames exist.
            AuthUtils.validate_hash_password(payload.password, dummy_hash())
            password_ok = False

        if not password_ok:
            # One message for every case; the log doesn't say which case either (NFR-4).
            logger.warning("Login rejected: invalid credentials: username=%s", payload.username)
            raise AppException(MSG_INVALID_CREDENTIALS, status_code=401, headers=WWW_AUTHENTICATE)

        try:
            access_token = AuthUtils.create_access_token(user["id"], user["username"])
            _, _, expires_in = AuthUtils.jwt_settings()
        except (JWTError, ValueError) as e:
            logger.error("Login failed: token error %s: username=%s", type(e).__name__, payload.username)
            raise AppException(MSG_SERVER_ERROR, status_code=500)

        logger.info("Login succeeded: username=%s", user["username"])
        return {"access_token": access_token, "token_type": TOKEN_TYPE, "expires_in": expires_in}
