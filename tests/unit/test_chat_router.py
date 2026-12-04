"""Spec 11 §7.2: ``POST /api/chat`` router with a mocked service (FR-9).

Named ``test_chat_router.py`` because ``test_chat_api.py`` holds the spec 10 frontend client tests.
``TestClient(app)`` is used without a ``with`` block, so the lifespan (MongoDB) does not run.
"""

import time
from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from jose import jwt

from src.api import chat as chat_api
from src.main import app
from src.utils.auth import AuthUtils
from src.utils.exception import AppException

URL = "/api/chat"


def signed(claims: dict, secret: str | None = None) -> str:
    real_secret, algorithm, _ = AuthUtils.jwt_settings()
    return jwt.encode(claims, secret or real_secret, algorithm=algorithm)


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def ask(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    fake = MagicMock()
    fake.ask.return_value = {"success": True, "answer": "Hi"}
    monkeypatch.setattr(chat_api, "_service", fake)
    return fake.ask


@pytest.fixture
def client() -> Iterator[TestClient]:
    yield TestClient(app, follow_redirects=False)


@pytest.fixture
def alice() -> dict[str, str]:
    return bearer(AuthUtils.create_access_token("id-1", "alice"))


def assert_401(response) -> None:
    assert response.status_code == 401
    assert response.json()["success"] is False
    assert response.json()["error"] == "Authentication required."
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_ut_crt_01_happy_path(client: TestClient, ask: MagicMock, alice: dict) -> None:
    response = client.post(URL, json={"question": "hello"}, headers=alice)
    assert response.status_code == 200
    assert response.json() == {"success": True, "answer": "Hi"}
    ask.assert_called_once_with("hello", "alice", "id-1")  # spec 13: the token's sub is the user_id


def test_ut_crt_05b_token_without_sub(client: TestClient, ask: MagicMock) -> None:
    token = signed({"username": "alice", "exp": int(time.time()) + 600})
    assert_401(client.post(URL, json={"question": "hello"}, headers=bearer(token)))
    ask.assert_not_called()


def test_ut_crt_02_exact_path(client: TestClient, ask: MagicMock, alice: dict) -> None:
    # Route path is "" so /api/chat itself is served with no 307 (follow_redirects=False would expose one).
    # A trailing slash is still redirected by FastAPI's app-wide redirect_slashes, as for every router.
    assert [route.path for route in chat_api.chat_router.routes] == [URL]
    assert client.post(URL, json={"question": "hello"}, headers=alice).status_code == 200


def test_ut_crt_03_missing_token(client: TestClient, ask: MagicMock) -> None:
    assert_401(client.post(URL, json={"question": "hello"}))
    assert_401(client.post(URL, json={"question": "hello"}, headers={"Authorization": "Basic abc"}))
    ask.assert_not_called()


@pytest.mark.parametrize("token", [
    "not.a.jwt",
    signed({"sub": "id-1", "username": "alice", "exp": int(time.time()) + 600}, secret="attacker-secret"),
    signed({"sub": "id-1", "username": "alice", "iat": int(time.time()) - 7200, "exp": int(time.time()) - 3600}),
])
def test_ut_crt_04_invalid_or_expired_token(client: TestClient, ask: MagicMock, token: str) -> None:
    assert_401(client.post(URL, json={"question": "hello"}, headers=bearer(token)))
    ask.assert_not_called()


def test_ut_crt_05_token_without_username(client: TestClient, ask: MagicMock) -> None:
    token = signed({"sub": "id-1", "exp": int(time.time()) + 600})
    assert_401(client.post(URL, json={"question": "hello"}, headers=bearer(token)))
    ask.assert_not_called()


def test_ut_crt_06_401_wins_over_422(client: TestClient, ask: MagicMock) -> None:
    assert_401(client.post(URL, json={"question": ""}))


@pytest.mark.parametrize("body", [
    {}, {"question": ""}, {"question": "  "}, {"question": "a" * 2001}, {"question": 1},
    {"question": "hi", "extra": True},
])
def test_ut_crt_07_validation(client: TestClient, ask: MagicMock, alice: dict, body: dict) -> None:
    response = client.post(URL, json=body, headers=alice)
    assert response.status_code == 422
    assert "detail" in response.json()
    ask.assert_not_called()


def test_ut_crt_07_non_json_body(client: TestClient, ask: MagicMock, alice: dict) -> None:
    response = client.post(URL, content=b"question=hello",
                           headers={**alice, "Content-Type": "application/json"})
    assert response.status_code == 422
    ask.assert_not_called()


def test_ut_crt_08_workflow_failure(client: TestClient, ask: MagicMock, alice: dict) -> None:
    ask.side_effect = AppException("Chat workflow failed", 500)
    response = client.post(URL, json={"question": "hello"}, headers=alice)
    assert response.status_code == 500
    assert response.json() == {"success": False, "error": "Chat workflow failed",
                               "message": "Chat workflow failed"}


def test_ut_crt_09_response_model_filters_extras(client: TestClient, ask: MagicMock, alice: dict) -> None:
    ask.return_value = {"success": True, "answer": "a", "route": ["x"]}
    assert client.post(URL, json={"question": "hello"}, headers=alice).json() == {"success": True, "answer": "a"}


def test_ut_crt_10_registered() -> None:
    operation = app.openapi()["paths"][URL]["post"]
    assert operation["tags"] == ["Chat"]
