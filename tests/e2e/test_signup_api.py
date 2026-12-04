"""End-to-end tests for POST /api/signup against a real MongoDB test database (spec 03 §8).

Set ``TEST_MONGO_URI`` to override the default (the docker-compose MongoDB). The tests are
skipped if MongoDB cannot be reached.
"""

import logging
import os
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pymongo import MongoClient
from pymongo.errors import PyMongoError

from src.db.mongo_connection import MongoDBConnection
from src.main import app
from src.repository.signup import SignupRepository
from src.utils.auth import AuthUtils

TEST_MONGO_URI = os.getenv("TEST_MONGO_URI", "mongodb://root:example@localhost:27017/?authSource=admin")
TEST_DB = "decision_intelligence_test"
URL = "/api/signup"
PASSWORD = "Secret123"


def _mongo_available() -> bool:
    try:
        with MongoClient(TEST_MONGO_URI, serverSelectionTimeoutMS=1000) as client:
            client.admin.command("ping")
        return True
    except PyMongoError:
        return False


pytestmark = pytest.mark.skipif(not _mongo_available(), reason="MongoDB test instance not reachable")


@pytest.fixture
def client() -> Iterator[TestClient]:
    """A TestClient wired to a freshly dropped test DB. The app lifespan is not run on purpose."""
    MongoDBConnection.connect(TEST_MONGO_URI, TEST_DB)
    MongoDBConnection.get_database().client.drop_database(TEST_DB)
    SignupRepository().ensure_indexes()
    yield TestClient(app, follow_redirects=False)
    MongoDBConnection.get_database().client.drop_database(TEST_DB)
    MongoDBConnection.close()


@pytest.fixture
def users():
    return MongoDBConnection.get_collection("users")


def signup(client: TestClient, username: str = "jane_doe", password: str = PASSWORD, **extra):
    return client.post(URL, json={"username": username, "password": password, **extra})


def test_ac1_success(client: TestClient) -> None:
    response = signup(client)

    assert response.status_code == 201
    body = response.json()
    assert set(body) == {"id", "username", "created_at", "access_token", "token_type"}
    assert body["username"] == "jane_doe"
    assert len(body["id"]) == 24
    assert body["token_type"] == "bearer"
    claims = AuthUtils.decode_access_token(body["access_token"])
    assert claims["sub"] == body["id"]
    assert claims["username"] == "jane_doe"


def test_url_is_exact_with_no_redirect(client: TestClient) -> None:
    response = signup(client)

    assert response.status_code == 201  # follow_redirects=False, so a 307 would show here
    assert "location" not in response.headers


def test_ac2_duplicate_is_409_with_message_and_error(client: TestClient) -> None:
    signup(client)
    response = signup(client)

    assert response.status_code == 409
    body = response.json()
    assert body == {"success": False, "error": "Username is already taken.", "message": "Username is already taken."}


def test_ac3_duplicate_is_case_insensitive(client: TestClient) -> None:
    signup(client)
    assert signup(client, "JANE_DOE").status_code == 409


def test_ac4_username_is_trimmed(client: TestClient, users) -> None:
    response = signup(client, "  bob  ")

    assert response.status_code == 201
    assert response.json()["username"] == "bob"
    assert users.find_one({"username_normalized": "bob"})["username"] == "bob"


@pytest.mark.parametrize("username", ["ab", "a" * 51, "jane doe", "jane@doe"])
def test_ac5_invalid_username_is_422(client: TestClient, username: str) -> None:
    assert signup(client, username).status_code == 422


def test_ac5_missing_username_is_422(client: TestClient) -> None:
    assert client.post(URL, json={"password": PASSWORD}).status_code == 422


def test_ac6_short_or_missing_password_is_422(client: TestClient) -> None:
    assert signup(client, password="short").status_code == 422
    assert client.post(URL, json={"username": "jane_doe"}).status_code == 422


def test_ac7_password_over_72_bytes_is_400(client: TestClient, users) -> None:
    response = signup(client, password="é" * 72)  # 72 characters, 144 bytes

    assert response.status_code == 400
    assert response.json()["message"] == "Password is too long."
    assert users.count_documents({}) == 0


def test_ac8_extra_field_is_422(client: TestClient, users) -> None:
    assert signup(client, role="admin").status_code == 422
    assert users.count_documents({}) == 0


def test_ac9_stored_document_has_bcrypt_hash_only(client: TestClient, users) -> None:
    signup(client, "Jane_Doe")

    document = users.find_one({"username_normalized": "jane_doe"})
    assert set(document) == {"_id", "username", "username_normalized", "password_hash", "created_at"}
    assert document["username"] == "Jane_Doe"
    assert document["password_hash"].startswith("$2b$12$")
    assert AuthUtils.validate_hash_password(PASSWORD, document["password_hash"])
    assert PASSWORD not in str(document)


def test_ac10_mongo_down_is_generic_500() -> None:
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


def test_ac11_concurrent_duplicates_give_one_201_and_one_409(client: TestClient, users) -> None:
    barrier = threading.Barrier(2)
    statuses: list[int] = []

    def post() -> None:
        barrier.wait()
        statuses.append(signup(client).status_code)

    threads = [threading.Thread(target=post) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(statuses) == [201, 409]
    assert users.count_documents({}) == 1


def test_ac12_password_and_hash_never_logged(client: TestClient, users, caplog: pytest.LogCaptureFixture) -> None:
    password = "Unique-Log-Sentinel-42"
    with caplog.at_level(logging.DEBUG):
        token = signup(client, password=password).json()["access_token"]
        signup(client, password=password)  # duplicate path

    password_hash = users.find_one({})["password_hash"]
    assert password not in caplog.text
    assert password_hash not in caplog.text
    assert token not in caplog.text

    log_file = Path("logs/app.log")
    if log_file.exists():
        content = log_file.read_text(encoding="utf-8", errors="replace")
        assert password not in content
        assert password_hash not in content
        assert token not in content


def test_error_responses_carry_no_token(client: TestClient) -> None:
    signup(client)
    assert "access_token" not in signup(client).json()                       # 409
    assert "access_token" not in signup(client, password="short").json()     # 422
