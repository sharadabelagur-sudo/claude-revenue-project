"""Unit tests for ``LLMClient`` (spec 09 FR-4.2). The OpenAI client is a fake; no network."""

import logging
import httpx
import openai
import pytest

from src.utils import llm
from src.utils.llm import DEFAULT_KG_MODEL, LLMClient, LLMError, LLMUnavailableError

SECRET_PROMPT = "PROMPT-SENTINEL-55ef"
SECRET_ANSWER = "ANSWER-SENTINEL-77ab"


class FakeOpenAI:
    """Stands in for ``openai.OpenAI``: records the low-level ``post`` call and returns or raises."""

    def __init__(self, outcome) -> None:
        self.outcome = outcome
        self.path: str | None = None
        self.cast_to = None
        self.kwargs: dict = {}

    def post(self, path: str, *, cast_to, body: dict):
        self.path, self.cast_to, self.kwargs = path, cast_to, body
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome


def response(content: str | None, finish: str = "stop") -> httpx.Response:
    return httpx.Response(200, json={
        "choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": finish}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
    }, request=_request())


def client_with(outcome) -> tuple[LLMClient, FakeOpenAI]:
    fake = FakeOpenAI(outcome)
    client = LLMClient()
    client._client = fake
    return client, fake


def _request() -> httpx.Request:
    return httpx.Request("POST", "https://api.openai.com/v1/chat/completions")


def test_request_arguments(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_KG_MODEL", raising=False)
    client, completions = client_with(response('{"nodes": []}'))
    assert client.complete_json("sys", "usr", max_tokens=123) == '{"nodes": []}'
    assert completions.kwargs == {
        "model": DEFAULT_KG_MODEL, "temperature": 0, "response_format": {"type": "json_object"},
        "max_completion_tokens": 123,
        "messages": [{"role": "system", "content": "sys"}, {"role": "user", "content": "usr"}],
    }


def test_uses_low_level_post_to_chat_completions() -> None:
    client, fake = client_with(response("{}"))
    client.complete_json("s", "u", max_tokens=1)
    assert (fake.path, fake.cast_to) == ("/chat/completions", httpx.Response)


def test_typed_chat_resource_not_imported() -> None:
    # Importing openai.resources.chat loads the native ``jiter`` module, which Windows Application
    # Control can block (every KG window then failed with ImportError). The client must not need it.
    import subprocess
    import sys
    code = (
        "import sys, httpx, openai\n"
        "from src.utils.llm import LLMClient\n"
        "c = LLMClient()\n"
        "class Fake:\n"
        "    def post(self, path, *, cast_to, body):\n"
        "        return httpx.Response(200, json={'choices': [{'message': {'content': '{}'}}]},\n"
        "                              request=httpx.Request('POST', 'https://x'))\n"
        "c._client = Fake()\n"
        "assert c.complete_json('s', 'u', max_tokens=1) == '{}'\n"
        "print('jiter' in sys.modules, 'openai.resources.chat.completions.completions' in sys.modules)\n"
    )
    from pathlib import Path
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                            cwd=Path(__file__).resolve().parents[2])
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["False", "False"]


@pytest.mark.parametrize("error", [
    ImportError("DLL load failed while importing jiter", name="jiter"),
    OSError("blocked by policy"),
])
def test_unloadable_dependency_is_llm_error(error, caplog: pytest.LogCaptureFixture) -> None:
    client, _ = client_with(error)
    with caplog.at_level(logging.ERROR), pytest.raises(LLMError) as info:
        client.complete_json("s", "u", max_tokens=1)
    assert not isinstance(info.value, LLMUnavailableError)
    assert "LLM client could not be loaded" in caplog.text


def test_authentication_error_is_llm_error() -> None:
    error = openai.AuthenticationError("bad key", response=httpx.Response(401, request=_request()), body=None)
    client, _ = client_with(error)
    with pytest.raises(LLMError) as info:
        client.complete_json("s", "u", max_tokens=1)
    assert not isinstance(info.value, LLMUnavailableError)


@pytest.mark.parametrize("raw", [
    httpx.Response(200, content=b"not json", request=_request()),
    httpx.Response(200, json={"choices": []}, request=_request()),
    httpx.Response(200, json={"choices": [{"message": None}]}, request=_request()),
    httpx.Response(200, json=["unexpected"], request=_request()),
])
def test_malformed_response_is_llm_error(raw: httpx.Response) -> None:
    client, _ = client_with(raw)
    with pytest.raises(LLMError):
        client.complete_json("s", "u", max_tokens=1)


def test_model_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_KG_MODEL", " my-model ")
    client, completions = client_with(response("{}"))
    client.complete_json("s", "u", max_tokens=1)
    assert completions.kwargs["model"] == "my-model"


def test_length_cutoff_returns_content() -> None:
    client, _ = client_with(response('{"nodes": [', finish="length"))
    assert client.complete_json("s", "u", max_tokens=1) == '{"nodes": ['


@pytest.mark.parametrize("content", [None, ""])
def test_empty_answer_is_error(content) -> None:
    client, _ = client_with(response(content))
    with pytest.raises(LLMError):
        client.complete_json("s", "u", max_tokens=1)


