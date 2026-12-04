"""Spec 11 §7.2: ``ChatService`` (FR-10)."""

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock

import pytest
from langchain_core.messages import HumanMessage
from langgraph.errors import GraphRecursionError

from src.agents.workflow import RECURSION_LIMIT
from src.services import chat as chat_module
from src.services.chat import MSG_CHAT_FAILED, ChatService
from src.utils.exception import AppException
from src.utils.llm import LLMUnavailableError

QUESTION_SENTINEL = "QUESTION-SENTINEL-3c7a"
ANSWER_SENTINEL = "ANSWER-SENTINEL-6e0d"


def service(result=None, side_effect=None) -> tuple[ChatService, MagicMock]:
    workflow = MagicMock()
    workflow.invoke.return_value = result if result is not None else {"answer": "Hi", "route": ["direct"]}
    workflow.invoke.side_effect = side_effect
    return ChatService(workflow=workflow), workflow


def assert_500(svc: ChatService) -> AppException:
    with pytest.raises(AppException) as info:
        svc.ask("hello", "alice", "id-alice")
    assert info.value.status_code == 500
    assert info.value.message == MSG_CHAT_FAILED == "Chat workflow failed"
    return info.value


def test_ut_csvc_01_happy_path() -> None:
    svc, _ = service()
    assert svc.ask("hello", "alice", "id-alice") == {"success": True, "answer": "Hi"}


def test_ut_csvc_02_invoke_contract() -> None:
    svc, workflow = service()
    svc.ask("hello", "alice", "id-alice")
    workflow.invoke.assert_called_once()
    (payload,), kwargs = workflow.invoke.call_args
    assert payload["question"] == "hello"
    assert len(payload["messages"]) == 1
    assert isinstance(payload["messages"][0], HumanMessage) and payload["messages"][0].content == "hello"
    assert payload.keys() == {"messages", "question"}
    assert kwargs == {"config": {"configurable": {"thread_id": "alice", "user_id": "id-alice"},
                                 "recursion_limit": RECURSION_LIMIT}}


def test_ut_csvc_03_username_is_thread_id() -> None:
    svc, workflow = service()
    svc.ask("q", "bob", "id-bob")
    assert workflow.invoke.call_args.kwargs["config"]["configurable"]["thread_id"] == "bob"


def test_ut_csvc_15_user_id_in_config_not_state() -> None:
    # Spec 13 FR-8.2.
    svc, workflow = service()
    svc.ask("q", "alice", "id-1")
    (payload,), kwargs = workflow.invoke.call_args
    assert kwargs["config"]["configurable"] == {"thread_id": "alice", "user_id": "id-1"}
    assert "user_id" not in payload


def test_ut_csvc_04_runtime_error() -> None:
    svc, _ = service(side_effect=RuntimeError("secret"))
    error = assert_500(svc)
    assert "secret" not in error.message
    assert error.__cause__ is None


@pytest.mark.parametrize("error", [LLMUnavailableError("down"), GraphRecursionError("loop")])  # 05, 06
def test_ut_csvc_05_06_workflow_errors(error: Exception) -> None:
    assert_500(service(side_effect=error)[0])


def test_ut_csvc_07_app_exception_not_rewrapped() -> None:
    original = AppException("x", 503)
    svc, _ = service(side_effect=original)
    with pytest.raises(AppException) as info:
        svc.ask("q", "alice", "id-alice")
    assert info.value is original and info.value.status_code == 503 and info.value.message == "x"


@pytest.mark.parametrize("result", [{}, {"answer": None}, {"answer": "  "}, {"answer": 5}, ["not", "a dict"]])
def test_ut_csvc_08_bad_results(result) -> None:
    assert_500(service(result=result)[0])


def test_ut_csvc_09_error_log(caplog: pytest.LogCaptureFixture) -> None:
    svc, _ = service(side_effect=RuntimeError(QUESTION_SENTINEL))
    with caplog.at_level(logging.DEBUG, logger=chat_module.__name__), pytest.raises(AppException):
        svc.ask("q", "alice", "id-alice")
    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 1
    assert "RuntimeError" in errors[0].getMessage()
    assert QUESTION_SENTINEL not in caplog.text


def test_ut_csvc_10_success_log(caplog: pytest.LogCaptureFixture) -> None:
    svc, _ = service(result={"answer": ANSWER_SENTINEL, "route": ["vector", "graph"]})
    with caplog.at_level(logging.DEBUG, logger=chat_module.__name__):
        svc.ask(QUESTION_SENTINEL, "alice", "id-alice")
    infos = [r.getMessage() for r in caplog.records if r.levelno == logging.INFO]
    assert len(infos) == 1
    line = infos[0]
    assert "user=alice" in line and "route=['vector', 'graph']" in line
    assert f"question_chars={len(QUESTION_SENTINEL)}" in line
    assert f"answer_chars={len(ANSWER_SENTINEL)}" in line and "seconds=" in line
    assert QUESTION_SENTINEL not in caplog.text and ANSWER_SENTINEL not in caplog.text


class ConcurrencyTracker:
    def __init__(self) -> None:
        self.current = 0
        self.max = 0
        self._lock = threading.Lock()

    def invoke(self, *_args, **_kwargs) -> dict:
        with self._lock:
            self.current += 1
            self.max = max(self.max, self.current)
        time.sleep(0.2)
        with self._lock:
            self.current -= 1
        return {"answer": "ok", "route": ["direct"]}


@pytest.mark.parametrize(("users", "expected"), [(["alice", "alice"], 1), (["alice", "bob"], 2)])  # 11, 12
def test_ut_csvc_11_12_per_user_serialisation(users: list[str], expected: int) -> None:
    tracker = ConcurrencyTracker()
    svc = ChatService(workflow=tracker)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda user: svc.ask("q", user, "id-" + user), users))
    assert tracker.max == expected


def test_ut_csvc_13_lock_released_on_failure() -> None:
    svc, workflow = service(side_effect=[RuntimeError("x"), {"answer": "ok"}])
    with pytest.raises(AppException):
        svc.ask("q", "alice", "id-alice")
    done = threading.Event()
    threading.Thread(target=lambda: (svc.ask("q", "alice", "id-alice"), done.set()), daemon=True).start()
    assert done.wait(1.0)


def test_ut_csvc_14_default_workflow(monkeypatch: pytest.MonkeyPatch) -> None:
    sentinel = MagicMock()
    monkeypatch.setattr(chat_module, "get_chat_workflow", lambda: sentinel)
    assert ChatService()._workflow is sentinel
