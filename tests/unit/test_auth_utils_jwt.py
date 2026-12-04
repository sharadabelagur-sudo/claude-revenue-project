"""AuthUtils JWT helpers (signup API spec 03 FR-4.10, FR-7.2)."""

import time

import pytest
from jose import JWTError, jwt

from src.utils.auth import AuthUtils


def test_round_trip() -> None:
    claims = AuthUtils.decode_access_token(AuthUtils.create_access_token("abc123", "jane"))
    assert claims["sub"] == "abc123"
    assert claims["username"] == "jane"
    assert claims["exp"] > time.time()


def test_expiry_follows_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JWT_EXPIRES_IN", "60")
    claims = AuthUtils.decode_access_token(AuthUtils.create_access_token("abc123", "jane"))
    assert claims["exp"] - claims["iat"] == 60


def test_tampered_or_foreign_token_is_rejected() -> None:
    forged = jwt.encode({"sub": "abc123", "exp": time.time() + 60}, "another-secret", algorithm="HS256")
    with pytest.raises(JWTError):
        AuthUtils.decode_access_token(forged)


def test_expired_token_is_rejected() -> None:
    expired = jwt.encode({"sub": "abc123", "exp": int(time.time()) - 10},
                         "test-jwt-secret-not-for-production", algorithm="HS256")
    with pytest.raises(JWTError):
        AuthUtils.decode_access_token(expired)


@pytest.mark.parametrize(("name", "value"), [
    ("JWT_SECRET", ""),
    ("JWT_SECRET", "   "),
    ("JWT_EXPIRES_IN", "soon"),
    ("JWT_EXPIRES_IN", "0"),
])
def test_bad_config_raises_value_error(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError):
        AuthUtils.jwt_settings()


def test_error_message_never_contains_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JWT_EXPIRES_IN", "bad")
    with pytest.raises(ValueError) as exc:
        AuthUtils.jwt_settings()
    assert "test-jwt-secret" not in str(exc.value)
