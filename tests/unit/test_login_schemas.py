"""Schema tests for LoginRequest / LoginResponse (spec 04 FR-3)."""

import pytest
from pydantic import ValidationError

from src.schemas.login import LoginRequest, LoginResponse


def test_username_is_trimmed() -> None:
    assert LoginRequest(username="  jane  ", password="x").username == "jane"


def test_password_is_not_trimmed() -> None:
    assert LoginRequest(username="jane", password="  pw  ").password == "  pw  "


@pytest.mark.parametrize("username", ["", "   ", "a" * 51])
def test_invalid_username_rejected(username: str) -> None:
    with pytest.raises(ValidationError):
        LoginRequest(username=username, password="x")


@pytest.mark.parametrize("password", ["", "a" * 129])
def test_invalid_password_rejected(password: str) -> None:
    with pytest.raises(ValidationError):
        LoginRequest(username="jane", password=password)


def test_looser_than_signup() -> None:
    # Values signup would reject (short, odd characters) still reach authentication and get a 401.
    LoginRequest(username="a@b c", password="short")


def test_limits_are_inclusive() -> None:
    LoginRequest(username="a" * 50, password="a" * 128)


def test_extra_field_rejected() -> None:
    with pytest.raises(ValidationError):
        LoginRequest(username="jane", password="x", role="admin")


@pytest.mark.parametrize("field", ["username", "password"])
def test_non_string_rejected(field: str) -> None:
    data = {"username": "jane", "password": "x", field: 123}
    with pytest.raises(ValidationError):
        LoginRequest(**data)


def test_response_shape() -> None:
    response = LoginResponse(access_token="t", expires_in=3600)
    assert response.model_dump() == {"access_token": "t", "token_type": "bearer", "expires_in": 3600}
