"""Shared e2e fixtures for uploads through the real stack (spec 08 FR-10.2, spec 09 §8).

Real test MongoDB, real in-memory Chroma, ``FakeEmbeddingClient`` in place of OpenAI embeddings and
``FakeLLMClient`` in place of the KG chat model. Neo4j is **disconnected** by default (KG ``skipped``), so a
developer's ``.env`` Neo4j is never touched; ``neo4j_test`` connects a dedicated test database instead.
Test modules that define fixtures with the same names (older suites) override these.
"""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from src.api import upload as upload_api
from src.db.chroma_connection import ChromaDBConnection
from src.db.mongo_connection import MongoDBConnection
from src.db.neo4j_connection import Neo4jConnection
from src.main import app
from src.repository.chunking import ChunkingRepository
from src.repository.signup import SignupRepository
from src.repository.upload import UploadRepository
from tests.chunking_fakes import FakeEmbeddingClient
from tests.e2e.test_signup_api import TEST_DB, TEST_MONGO_URI
from tests.kg_fakes import FakeLLMClient, neo4j_test_settings


@pytest.fixture
def fake_embedder(monkeypatch: pytest.MonkeyPatch) -> FakeEmbeddingClient:
    fake = FakeEmbeddingClient()
    monkeypatch.setattr(upload_api._service._chunking, "_embedder", fake)
    return fake


@pytest.fixture
def fake_llm(monkeypatch: pytest.MonkeyPatch) -> FakeLLMClient:
    fake = FakeLLMClient()
    monkeypatch.setattr(upload_api._service._kg, "_llm", fake)
    return fake


@pytest.fixture
def client(fake_embedder: FakeEmbeddingClient, fake_llm: FakeLLMClient) -> Iterator[TestClient]:
    Neo4jConnection.close()  # never the developer's graph; neo4j_test connects the test one
    MongoDBConnection.connect(TEST_MONGO_URI, TEST_DB)
    MongoDBConnection.get_database().client.drop_database(TEST_DB)
    ChromaDBConnection.connect()
    SignupRepository().ensure_indexes()
    UploadRepository().ensure_indexes()
    ChunkingRepository().ensure_indexes()
    yield TestClient(app, follow_redirects=False)
    MongoDBConnection.get_database().client.drop_database(TEST_DB)
    MongoDBConnection.close()
    ChromaDBConnection.close()
    Neo4jConnection.close()


@pytest.fixture
def auth(client: TestClient) -> dict[str, str]:
    response = client.post("/api/signup", json={"username": "chunker", "password": "Secret123"})
    assert response.status_code == 201
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.fixture
def user_id(auth: dict[str, str]) -> str:
    from src.utils.auth import AuthUtils
    return AuthUtils.decode_access_token(auth["Authorization"].split()[1])["sub"]


# ----------------------------------------------------------------------------- Neo4j (spec 09 §8)


def wipe_graph() -> None:
    with Neo4jConnection.get_driver().session(database=Neo4jConnection.get_database()) as session:
        session.run("MATCH (n) DETACH DELETE n").consume()


@pytest.fixture
def neo4j_test(client: TestClient) -> Iterator[None]:
    """Connect the dedicated test Neo4j, wipe it, ensure constraints. Skips when it is not configured."""
    settings = neo4j_test_settings()
    if settings is None:
        pytest.skip("NEO4J_TEST_URL/USERNAME/PASSWORD not set (or equal to NEO4J_URL)")
    from src.repository.knowledge_graph import KnowledgeGraphRepository
    Neo4jConnection.connect(*settings)
    try:
        Neo4jConnection.verify()
    except Exception as e:  # noqa: BLE001
        Neo4jConnection.close()
        pytest.skip(f"test Neo4j not reachable: {type(e).__name__}")
    wipe_graph()
    KnowledgeGraphRepository().ensure_constraints()
    yield
    wipe_graph()
    Neo4jConnection.close()
