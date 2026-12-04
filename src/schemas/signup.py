"""Request and response models for ``POST /api/signup``."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class SignupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=3, max_length=50, pattern=r"^[A-Za-z0-9_.-]+$")
    # Not trimmed. The 72-byte bcrypt limit is checked in the service (non-ASCII can exceed it).
    password: str = Field(min_length=8, max_length=72)

    @field_validator("username", mode="before")
    @classmethod
    def strip_username(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value


class SignupResponse(BaseModel):
    id: str
    username: str
    created_at: datetime
    # Same shape as the login response, so the frontend stores both the same way (spec 03 §3.2).
    access_token: str
    token_type: str = "bearer"
