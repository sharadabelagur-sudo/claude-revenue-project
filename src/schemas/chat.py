"""Request and response models for ``POST /api/chat`` (spec 11 FR-8).

``repr=False`` keeps the question and answer out of ``repr()``, tracebacks and validation logs.
"""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

MAX_QUESTION_LENGTH = 2000  # same as the frontend's limit (spec 10 FR-4.3)


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=MAX_QUESTION_LENGTH, repr=False)

    @field_validator("question", mode="before")
    @classmethod
    def strip_question(cls, value: Any) -> Any:
        # Whitespace-only counts as empty: strip first, then min_length applies.
        return value.strip() if isinstance(value, str) else value


class ChatResponse(BaseModel):
    success: bool = True
    answer: str = Field(min_length=1, repr=False)
