"""Request and response models for ``POST /api/login`` (spec 04 FR-3)."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class LoginRequest(BaseModel):
    """Deliberately looser than ``SignupRequest``: a value that could never have been registered
    simply fails authentication with 401, so the registration format rules are not revealed (§3.1).
    The upper limits only cap the work per request."""

    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=1, max_length=50)
    password: str = Field(min_length=1, max_length=128)  # not trimmed

    @field_validator("username", mode="before")
    @classmethod
    def strip_username(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
