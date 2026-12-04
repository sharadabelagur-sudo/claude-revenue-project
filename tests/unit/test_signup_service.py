"""Unit tests for SignupService (spec 03 §8). The repository is a MagicMock; hashing is patched."""

from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest
from pymongo.errors import DuplicateKeyError, ServerSelectionTimeoutError

from src.schemas.signup import SignupRequest
from src.services.signup import SignupService
from src.utils.auth import AuthUtils
from src.utils.exception import AppException

PASSWORD = "Secret123"
FAKE_HASH = "$2b$12$fakehashfakehashfakehashfakehashfakehashfakehashfake"


@pytest.fixture
def service() -> SignupService:
    svc = SignupService()
    svc._repo = MagicMock()
    svc._repo.find_by_username_normalized.return_value = None
    svc._repo.insert.return_value = "6740c0ffee0000000000abcd"
    return svc


@pytest.fixture(autouse=True)
def fake_hash():
    with patch("src.services.signup.AuthUtils.hash_password", return_value=FAKE_HASH) as mock:
        yield mock


def request(username: str = "Jane_Doe", password: str = PASSWORD) -> SignupRequest:
    return SignupRequest(username=username, password=password)


def test_happy_path_inserts_hash_not_password(service: SignupService, fake_hash: MagicMock) -> None:
    result = service.register(request())

    fake_hash.assert_called_once_with(PASSWORD)
    document = service._repo.insert.call_args.args[0]
    assert document["username"] == "Jane_Doe"
    assert document["username_normalized"] == "jane_doe"
    assert document["password_hash"] == FAKE_HASH
    assert "password" not in document
    assert isinstance(document["created_at"], datetime)
    assert {k: result[k] for k in ("id", "username", "created_at")} == \
        {"id": "6740c0ffee0000000000abcd", "username": "Jane_Doe", "created_at": document["created_at"]}
    assert result["token_type"] == "bearer"


def test_happy_path_returns_signed_token(service: SignupService) -> None:
    result = service.register(request())

    claims = AuthUtils.decode_access_token(result["access_token"])
    assert claims["sub"] == "6740c0ffee0000000000abcd"
    assert claims["username"] == "Jane_Doe"
    assert claims["exp"] - claims["iat"] == 3600
    assert PASSWORD not in result["access_token"] and FAKE_HASH not in str(claims)


def test_token_error_is_500(service: SignupService, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("JWT_SECRET")

    with pytest.raises(AppException) as exc:
        service.register(request())

    assert exc.value.status_code == 500
    assert exc.value.message == "Something went wrong. Please try again later."


def test_no_token_issued_when_signup_fails(service: SignupService) -> None:
    service._repo.find_by_username_normalized.return_value = {"_id": "x"}

    with patch("src.services.signup.AuthUtils.create_access_token") as create_token:
        with pytest.raises(AppException):
            service.register(request())

    create_token.assert_not_called()


def test_lookup_is_lowercased_and_response_keeps_case(service: SignupService) -> None:
    result = service.register(request("MiXeD.Case"))

    service._repo.find_by_username_normalized.assert_called_once_with("mixed.case")
    assert result["username"] == "MiXeD.Case"


def test_duplicate_found_by_precheck_is_409(service: SignupService) -> None:
    service._repo.find_by_username_normalized.return_value = {"_id": "x"}

    with pytest.raises(AppException) as exc:
        service.register(request())

    assert exc.value.status_code == 409
    assert exc.value.message == "Username is already taken."
    service._repo.insert.assert_not_called()


def test_duplicate_key_on_insert_is_409(service: SignupService) -> None:
    service._repo.insert.side_effect = DuplicateKeyError("E11000 duplicate key")

    with pytest.raises(AppException) as exc:
        service.register(request())

    assert exc.value.status_code == 409


@pytest.mark.parametrize("method", ["find_by_username_normalized", "insert"])
def test_pymongo_error_is_500_without_password(service: SignupService, method: str) -> None:
    getattr(service._repo, method).side_effect = ServerSelectionTimeoutError(f"boom {PASSWORD}")

    with pytest.raises(AppException) as exc:
        service.register(request())

    assert exc.value.status_code == 500
    assert PASSWORD not in exc.value.message
    assert exc.value.message == "Something went wrong. Please try again later."


def test_hashing_error_is_500(service: SignupService, fake_hash: MagicMock) -> None:
    fake_hash.side_effect = ValueError("bcrypt failure")

    with pytest.raises(AppException) as exc:
        service.register(request())

    assert exc.value.status_code == 500
    service._repo.insert.assert_not_called()


def test_app_exception_from_repo_is_not_rewrapped(service: SignupService) -> None:
    original = AppException("not connected", status_code=503)
    service._repo.find_by_username_normalized.side_effect = original

    with pytest.raises(AppException) as exc:
        service.register(request())

    assert exc.value is original


def test_password_over_72_bytes_is_400(service: SignupService) -> None:
    password = "é" * 40  # 40 characters, 80 UTF-8 bytes

    with pytest.raises(AppException) as exc:
        service.register(request(password=password))

    assert exc.value.status_code == 400
    assert exc.value.message == "Password is too long."
    service._repo.find_by_username_normalized.assert_not_called()


def test_password_of_exactly_72_bytes_is_accepted(service: SignupService) -> None:
    service.register(request(password="a" * 72))

    service._repo.insert.assert_called_once()
