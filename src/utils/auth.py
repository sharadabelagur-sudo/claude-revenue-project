"""Password hashing (bcrypt) and JWT helpers (python-jose).

JWT settings are read from the environment on every call, so tests and ``.env`` loading order
don't matter: ``JWT_SECRET`` (required), ``JWT_ALGORITHM`` (default HS256) and
``JWT_EXPIRES_IN`` (seconds, default 3600).
"""

import os
from datetime import UTC, datetime, timedelta
from typing import Any

import bcrypt
from jose import jwt

BCRYPT_ROUNDS = 12
DEFAULT_JWT_ALGORITHM = "HS256"
DEFAULT_JWT_EXPIRES_IN = 3600
TOKEN_TYPE = "bearer"


class AuthUtils:
    @staticmethod
    def hash_password(plain: str) -> str:
        """Hash ``plain`` with bcrypt and a random salt. ``plain`` must be at most 72 UTF-8 bytes."""
        return bcrypt.hashpw(plain.encode("utf-8"), bcrypt.gensalt(rounds=BCRYPT_ROUNDS)).decode("utf-8")

    @staticmethod
    def validate_hash_password(plain: str, hashed: str) -> bool:
        """Return True when ``plain`` matches the bcrypt ``hashed`` value."""
        try:
            return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
        except ValueError:
            return False

    @staticmethod
    def jwt_settings() -> tuple[str, str, int]:
        """Return ``(secret, algorithm, expires_in)``. Raises ``ValueError`` if the config is unusable."""
        secret = os.getenv("JWT_SECRET", "").strip()
        if not secret:
            raise ValueError("JWT_SECRET is not set")
        algorithm = os.getenv("JWT_ALGORITHM", DEFAULT_JWT_ALGORITHM).strip() or DEFAULT_JWT_ALGORITHM
        try:
            expires_in = int(os.getenv("JWT_EXPIRES_IN", str(DEFAULT_JWT_EXPIRES_IN)))
        except ValueError:
            raise ValueError("JWT_EXPIRES_IN must be an integer number of seconds") from None
        if expires_in <= 0:
            raise ValueError("JWT_EXPIRES_IN must be positive")
        return secret, algorithm, expires_in

    @staticmethod
    def create_access_token(user_id: str, username: str) -> str:
        """Sign a JWT with ``sub`` = user id, ``username``, ``iat`` and ``exp``."""
        secret, algorithm, expires_in = AuthUtils.jwt_settings()
        now = datetime.now(UTC)
        claims = {
            "sub": user_id,
            "username": username,
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(seconds=expires_in)).timestamp()),
        }
        return jwt.encode(claims, secret, algorithm=algorithm)

    @staticmethod
    def decode_access_token(token: str) -> dict[str, Any]:
        """Verify the signature and expiry and return the claims. Raises ``jose.JWTError`` if invalid."""
        secret, algorithm, _ = AuthUtils.jwt_settings()
        return jwt.decode(token, secret, algorithms=[algorithm])
