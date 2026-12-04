"""Spec 11 §7.2: ``ChatRequest`` / ``ChatResponse`` (FR-8)."""

import pytest
from pydantic import ValidationError

from src.schemas.chat import MAX_QUESTION_LENGTH, ChatRequest, ChatResponse

SENTINEL = "SCHEMA-SENTINEL-2f8b"


def test_ut_csch_01_valid() -> None:
    assert ChatRequest(question="hi").question == "hi"


def test_ut_csch_02_stripped() -> None:
    assert ChatRequest(question="  hi \n").question == "hi"


def test_ut_csch_03_missing() -> None:
    with pytest.raises(ValidationError):
        ChatRequest()


@pytest.mark.parametrize("value", ["", "   ", "\n\t"])
def test_ut_csch_04_empty_or_whitespace(value: str) -> None:
    with pytest.raises(ValidationError):
        ChatRequest(question=value)


def test_ut_csch_05_length_bounds() -> None:
    assert MAX_QUESTION_LENGTH == 2000
    assert len(ChatRequest(question="a" * 2000).question) == 2000
    with pytest.raises(ValidationError):
        ChatRequest(question="a" * 2001)
    assert len(ChatRequest(question="  " + "a" * 2000 + "  ").question) == 2000


@pytest.mark.parametrize("value", [123, None, ["a"], {"a": 1}])
def test_ut_csch_06_wrong_types(value) -> None:
    with pytest.raises(ValidationError):
        ChatRequest(question=value)


def test_ut_csch_07_extra_field() -> None:
    with pytest.raises(ValidationError):
        ChatRequest.model_validate({"question": "hi", "history": []})


def test_ut_csch_08_repr_hides_text() -> None:
    assert SENTINEL not in repr(ChatRequest(question=SENTINEL))
    assert SENTINEL not in repr(ChatResponse(answer=SENTINEL))


def test_ut_csch_09_response() -> None:
    assert ChatResponse(answer="a").model_dump() == {"success": True, "answer": "a"}
    with pytest.raises(ValidationError):
        ChatResponse(answer="")
