"""Schema tests for SignupRequest / SignupResponse (spec 03 FR-3)."""

import pytest
from pydantic import ValidationError

from src.schemas.signup import SignupRequest, SignupResponse

PASSWORD = "Secret123"


def test_username_is_trimmed() -> None:
    assert SignupRequest(username="  bob  ", password=PASSWORD).username == "bob"


def test_length_is_checked_after_trimming() -> None:
    with pytest.raises(ValidationError):
        SignupRequest(username="  ab  ", password=PASSWORD)


@pytest.mark.parametrize("username", ["abc", "a" * 50, "jane_doe", "j.d-1", "A_B.C-9"])
def test_valid_usernames(username: str) -> None:
    assert SignupRequest(username=username, password=PASSWORD).username == username


@pytest.mark.parametrize("username", ["", "ab", "a" * 51, "jane doe", "jane@doe", "jäne", "jane!"])
def test_invalid_usernames(username: str) -> None:
    with pytest.raises(ValidationError):
        SignupRequest(username=username, password=PASSWORD)


def test_password_is_not_trimmed() -> None:
    assert SignupRequest(username="bob", password="  Secret123  ").password == "  Secret123  "


@pytest.mark.parametrize("password", ["", "short12", "a" * 73])
def test_invalid_password_lengths(password: str) -> None:
    with pytest.raises(ValidationError):
        SignupRequest(username="bob", password=password)


@pytest.mark.parametrize("password", ["a" * 8, "a" * 72])
def test_password_length_bounds(password: str) -> None:
    assert SignupRequest(username="bob", password=password).password == password


@pytest.mark.parametrize("missing", ["username", "password"])
def test_missing_fields_rejected(missing: str) -> None:
    data = {"username": "bob", "password": PASSWORD}
    del data[missing]
    with pytest.raises(ValidationError):
        SignupRequest(**data)


def test_extra_field_is_forbidden() -> None:
    with pytest.raises(ValidationError):
        SignupRequest(username="bob", password=PASSWORD, role="admin")


def test_response_has_no_internal_fields() -> None:
    # Spec 03 FR-3.2: signup also returns the JWT (FR-4.10); never the password, its hash or ``_id``.
    fields = set(SignupResponse.model_fields)
    assert fields == {"id", "username", "created_at", "access_token", "token_type"}
    assert not fields & {"_id", "password", "password_hash", "hashed_password", "username_normalized"}
