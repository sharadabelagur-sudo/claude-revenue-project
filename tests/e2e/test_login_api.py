"""End-to-end tests for POST /api/login against a real MongoDB test database (spec 04 §7).

Users are created through POST /api/signup. Set ``TEST_MONGO_URI`` to override the default
(the docker-compose MongoDB). The tests are skipped if MongoDB cannot be reached.
"""

import logging
import statistics
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from bson import ObjectId
from fastapi.testclient import TestClient

from src.db.mongo_connection import MongoDBConnection
from src.main import app
from src.repository.signup import SignupRepository
from src.utils.auth import AuthUtils
from tests.e2e.test_signup_api import TEST_DB, TEST_MONGO_URI, _mongo_available

URL = "/api/login"
PASSWORD = "Secret123"
INVALID = {
    "success": False,
    "error": "Invalid username or password.",
    "message": "Invalid username or password.",
}

pytestmark = pytest.mark.skipif(not _mongo_available(), reason="MongoDB test instance not reachable")


@pytest.fixture
def client() -> Iterator[TestClient]:
    """A TestClient on a freshly dropped test DB, with ``jane_doe`` already signed up."""
    MongoDBConnection.connect(TEST_MONGO_URI, TEST_DB)
    MongoDBConnection.get_database().client.drop_database(TEST_DB)
    SignupRepository().ensure_indexes()
    test_client = TestClient(app, follow_redirects=False)
    assert test_client.post("/api/signup", json={"username": "jane_doe", "password": PASSWORD}).status_code == 201
    yield test_client
    MongoDBConnection.get_database().client.drop_database(TEST_DB)
    MongoDBConnection.close()


@pytest.fixture
def users():
    return MongoDBConnection.get_collection("users")


def login(client: TestClient, username: str = "jane_doe", password: str = PASSWORD, **extra):
    return client.post(URL, json={"username": username, "password": password, **extra})


def test_ac1_success(client: TestClient, users) -> None:
    response = login(client)

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"access_token", "token_type", "expires_in"}
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 3600
    claims = AuthUtils.decode_access_token(body["access_token"])
    assert ObjectId(claims["sub"]) == users.find_one({"username_normalized": "jane_doe"})["_id"]
    assert claims["username"] == "jane_doe"


@pytest.mark.parametrize("username", ["JANE_DOE", "  jane_doe  ", "Jane_Doe"])
def test_ac2_case_insensitive_and_trimmed(client: TestClient, username: str) -> None:
    assert login(client, username).status_code == 200


def test_ac3_wrong_password_is_401(client: TestClient) -> None:
    response = login(client, password="Wrong-pass")

    assert response.status_code == 401
    assert response.json() == INVALID
    assert response.headers["www-authenticate"] == "Bearer"


def test_ac4_unknown_user_is_identical_401(client: TestClient) -> None:
    unknown = login(client, "ghost", "anything")
    wrong = login(client, password="Wrong-pass")

    assert unknown.status_code == wrong.status_code == 401
    assert unknown.json() == wrong.json() == INVALID
    assert unknown.headers["www-authenticate"] == wrong.headers["www-authenticate"]


@pytest.mark.parametrize("password", ["secret123", "SECRET123", "Secret123 ", " Secret123"])
def test_ac5_password_case_sensitive_and_not_trimmed(client: TestClient, password: str) -> None:
    assert login(client, password=password).status_code == 401


@pytest.mark.parametrize("body", [
    {"password": PASSWORD},
    {"username": "jane_doe"},
    {"username": "   ", "password": PASSWORD},
    {"username": "jane_doe", "password": ""},
    {"username": "jane_doe", "password": PASSWORD, "role": "admin"},
    {"username": 123, "password": PASSWORD},
    {"username": "jane_doe", "password": 123},
])
def test_ac6_malformed_body_is_422(client: TestClient, body: dict) -> None:
    response = client.post(URL, json=body)
    assert response.status_code == 422
    assert "access_token" not in response.json()


def test_ac7_long_password_is_401_not_500(client: TestClient) -> None:
    assert login(client, password="a" * 100).status_code == 401


def test_ac8_document_without_hash_is_401(client: TestClient, users) -> None:
    users.insert_one({"username": "legacy", "username_normalized": "legacy"})
    assert login(client, "legacy", "anything").status_code == 401


def test_ac9_mongo_down_is_generic_500() -> None:
    MongoDBConnection.connect("mongodb://127.0.0.1:1/", TEST_DB, server_selection_timeout_ms=200)
    try:
        response = TestClient(app).post(URL, json={"username": "jane_doe", "password": PASSWORD})
    finally:
        MongoDBConnection.close()

    assert response.status_code == 500
    assert response.json() == {
        "success": False,
        "error": "Something went wrong. Please try again later.",
        "message": "Something went wrong. Please try again later.",
    }
    assert "Traceback" not in response.text


def test_ac10_unknown_user_timing_close_to_wrong_password(client: TestClient) -> None:
    def mean_seconds(username: str) -> float:
        samples = []
        for _ in range(10):
            start = time.perf_counter()
            login(client, username, "Wrong-pass")
            samples.append(time.perf_counter() - start)
        return statistics.median(samples)

    login(client, "ghost", "warm-up")  # creates the cached dummy hash
    unknown, wrong = mean_seconds("ghost"), mean_seconds("jane_doe")
    assert abs(unknown - wrong) / wrong < 0.5  # loose bound: CI machines are noisy


def test_ac11_secrets_never_logged(client: TestClient, users, caplog: pytest.LogCaptureFixture) -> None:
    sentinel = "Wrong-Log-Sentinel-42"
    with caplog.at_level(logging.DEBUG):
        token = login(client).json()["access_token"]
        login(client, password=sentinel)
        login(client, "ghost", sentinel)

    password_hash = users.find_one({})["password_hash"]
    for text in [caplog.text] + ([Path("logs/app.log").read_text("utf-8", "replace")]
                                 if Path("logs/app.log").exists() else []):
        assert PASSWORD not in text
        assert sentinel not in text
        assert password_hash not in text
        assert token not in text


def test_ac12_url_is_exact_with_no_redirect(client: TestClient) -> None:
    response = login(client)
    assert response.status_code == 200
    assert "location" not in response.headers


def test_error_responses_carry_no_token(client: TestClient) -> None:
    assert "access_token" not in login(client, password="Wrong-pass").json()
    assert "access_token" not in login(client, "ghost", "x").json()
