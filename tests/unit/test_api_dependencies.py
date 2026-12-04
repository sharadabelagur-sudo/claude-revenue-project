"""Unit tests for src/api/dependencies.py (spec 06 FR-2.3, FR-3)."""

import time
from types import SimpleNamespace

import pytest
from fastapi.security import HTTPAuthorizationCredentials
from jose import jwt

from src.api.dependencies import get_current_user_id, limit_request_size
from src.services.upload import MAX_REQUEST_BYTES
from src.utils.auth import AuthUtils
from src.utils.exception import AppException


def bearer(token: str, scheme: str = "Bearer") -> HTTPAuthorizationCredentials:
    return HTTPAuthorizationCredentials(scheme=scheme, credentials=token)


def signed(claims: dict, secret: str | None = None) -> str:
    real_secret, algorithm, _ = AuthUtils.jwt_settings()
    return jwt.encode(claims, secret or real_secret, algorithm=algorithm)


def assert_401(credentials) -> None:
    with pytest.raises(AppException) as info:
        get_current_user_id(credentials)
    assert info.value.status_code == 401
    assert info.value.message == "Authentication required."
    assert info.value.headers == {"WWW-Authenticate": "Bearer"}


def test_valid_token_returns_sub() -> None:
    assert get_current_user_id(bearer(AuthUtils.create_access_token("user-1", "jane"))) == "user-1"


def test_missing_credentials() -> None:
    assert_401(None)


def test_non_bearer_scheme() -> None:
    assert_401(bearer(AuthUtils.create_access_token("user-1", "jane"), scheme="Basic"))


def test_expired_token() -> None:
    now = int(time.time())
    assert_401(bearer(signed({"sub": "user-1", "iat": now - 7200, "exp": now - 3600})))


def test_forged_token() -> None:
    assert_401(bearer(signed({"sub": "user-1", "exp": int(time.time()) + 600}, secret="attacker-secret")))


def test_malformed_token() -> None:
    assert_401(bearer("not.a.jwt"))


@pytest.mark.parametrize("claims", [{}, {"sub": ""}, {"sub": 123}, {"sub": None}])
def test_token_without_usable_sub(claims: dict) -> None:
    assert_401(bearer(signed({**claims, "exp": int(time.time()) + 600})))


def request_with(headers: dict[str, str]) -> SimpleNamespace:
    return SimpleNamespace(headers=headers, url=SimpleNamespace(path="/api/upload"))


def size_status(headers: dict[str, str]) -> int:
    with pytest.raises(AppException) as info:
        limit_request_size(request_with(headers))
    return info.value.status_code


def test_no_content_length_is_411() -> None:
    assert size_status({}) == 411


def test_bad_content_length_is_411() -> None:
    assert size_status({"content-length": "lots"}) == 411


def test_over_limit_is_413() -> None:
    assert size_status({"content-length": str(MAX_REQUEST_BYTES + 1)}) == 413


@pytest.mark.parametrize("length", [0, 100, MAX_REQUEST_BYTES])
def test_under_limit_passes(length: int) -> None:
    limit_request_size(request_with({"content-length": str(length)}))


# --- get_current_username (spec 11 FR-9.2) ---------------------------------------------------

from src.api.dependencies import get_current_username  # noqa: E402


def assert_username_401(credentials) -> None:
    with pytest.raises(AppException) as info:
        get_current_username(credentials)
    assert info.value.status_code == 401
    assert info.value.message == "Authentication required."
    assert info.value.headers == {"WWW-Authenticate": "Bearer"}


def test_ut_dep_u1_valid_token_returns_username() -> None:
    assert get_current_username(bearer(AuthUtils.create_access_token("id1", "alice"))) == "alice"


def test_ut_dep_u2_missing_or_non_bearer() -> None:
    assert_username_401(None)
    assert_username_401(bearer(AuthUtils.create_access_token("id1", "alice"), scheme="Basic"))


def test_ut_dep_u3_bad_signature_expired_malformed() -> None:
    now = int(time.time())
    assert_username_401(bearer(signed({"sub": "id1", "username": "alice", "exp": now + 600}, secret="attacker")))
    assert_username_401(bearer(signed({"sub": "id1", "username": "alice", "iat": now - 7200, "exp": now - 3600})))
    assert_username_401(bearer("not.a.jwt"))


@pytest.mark.parametrize("claims", [{}, {"username": ""}, {"username": 123}, {"username": None}])
def test_ut_dep_u4_token_without_usable_username(claims: dict, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level("WARNING"):
        assert_username_401(bearer(signed({"sub": "id1", **claims, "exp": int(time.time()) + 600})))
    assert "token has no username" in caplog.text


def test_ut_dep_u5_token_never_logged(caplog: pytest.LogCaptureFixture) -> None:
    now = int(time.time())
    tokens = [
        AuthUtils.create_access_token("id1", "alice"),
        signed({"sub": "id1", "username": "alice", "exp": now + 600}, secret="attacker"),
        signed({"sub": "id1", "exp": now + 600}),
        "not.a.jwt",
    ]
    with caplog.at_level("DEBUG"):
        for token in tokens:
            try:
                get_current_username(bearer(token))
            except AppException:
                pass
    for token in tokens:
        assert token not in caplog.text


# --- get_current_user (spec 13 FR-8.1) ---------------------------------------------------------

from src.api import dependencies as dependencies_module  # noqa: E402
from src.api.dependencies import CurrentUser, get_current_user  # noqa: E402


def test_ut_dep_u7_returns_both_claims() -> None:
    user = get_current_user(bearer(AuthUtils.create_access_token("id1", "alice")))
    assert user == CurrentUser(user_id="id1", username="alice")


@pytest.mark.parametrize("claims", [
    {"username": "alice"}, {"sub": "", "username": "alice"}, {"sub": 1, "username": "alice"},
    {"sub": "id1"}, {"sub": "id1", "username": ""}, {"sub": "id1", "username": None},
])
def test_ut_dep_u8_missing_claim_is_401(claims: dict) -> None:
    with pytest.raises(AppException) as info:
        get_current_user(bearer(signed({**claims, "exp": int(time.time()) + 600})))
    assert info.value.status_code == 401 and info.value.headers == {"WWW-Authenticate": "Bearer"}


def test_ut_dep_u9_decoded_once(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []
    real = dependencies_module._decode_claims
    monkeypatch.setattr(dependencies_module, "_decode_claims", lambda c: calls.append(1) or real(c))
    get_current_user(bearer(AuthUtils.create_access_token("id1", "alice")))
    assert calls == [1]
    with pytest.raises(AppException):
        get_current_user(None)
