"""Unit tests for EmbeddingClient (spec 07 FR-5). ``openai.OpenAI`` is patched: no network."""

import logging
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import numpy
import openai
import pytest

from src.utils import embeddings as embeddings_module
from src.utils.embeddings import EmbeddingClient, EmbeddingError, EmbeddingUnavailableError

KEY = "sk-test-SECRET-KEY-5b7f"
OPENAI_DETAIL = "OPENAI-DETAIL-SENTINEL"


def response_for(texts: list[str], *, reverse: bool = False, drop: int = 0, dimension: int = 4):
    data = [SimpleNamespace(index=i, embedding=[float(i)] * dimension) for i in range(len(texts) - drop)]
    if reverse:
        data.reverse()
    return SimpleNamespace(data=data, usage=SimpleNamespace(total_tokens=7 * len(texts)))


@pytest.fixture
def fake_openai(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    client = MagicMock()
    client.embeddings.create.side_effect = lambda model, input, encoding_format: response_for(input)
    factory = MagicMock(return_value=client)
    monkeypatch.setattr(embeddings_module.openai, "OpenAI", factory)
    return factory


def test_batches_order_and_float32(fake_openai: MagicMock) -> None:
    client = fake_openai.return_value
    client.embeddings.create.side_effect = lambda model, input, encoding_format: response_for(input, reverse=True)
    vectors = EmbeddingClient().embed([f"t{i}" for i in range(5)], batch_size=2)

    assert client.embeddings.create.call_count == 3
    assert [len(c.kwargs["input"]) for c in client.embeddings.create.call_args_list] == [2, 2, 1]
    assert all(c.kwargs["encoding_format"] == "float" for c in client.embeddings.create.call_args_list)
    assert [v[0] for v in vectors] == [0.0, 1.0, 0.0, 1.0, 0.0]  # re-ordered by index within each batch
    assert all(v.dtype == numpy.float32 for v in vectors)
    fake_openai.assert_called_once_with(api_key=KEY, timeout=30.0, max_retries=2)


def batch_lengths(factory: MagicMock) -> list[int]:
    return [len(c.kwargs["input"]) for c in factory.return_value.embeddings.create.call_args_list]


def test_token_budget_splits_batches(fake_openai: MagicMock) -> None:  # spec 08 FR-5.1
    vectors = EmbeddingClient().embed([f"t{i}" for i in range(5)], batch_size=10,
                                      token_counts=[40, 40, 30, 50, 30], max_batch_tokens=100)
    assert batch_lengths(fake_openai) == [2, 2, 1]  # 80 | 30+50 | 30 (closed before passing 100)
    assert len(vectors) == 5


def test_token_budget_and_batch_size_both_apply(fake_openai: MagicMock) -> None:
    EmbeddingClient().embed([f"t{i}" for i in range(5)], batch_size=2, token_counts=[1] * 5, max_batch_tokens=100)
    assert batch_lengths(fake_openai) == [2, 2, 1]


def test_text_over_budget_is_sent_alone(fake_openai: MagicMock) -> None:
    EmbeddingClient().embed(["a", "b", "c"], token_counts=[10, 500, 10], max_batch_tokens=100)
    assert batch_lengths(fake_openai) == [1, 1, 1]


def test_budget_exactly_reached_stays_in_one_batch(fake_openai: MagicMock) -> None:
    EmbeddingClient().embed(["a", "b"], token_counts=[50, 50], max_batch_tokens=100)
    assert batch_lengths(fake_openai) == [2]


def test_token_counts_without_budget_batches_by_count(fake_openai: MagicMock) -> None:
    EmbeddingClient().embed(["a", "b", "c"], batch_size=2, token_counts=[10_000] * 3)
    assert batch_lengths(fake_openai) == [2, 1]


def test_mismatched_token_counts_fail_before_any_call(fake_openai: MagicMock) -> None:
    with pytest.raises(EmbeddingError, match="unexpected embedding input"):
        EmbeddingClient().embed(["a", "b"], token_counts=[1], max_batch_tokens=100)
    fake_openai.assert_not_called()


def test_client_is_created_once(fake_openai: MagicMock) -> None:
    client = EmbeddingClient()
    client.embed(["a"])
    client.embed(["b"])
    fake_openai.assert_called_once()


def test_empty_input_makes_no_call(fake_openai: MagicMock) -> None:
    assert EmbeddingClient().embed([]) == []
    fake_openai.assert_not_called()


@pytest.mark.parametrize("value", [None, "", "   "])
def test_missing_key_fails_before_any_call(fake_openai: MagicMock, monkeypatch: pytest.MonkeyPatch,
                                           value: str | None) -> None:
    if value is None:
        monkeypatch.delenv("OPENAI_API_KEY")
    else:
        monkeypatch.setenv("OPENAI_API_KEY", value)
    with pytest.raises(EmbeddingError, match="not configured"):
        EmbeddingClient().embed(["a"])
    fake_openai.assert_not_called()


def test_model_from_env_with_default(fake_openai: MagicMock, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_EMBEDDINGS_MODEL", "text-embedding-3-large")
    client = EmbeddingClient()
    client.embed(["a"])
    assert fake_openai.return_value.embeddings.create.call_args.kwargs["model"] == "text-embedding-3-large"
    monkeypatch.delenv("OPENAI_EMBEDDINGS_MODEL")
    assert client.model == "text-embedding-3-small"


def test_wrong_vector_count(fake_openai: MagicMock) -> None:
    fake_openai.return_value.embeddings.create.side_effect = (
        lambda model, input, encoding_format: response_for(input, drop=1))
    with pytest.raises(EmbeddingError, match="unexpected embedding response"):
        EmbeddingClient().embed(["a", "b"])


def _status_error(cls: type[openai.APIStatusError], status: int) -> openai.APIStatusError:
    request = httpx.Request("POST", "https://api.openai.com/v1/embeddings")
    response = httpx.Response(status, request=request, json={"error": {"message": OPENAI_DETAIL + KEY}})
    return cls(OPENAI_DETAIL + KEY, response=response, body=None)


def _request() -> httpx.Request:
    return httpx.Request("POST", "https://api.openai.com/v1/embeddings")


@pytest.mark.parametrize(("error", "expected"), [
    (lambda: openai.APIConnectionError(message=OPENAI_DETAIL, request=_request()), EmbeddingUnavailableError),
    (lambda: openai.APITimeoutError(request=_request()), EmbeddingUnavailableError),
    (lambda: _status_error(openai.RateLimitError, 429), EmbeddingUnavailableError),
    (lambda: _status_error(openai.InternalServerError, 500), EmbeddingUnavailableError),
    (lambda: _status_error(openai.AuthenticationError, 401), EmbeddingError),
    (lambda: _status_error(openai.PermissionDeniedError, 403), EmbeddingError),
    (lambda: _status_error(openai.BadRequestError, 400), EmbeddingError),
    (lambda: _status_error(openai.NotFoundError, 404), EmbeddingError),
    (lambda: openai.OpenAIError(OPENAI_DETAIL), EmbeddingError),
])
def test_error_mapping_never_leaks_details(fake_openai: MagicMock, caplog: pytest.LogCaptureFixture,
                                           error, expected: type[EmbeddingError]) -> None:
    fake_openai.return_value.embeddings.create.side_effect = error()
    with caplog.at_level(logging.DEBUG), pytest.raises(EmbeddingError) as info:
        EmbeddingClient().embed(["some secret chunk text"])
    assert type(info.value) is expected
    assert info.value.__cause__ is None and info.value.__suppress_context__
    for leaked in (OPENAI_DETAIL, KEY, "some secret chunk text"):
        assert leaked not in str(info.value)
        assert leaked not in caplog.text


def test_success_logs_counts_not_texts(fake_openai: MagicMock, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        EmbeddingClient().embed(["private words"])
    assert "inputs=1" in caplog.text and "tokens=7" in caplog.text
    assert "private words" not in caplog.text and KEY not in caplog.text