@pytest.mark.parametrize("error", [
    lambda: openai.APIConnectionError(request=_request()),
    lambda: openai.RateLimitError("slow down", response=httpx.Response(429, request=_request()), body=None),
    lambda: openai.InternalServerError("boom", response=httpx.Response(500, request=_request()), body=None),
])
def test_outages_are_unavailable(error) -> None:
    client, _ = client_with(error())
    with pytest.raises(LLMUnavailableError):
        client.complete_json("s", "u", max_tokens=1)


def test_rejection_is_llm_error_without_provider_text() -> None:
    error = openai.BadRequestError(f"bad {SECRET_ANSWER}", response=httpx.Response(400, request=_request()),
                                   body=None)
    client, _ = client_with(error)
    with pytest.raises(LLMError) as info:
        client.complete_json("s", "u", max_tokens=1)
    assert not isinstance(info.value, LLMUnavailableError)
    assert SECRET_ANSWER not in str(info.value)


def test_missing_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(LLMError, match="not configured"):
        LLMClient().complete_json("s", "u", max_tokens=1)


def test_real_client_creation_is_blocked_in_tests() -> None:
    # tests/conftest.py patches openai.OpenAI module-wide, so llm.py is covered too.
    with pytest.raises(AssertionError, match="real OpenAI client"):
        LLMClient().complete_json("s", "u", max_tokens=1)
    assert llm.openai.OpenAI is openai.OpenAI


def test_prompts_and_answers_never_logged(caplog: pytest.LogCaptureFixture) -> None:
    client, _ = client_with(response(SECRET_ANSWER))
    with caplog.at_level(logging.DEBUG):
        client.complete_json(SECRET_PROMPT, SECRET_PROMPT, max_tokens=1)
        failing, _ = client_with(openai.APIConnectionError(request=_request()))
        with pytest.raises(LLMUnavailableError):
            failing.complete_json(SECRET_PROMPT, SECRET_PROMPT, max_tokens=1)
    assert SECRET_PROMPT not in caplog.text and SECRET_ANSWER not in caplog.text
    assert "test-openai-key-not-real" not in caplog.text
    assert "LLM completion" in caplog.text


# --- complete_chat and model_env (spec 11 FR-2) ---------------------------------------------

CHAT_MESSAGES = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]


def test_ut_llm_c1_complete_chat_request_body(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_KG_MODEL", raising=False)
    client, fake = client_with(response("Hello"))
    assert client.complete_chat(CHAT_MESSAGES, max_tokens=50, temperature=0.3) == "Hello"
    assert fake.path == "/chat/completions"
    assert fake.kwargs == {"model": DEFAULT_KG_MODEL, "temperature": 0.3, "max_completion_tokens": 50,
                           "messages": CHAT_MESSAGES}
    assert "response_format" not in fake.kwargs


def test_ut_llm_c1_default_temperature() -> None:
    client, fake = client_with(response("Hello"))
    client.complete_chat(CHAT_MESSAGES, max_tokens=5)
    assert fake.kwargs["temperature"] == 0.0


def test_ut_llm_c2_model_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_CHAT_MODEL", "x")
    assert LLMClient(model_env="OPENAI_CHAT_MODEL").model == "x"
    monkeypatch.delenv("OPENAI_CHAT_MODEL")
    assert LLMClient(model_env="OPENAI_CHAT_MODEL").model == "gpt-4.1-mini"


def test_ut_llm_c3_default_model_env_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_KG_MODEL", "kg-model")
    monkeypatch.setenv("OPENAI_CHAT_MODEL", "chat-model")
    assert LLMClient().model == "kg-model"


@pytest.mark.parametrize("error", [
    lambda: openai.APIConnectionError(request=_request()),
    lambda: openai.RateLimitError("slow", response=httpx.Response(429, request=_request()), body=None),
    lambda: openai.InternalServerError("boom", response=httpx.Response(500, request=_request()), body=None),
])
def test_ut_llm_c4_outages_are_unavailable(error) -> None:
    client, _ = client_with(error())
    with pytest.raises(LLMUnavailableError):
        client.complete_chat(CHAT_MESSAGES, max_tokens=1)


def test_ut_llm_c4_rejection_and_missing_key(monkeypatch: pytest.MonkeyPatch) -> None:
    error = openai.BadRequestError("bad", response=httpx.Response(400, request=_request()), body=None)
    client, _ = client_with(error)
    with pytest.raises(LLMError) as info:
        client.complete_chat(CHAT_MESSAGES, max_tokens=1)
    assert not isinstance(info.value, LLMUnavailableError)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(LLMError, match="not configured"):
        LLMClient(model_env="OPENAI_CHAT_MODEL").complete_chat(CHAT_MESSAGES, max_tokens=1)


@pytest.mark.parametrize("content", [None, ""])
def test_ut_llm_c5_empty_content(content) -> None:
    client, _ = client_with(response(content))
    with pytest.raises(LLMError, match="empty LLM response"):
        client.complete_chat(CHAT_MESSAGES, max_tokens=1)


def test_ut_llm_c6_no_content_logging(caplog: pytest.LogCaptureFixture) -> None:
    client, _ = client_with(response(SECRET_ANSWER))
    with caplog.at_level(logging.DEBUG):
        client.complete_chat([{"role": "user", "content": SECRET_PROMPT}], max_tokens=1)
    assert SECRET_PROMPT not in caplog.text and SECRET_ANSWER not in caplog.text
    assert "LLM completion" in caplog.text
