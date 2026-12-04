"""Business logic for user registration."""

import logging
from datetime import UTC, datetime

from jose import JWTError
from pymongo.errors import DuplicateKeyError, PyMongoError

from src.repository.signup import SignupRepository
from src.schemas.signup import SignupRequest
from src.utils.auth import TOKEN_TYPE, AuthUtils
from src.utils.exception import AppException

logger = logging.getLogger(__name__)

BCRYPT_MAX_BYTES = 72
MSG_USERNAME_TAKEN = "Username is already taken."
MSG_PASSWORD_TOO_LONG = "Password is too long."
MSG_SERVER_ERROR = "Something went wrong. Please try again later."


class SignupService:
    def __init__(self):
        self._repo = SignupRepository()

    def register(self, payload: SignupRequest) -> dict:
        username = payload.username
        username_normalized = username.lower()

        if len(payload.password.encode("utf-8")) > BCRYPT_MAX_BYTES:
            logger.warning("Signup rejected: password over %d bytes: username=%s", BCRYPT_MAX_BYTES, username)
            raise AppException(MSG_PASSWORD_TOO_LONG, status_code=400)

        try:
            existing = self._repo.find_by_username_normalized(username_normalized)
        except PyMongoError as e:
            logger.error("Signup failed: DB lookup error %s: username=%s", type(e).__name__, username)
            raise AppException(MSG_SERVER_ERROR, status_code=500)
        if existing:
            logger.warning("Signup rejected: username taken: %s", username)
            raise AppException(MSG_USERNAME_TAKEN, status_code=409)

        try:
            password_hash = AuthUtils.hash_password(payload.password)
        except (ValueError, TypeError) as e:
            logger.error("Signup failed: hashing error %s: username=%s", type(e).__name__, username)
            raise AppException(MSG_SERVER_ERROR, status_code=500)

        # MongoDB stores milliseconds; truncate so the response matches the stored value.
        now = datetime.now(UTC)
        created_at = now.replace(microsecond=now.microsecond // 1000 * 1000)

        try:
            user_id = self._repo.insert({
                "username": username,
                "username_normalized": username_normalized,
                "password_hash": password_hash,
                "created_at": created_at,
            })
        except DuplicateKeyError:
            # A concurrent signup won the race; the unique index is the real guard.
            logger.warning("Signup rejected: username taken: %s", username)
            raise AppException(MSG_USERNAME_TAKEN, status_code=409)
        except PyMongoError as e:
            logger.error("Signup failed: DB insert error %s: username=%s", type(e).__name__, username)
            raise AppException(MSG_SERVER_ERROR, status_code=500)

        try:
            access_token = AuthUtils.create_access_token(user_id, username)
        except (JWTError, ValueError) as e:
            # The startup check makes this unlikely; the account exists, so the user can log in later.
            logger.error("Signup failed: token error %s: username=%s", type(e).__name__, username)
            raise AppException(MSG_SERVER_ERROR, status_code=500)

        logger.info("Signup succeeded: username=%s", username)
        return {
            "id": user_id,
            "username": username,
            "created_at": created_at,
            "access_token": access_token,
            "token_type": TOKEN_TYPE,
        }
