"""Unit tests for LoginService (spec 04 §7). The repository is a MagicMock; bcrypt is real but low-cost."""

from unittest.mock import MagicMock, patch

import bcrypt
import pytest
from jose import JWTError
from pymongo.errors import ServerSelectionTimeoutError

from src.schemas.login import LoginRequest
from src.services import login as login_module
from src.services.login import MSG_INVALID_CREDENTIALS, LoginService
from src.utils.auth import AuthUtils
from src.utils.exception import AppException

PASSWORD = "Secret123"
USER_ID = "6740c0ffee0000000000abcd"
# Cost 4 keeps the tests fast; validate_hash_password reads the cost from the hash itself.
STORED_HASH = bcrypt.hashpw(PASSWORD.encode(), bcrypt.gensalt(rounds=4)).decode()
DUMMY = bcrypt.hashpw(b"dummy", bcrypt.gensalt(rounds=4)).decode()
REAL_DUMMY_HASH = login_module.dummy_hash  # captured before the autouse patch replaces it


@pytest.fixture(autouse=True)
def fast_dummy_hash():
    with patch.object(login_module, "dummy_hash", return_value=DUMMY):
        yield


@pytest.fixture
def service() -> LoginService:
    svc = LoginService()
    svc._repo = MagicMock()
    svc._repo.find_by_username_normalized.return_value = {
        "id": USER_ID, "username": "Jane_Doe", "password_hash": STORED_HASH,
    }
    return svc


def request(username: str = "Jane_Doe", password: str = PASSWORD) -> LoginRequest:
    return LoginRequest(username=username, password=password)


def assert_invalid_credentials(service: LoginService, payload: LoginRequest) -> AppException:
    with pytest.raises(AppException) as exc:
        service.authenticate(payload)
    assert exc.value.status_code == 401
    assert exc.value.message == MSG_INVALID_CREDENTIALS
    assert exc.value.headers == {"WWW-Authenticate": "Bearer"}
    return exc.value


def test_happy_path_returns_signed_token(service: LoginService) -> None:
    result = service.authenticate(request())

    assert set(result) == {"access_token", "token_type", "expires_in"}
    assert result["token_type"] == "bearer"
    assert result["expires_in"] == 3600
    claims = AuthUtils.decode_access_token(result["access_token"])
    assert claims["sub"] == USER_ID
    assert claims["username"] == "Jane_Doe"


def test_token_uses_stored_id_and_username(service: LoginService) -> None:
    with patch("src.services.login.AuthUtils.create_access_token", return_value="tok") as create:
        service.authenticate(request("JANE_DOE"))
    create.assert_called_once_with(USER_ID, "Jane_Doe")


def test_lookup_is_lowercased(service: LoginService) -> None:
    service.authenticate(request("MiXeD.Case"))
    service._repo.find_by_username_normalized.assert_called_once_with("mixed.case")


def test_unknown_user_is_401_and_still_checks_a_hash(service: LoginService) -> None:
    service._repo.find_by_username_normalized.return_value = None

    with patch("src.services.login.AuthUtils.validate_hash_password", return_value=False) as check:
        assert_invalid_credentials(service, request())

    check.assert_called_once_with(PASSWORD, DUMMY)


def test_wrong_password_is_401_with_same_message(service: LoginService) -> None:
    assert_invalid_credentials(service, request(password="Wrong-pass"))


@pytest.mark.parametrize("password", [PASSWORD.lower(), PASSWORD + " ", " " + PASSWORD])
def test_password_is_case_sensitive_and_not_trimmed(service: LoginService, password: str) -> None:
    assert_invalid_credentials(service, request(password=password))


@pytest.mark.parametrize("stored", [None, 123, ""])
def test_missing_or_unusable_hash_is_401(service: LoginService, stored) -> None:
    service._repo.find_by_username_normalized.return_value = {"id": USER_ID, "username": "x", "password_hash": stored}
    assert_invalid_credentials(service, request())


def test_password_over_72_bytes_is_401_not_500(service: LoginService) -> None:
    assert_invalid_credentials(service, request(password="a" * 100))


def test_pymongo_error_is_500_without_password(service: LoginService) -> None:
    service._repo.find_by_username_normalized.side_effect = ServerSelectionTimeoutError(f"boom {PASSWORD}")

    with pytest.raises(AppException) as exc:
        service.authenticate(request())

    assert exc.value.status_code == 500
    assert exc.value.message == "Something went wrong. Please try again later."
    assert PASSWORD not in exc.value.message


@pytest.mark.parametrize("error", [JWTError("bad"), ValueError("JWT_SECRET is not set")])
def test_token_error_is_500(service: LoginService, error: Exception) -> None:
    with patch("src.services.login.AuthUtils.create_access_token", side_effect=error):
        with pytest.raises(AppException) as exc:
            service.authenticate(request())
    assert exc.value.status_code == 500


def test_no_token_on_failure(service: LoginService) -> None:
    with patch("src.services.login.AuthUtils.create_access_token") as create:
        with pytest.raises(AppException):
            service.authenticate(request(password="Wrong-pass"))
    create.assert_not_called()


def test_app_exception_from_repo_is_not_rewrapped(service: LoginService) -> None:
    original = AppException("not connected", status_code=503)
    service._repo.find_by_username_normalized.side_effect = original

    with pytest.raises(AppException) as exc:
        service.authenticate(request())

    assert exc.value is original


def test_logs_never_contain_password_or_token(service: LoginService, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level("DEBUG"):
        token = service.authenticate(request())["access_token"]
        with pytest.raises(AppException):
            service.authenticate(request(password="Wrong-pass-sentinel"))

    assert PASSWORD not in caplog.text
    assert "Wrong-pass-sentinel" not in caplog.text
    assert token not in caplog.text
    assert STORED_HASH not in caplog.text


def test_real_dummy_hash_uses_production_cost() -> None:
    hashed = REAL_DUMMY_HASH()
    assert hashed.startswith("$2b$12$")
    assert REAL_DUMMY_HASH() is hashed  # created once, then cached
