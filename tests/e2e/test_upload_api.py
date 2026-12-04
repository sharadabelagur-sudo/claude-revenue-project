"""End-to-end tests for POST /api/upload against a real MongoDB test database (spec 06 §7).

The token comes from POST /api/signup. ``documents`` starts empty in every test. AC-17 (cell limit)
is covered by the unit tests. Skipped if MongoDB cannot be reached.

``test_full_workflow_live`` runs the whole pipeline with no test doubles: real OpenAI embeddings and
chat model, real Chroma, real Neo4j. It needs ``RUN_OPENAI_TESTS=1``, a real key in
``OPENAI_API_KEY_LIVE`` (the suite forces ``OPENAI_API_KEY`` to a dummy value) and a dedicated test
Neo4j (``NEO4J_TEST_URL`` / ``_USERNAME`` / ``_PASSWORD``, wiped by the test); otherwise it is skipped.
"""

import logging
import os
import time
from collections.abc import Iterator
from pathlib import Path

import openai
import pytest
from fastapi.testclient import TestClient
from jose import jwt

from src.api import upload as upload_api
from src.db.chroma_connection import ChromaDBConnection
from src.db.mongo_connection import MongoDBConnection
from src.db.neo4j_connection import Neo4jConnection
from src.main import app
from src.repository.chunking import ChunkingRepository
from src.repository.knowledge_graph import KnowledgeGraphRepository
from src.repository.signup import SignupRepository
from src.repository.upload import UploadRepository
from src.services import chunking as chunking_module
from src.services.upload import MAX_FILE_SIZE_BYTES, MAX_REQUEST_BYTES
from src.utils.auth import AuthUtils
from src.utils.embeddings import EmbeddingClient
from src.utils.llm import LLMClient
from tests.chunking_fakes import FakeEmbeddingClient
from tests.e2e.test_signup_api import TEST_DB, TEST_MONGO_URI, _mongo_available
from tests.kg_fakes import neo4j_test_settings
from tests.upload_samples import (
    SENTINEL,
    csv_bytes,
    file_item,
    pdf_bytes,
    png_bytes,
    txt_bytes,
    xls_bytes,
    xlsx_bytes,
)

URL = "/api/upload"
SERVER_ERROR = "Something went wrong. Please try again later."

DATASETS = Path(__file__).resolve().parents[2] / "datasets"
LIVE_PDF = DATASETS / "proposal_documents" / "proposal_001.pdf"
LIVE_CSV = DATASETS / "crm_exports" / "opportunities.csv"
REAL_OPENAI = openai.OpenAI  # captured before the autouse guard in tests/conftest.py replaces it

pytestmark = pytest.mark.skipif(not _mongo_available(), reason="MongoDB test instance not reachable")


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    # PDFs are chunked and embedded (spec 07): fake embeddings, real in-memory Chroma.
    monkeypatch.setattr(upload_api._service._chunking, "_embedder", FakeEmbeddingClient())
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


@pytest.fixture
def signup(client: TestClient) -> dict:
    response = client.post("/api/signup", json={"username": "uploader", "password": "Secret123"})
    assert response.status_code == 201
    return response.json()


@pytest.fixture
def auth(signup: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {signup['access_token']}"}


@pytest.fixture
def documents():
    return MongoDBConnection.get_collection("documents")


def post(client: TestClient, headers: dict | None, *items: dict, **body):
    return client.post(URL, json={"files": list(items), **body}, headers=headers or {})


def assert_error(response, status: int, message: str | None = None) -> None:
    assert response.status_code == status
    body = response.json()
    assert body["success"] is False
    assert body["error"] == body["message"]
    if message is not None:
        assert body["message"] == message
    assert "Traceback" not in response.text


# ----------------------------------------------------------------------------- success


def test_ac1_pdf(client, auth, signup, documents) -> None:
    item = file_item("report.pdf", pdf_bytes(["Hello first", "Hello second"]), content_type="application/pdf")
    response = post(client, auth, item)

    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True and body["message"] == "1 file uploaded"
    entry = body["files"][0]
    assert entry["file_type"] == "pdf" and entry["pages"] == 2 and entry["characters"] > 0
    assert set(entry) == {"id", "filename", "file_type", "size", "pages", "characters",
                          "parent_chunks", "child_chunks", "knowledge_graph"}  # no None fields; spec 07 + spec 09
    assert entry["parent_chunks"] == 1 and entry["child_chunks"] == 1
    assert entry["knowledge_graph"]["status"] == "skipped"  # Neo4j is not connected in this suite

    stored = documents.find_one({})
    assert str(stored["_id"]) == entry["id"]
    assert stored["user_id"] == signup["id"]
    assert [p.strip() for p in stored["pages"]] == ["Hello first", "Hello second"]
    assert "content" not in stored
    assert item["content"][:64] not in repr(stored)


def test_ac2_csv(client, auth, documents) -> None:
    response = post(client, auth, file_item("leads.csv", csv_bytes()))
    assert response.status_code == 200
    assert response.json()["files"][0]["rows"] == 3
    sheet = documents.find_one({})["sheets"][0]
    assert sheet["columns"] == ["name", "email", "score"]
    assert all(isinstance(v, str) for row in sheet["rows"] for v in row)


def test_ac3_xlsx(client, auth, documents) -> None:
    response = post(client, auth, file_item("sales.xlsx", xlsx_bytes()))
    assert response.status_code == 200
    assert response.json()["files"][0]["sheets"] == 2
    first_row = documents.find_one({})["sheets"][0]["rows"][0]
    assert first_row[2] == 20  # cached formula value, not "=B2*2"
    assert first_row[3] == "2024-01-15T00:00:00"


def test_ac4_xls(client, auth) -> None:
    response = post(client, auth, file_item("legacy.xls", xls_bytes()))
    assert response.status_code == 200
    assert response.json()["files"][0]["rows"] == 4


def test_ac5_excel_csv(client, auth, documents) -> None:
    data = "﻿Name;City\nAda;Paris\n".encode("utf-8")
    assert post(client, auth, file_item("excel.csv", data)).status_code == 200
    assert documents.find_one({})["sheets"][0]["columns"] == ["Name", "City"]


def test_ac6_all_types_in_order(client, auth, documents, caplog) -> None:
    items = [
        file_item("report.pdf", pdf_bytes()), file_item("leads.csv", csv_bytes()),
        file_item("sales.xlsx", xlsx_bytes()), file_item("legacy.xls", xls_bytes()),
        file_item("notes.txt", txt_bytes()),
    ]
    with caplog.at_level(logging.INFO, logger="src.services.upload"):
        response = post(client, auth, *items)

    assert response.status_code == 200
    body = response.json()
    assert body["message"] == "5 files uploaded"
    assert [f["filename"] for f in body["files"]] == [i["filename"] for i in items]
    assert documents.count_documents({}) == 5
    assert len(documents.distinct("batch_id")) == 1
    processed = [r.getMessage().split(":")[0] for r in caplog.records if r.getMessage().startswith("Processed")]
    assert processed == [f"Processed file {i}/5" for i in range(1, 6)]


def test_ac18_scanned_pdf(client, auth, caplog) -> None:
    with caplog.at_level(logging.WARNING):
        response = post(client, auth, file_item("scan.pdf", pdf_bytes(["", ""])))
    assert response.status_code == 200
    assert response.json()["files"][0]["characters"] == 0
    assert any("no extractable text" in r.getMessage() for r in caplog.records)


# ----------------------------------------------------------------------------- auth


def test_ac7_missing_token(client, documents) -> None:
    response = post(client, None, file_item("a.txt", b"hi"))
    assert_error(response, 401, "Authentication required.")
    assert response.headers["www-authenticate"] == "Bearer"
    assert documents.count_documents({}) == 0


def test_ac7_expired_token(client, signup, documents) -> None:
    secret, algorithm, _ = AuthUtils.jwt_settings()
    now = int(time.time())
    token = jwt.encode({"sub": signup["id"], "iat": now - 7200, "exp": now - 3600}, secret, algorithm=algorithm)
    response = post(client, {"Authorization": f"Bearer {token}"}, file_item("a.txt", b"hi"))
    assert_error(response, 401)
    assert response.headers["www-authenticate"] == "Bearer"
    assert documents.count_documents({}) == 0


def test_ac7_forged_token(client, signup, documents) -> None:
    token = jwt.encode({"sub": signup["id"], "exp": int(time.time()) + 600}, "forged-secret", algorithm="HS256")
    response = post(client, {"Authorization": f"Bearer {token}"}, file_item("a.txt", b"hi"))
    assert_error(response, 401)
    assert documents.count_documents({}) == 0


def test_ac7_basic_scheme(client, auth) -> None:
    token = auth["Authorization"].split()[1]
    assert_error(post(client, {"Authorization": f"Basic {token}"}, file_item("a.txt", b"hi")), 401)


def test_auth_checked_before_body_validation(client) -> None:
    assert client.post(URL, json={"files": []}).status_code == 401


# ----------------------------------------------------------------------------- client errors


@pytest.mark.parametrize("content", ["not base64!!", "data:text/plain;base64,aGk="])
def test_ac8_invalid_base64(client, auth, documents, content) -> None:
    item = {"filename": "a.txt", "content_type": "text/plain", "size": 2, "content": content}
    assert_error(post(client, auth, item), 400)
    assert documents.count_documents({}) == 0


def test_ac9_size_mismatch(client, auth) -> None:
    assert_error(post(client, auth, file_item("a.txt", b"hello", size=99)), 400,
                 '"a.txt" could not be processed: decoded size does not match the declared size.')


@pytest.mark.parametrize("name", ["notes.docx", "image.png", "README"])
def test_ac10_unsupported_type(client, auth, name) -> None:
    assert_error(post(client, auth, file_item(name, b"x")), 415,
                 f'"{name}" is not a supported file type. Allowed: PDF, CSV, XLS, XLSX, TXT.')


def test_ac11_png_renamed_to_pdf(client, auth) -> None:
    assert_error(post(client, auth, file_item("fake.pdf", png_bytes())), 400,
                 '"fake.pdf" could not be processed: content does not match the .pdf file type.')


def test_ac12_password_pdf(client, auth) -> None:
    assert_error(post(client, auth, file_item("locked.pdf", pdf_bytes(password="pw"))), 400,
                 '"locked.pdf" could not be processed: the PDF is password-protected.')


def test_ac12_corrupt_xlsx(client, auth) -> None:
    data = xlsx_bytes()
    assert_error(post(client, auth, file_item("broken.xlsx", data[: len(data) // 2])), 400,
                 '"broken.xlsx" could not be processed: the spreadsheet is corrupt or unreadable.')


def test_ac13_corrupt_second_file_stores_nothing(client, auth, documents) -> None:
    data = xlsx_bytes()
    items = [file_item("a.txt", b"ok"), file_item("b.xlsx", data[:100]), file_item("c.csv", csv_bytes())]
    assert_error(post(client, auth, *items), 400)
    assert documents.count_documents({}) == 0


@pytest.mark.parametrize("body", [
    {"files": []},
    {"files": [file_item(f"f{i}.txt", b"x") for i in range(11)]},
    {"files": [file_item("a.txt", b"x", size=0)]},
    {"files": [{**file_item("a.txt", b"x"), "path": "/etc"}]},
    {"files": [file_item("a.txt", b"x")], "user_id": "other"},
    {"files": [{**file_item("a.txt", b"x"), "size": "one"}]},
    {"files": [file_item("../a.txt", b"x")]},
    {},
])
def test_ac14_schema_errors(client, auth, documents, body) -> None:
    response = client.post(URL, json=body, headers=auth)
    assert response.status_code == 422
    assert "detail" in response.json()
    assert documents.count_documents({}) == 0


def test_ac15_content_length_too_large(client, auth) -> None:
    headers = {**auth, "Content-Type": "application/json", "Content-Length": str(MAX_REQUEST_BYTES + 1)}
    # The declared length is checked before the body is read, so a tiny body is enough to prove it.
    response = client.post(URL, content=b"{}", headers=headers)
    assert_error(response, 413, "The uploaded files are too large to process.")


def test_chunked_body_without_content_length_is_411(client, auth) -> None:
    def chunks():
        yield b'{"files": []}'

    response = client.post(URL, content=chunks(), headers={**auth, "Content-Type": "application/json"})
    assert_error(response, 411, "Content-Length header is required.")


def test_ac16_total_size_too_large(client, auth) -> None:
    items = [{"filename": f"f{i}.txt", "content_type": "", "size": MAX_FILE_SIZE_BYTES, "content": "aGk="}
             for i in range(3)]
    assert_error(post(client, auth, *items), 413)


def test_ac19_duplicate_names(client, auth) -> None:
    assert_error(post(client, auth, file_item("a.txt", b"1"), file_item("a.txt", b"2")), 400,
                 '"a.txt" could not be processed: duplicate file name.')


# ----------------------------------------------------------------------------- server / misc


def test_ac20_mongo_down() -> None:
    token = AuthUtils.create_access_token("665f00000000000000000001", "someone")
    MongoDBConnection.connect("mongodb://127.0.0.1:1/", TEST_DB, server_selection_timeout_ms=200)
    try:
        response = TestClient(app).post(URL, json={"files": [file_item("a.txt", b"hi")]},
                                        headers={"Authorization": f"Bearer {token}"})
    finally:
        MongoDBConnection.close()
    assert_error(response, 500, SERVER_ERROR)


def _dataset_items() -> list[dict]:
    """The mix from the reported failure: CSV, PDF, CSV taken from /datasets."""
    return [
        file_item("revenue.csv", (DATASETS / "revenue" / "revenue.csv").read_bytes(), content_type="text/csv"),
        file_item(LIVE_PDF.name, LIVE_PDF.read_bytes(), content_type="application/pdf"),
        file_item("accounts.csv", (DATASETS / "crm_exports" / "accounts.csv").read_bytes(), content_type="text/csv"),
    ]


def test_dataset_mix_uploads(client, auth, documents) -> None:
    response = post(client, auth, *_dataset_items())
    assert response.status_code == 200, response.text
    revenue, pdf, accounts = response.json()["files"]
    assert [revenue["file_type"], pdf["file_type"], accounts["file_type"]] == ["csv", "pdf", "csv"]
    assert pdf["parent_chunks"] >= 1 and pdf["child_chunks"] >= 1
    assert "parent_chunks" not in revenue and "parent_chunks" not in accounts
    assert documents.count_documents({}) == 3


def test_embedding_rejected_fails_whole_upload(client, auth, documents) -> None:
    """OpenAI rejects the embeddings request (e.g. 401 invalid key): 500, and nothing at all is stored."""
    from src.utils.embeddings import EmbeddingError
    upload_api._service._chunking._embedder.error = EmbeddingError("embedding request failed")
    response = post(client, auth, *_dataset_items())
    assert_error(response, 500, SERVER_ERROR)
    database = MongoDBConnection.get_database()
    assert documents.count_documents({}) == 0
    assert database["parent_chunks"].count_documents({}) == 0
    assert ChromaDBConnection.get_collection(chunking_module.CHILD_CHUNKS_COLLECTION).count() == 0
    assert "embedding request failed" not in response.text


def test_ac21_nothing_sensitive_logged(client, auth, caplog) -> None:
    items = [file_item("report.pdf", pdf_bytes()), file_item("leads.csv", csv_bytes()),
             file_item("notes.txt", txt_bytes())]
    token = auth["Authorization"].split()[1]
    with caplog.at_level(logging.DEBUG):
        post(client, auth, *items)
        post(client, auth, file_item("fake.pdf", png_bytes()))
        post(client, {"Authorization": f"Bearer {token}x"}, *items)

    texts = [caplog.text]
    if Path("logs/app.log").exists():
        texts.append(Path("logs/app.log").read_text("utf-8", "replace"))
    for text in texts:
        assert SENTINEL not in text
        assert token not in text
        for item in items:
            assert item["content"][:64] not in text


def test_ac22_no_redirect(client, auth) -> None:
    response = post(client, auth, file_item("a.txt", b"hi"))
    assert response.status_code == 200
    assert "location" not in response.headers


def test_documents_scoped_to_token_user(client, auth, signup, documents) -> None:
    post(client, auth, file_item("a.txt", b"hi"))
    assert documents.distinct("user_id") == [signup["id"]]


# ----------------------------------------------------------------------------- full live workflow


def _cypher(query: str, **params) -> list[dict]:
    with Neo4jConnection.get_driver().session(database=Neo4jConnection.get_database()) as session:
        return [record.data() for record in session.run(query, **params)]


def _wipe_graph() -> None:
    _cypher("MATCH (n) DETACH DELETE n")


@pytest.fixture
def live_client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """The real stack: OpenAI, test MongoDB, in-memory Chroma and the dedicated test Neo4j."""
    if os.getenv("RUN_OPENAI_TESTS") != "1" or not os.getenv("OPENAI_API_KEY_LIVE"):
        pytest.skip("live OpenAI test: set RUN_OPENAI_TESTS=1 and OPENAI_API_KEY_LIVE")
    neo4j_settings = neo4j_test_settings()
    if neo4j_settings is None:
        pytest.skip("NEO4J_TEST_URL/USERNAME/PASSWORD not set (or equal to NEO4J_URL)")

    # Undo the suite-wide OpenAI guard for this test only, and use real, freshly built clients.
    monkeypatch.setattr(openai, "OpenAI", REAL_OPENAI)
    monkeypatch.setenv("OPENAI_API_KEY", os.environ["OPENAI_API_KEY_LIVE"])
    monkeypatch.setenv("KG_ENABLED", "true")
    monkeypatch.setattr(upload_api._service._chunking, "_embedder", EmbeddingClient())
    monkeypatch.setattr(upload_api._service._kg, "_llm", LLMClient())

    Neo4jConnection.close()
    Neo4jConnection.connect(*neo4j_settings)
    try:
        Neo4jConnection.verify()
    except Exception as e:  # noqa: BLE001
        Neo4jConnection.close()
        pytest.skip(f"test Neo4j not reachable: {type(e).__name__}")
    _wipe_graph()
    KnowledgeGraphRepository().ensure_constraints()

    MongoDBConnection.connect(TEST_MONGO_URI, TEST_DB)
    MongoDBConnection.get_database().client.drop_database(TEST_DB)
    ChromaDBConnection.connect()
    SignupRepository().ensure_indexes()
    UploadRepository().ensure_indexes()
    ChunkingRepository().ensure_indexes()
    try:
        yield TestClient(app, follow_redirects=False)
    finally:
        _wipe_graph()
        Neo4jConnection.close()
        MongoDBConnection.get_database().client.drop_database(TEST_DB)
        MongoDBConnection.close()
        ChromaDBConnection.close()


def test_full_workflow_live(live_client: TestClient) -> None:
    """Upload a real proposal PDF and CRM CSV: storage, RAG chunks + embeddings, and the knowledge graph."""
    signup = live_client.post("/api/signup", json={"username": "live_uploader", "password": "Secret123"})
    assert signup.status_code == 201
    user_id = signup.json()["id"]
    headers = {"Authorization": f"Bearer {signup.json()['access_token']}"}

    pdf_item = file_item(LIVE_PDF.name, LIVE_PDF.read_bytes(), content_type="application/pdf")
    csv_item = file_item(LIVE_CSV.name, LIVE_CSV.read_bytes(), content_type="text/csv")
    response = post(live_client, headers, pdf_item, csv_item)

    # 1. Upload response
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["success"] is True and body["message"] == "2 files uploaded"
    pdf, csv_ = body["files"]
    assert (pdf["filename"], pdf["file_type"]) == (LIVE_PDF.name, "pdf")
    assert (csv_["filename"], csv_["file_type"]) == (LIVE_CSV.name, "csv")
    assert pdf["pages"] >= 1 and pdf["characters"] > 0
    csv_rows = len(LIVE_CSV.read_text("utf-8").strip().splitlines()) - 1
    assert csv_["rows"] == csv_rows

    # 2. Documents stored in MongoDB, owned by the token's user, without the raw Base64
    database = MongoDBConnection.get_database()
    stored = {str(d["_id"]): d for d in database["documents"].find({})}
    assert set(stored) == {pdf["id"], csv_["id"]}
    assert {d["user_id"] for d in stored.values()} == {user_id}
    assert len({d["batch_id"] for d in stored.values()}) == 1
    assert all("content" not in d for d in stored.values())

    # 3. RAG path (PDF only): parent chunks in MongoDB, child chunks with real embeddings in Chroma
    assert pdf["parent_chunks"] >= 1 and pdf["child_chunks"] >= 1
    parents = ChunkingRepository().find_by_document_id(pdf["id"])
    assert len(parents) == pdf["parent_chunks"]
    assert database["parent_chunks"].count_documents({"document_id": csv_["id"]}) == 0
    assert "parent_chunks" not in csv_ and "child_chunks" not in csv_

    children = ChromaDBConnection.get_collection(chunking_module.CHILD_CHUNKS_COLLECTION).get(
        where={"document_id": pdf["id"]}, include=["documents", "metadatas", "embeddings"])
    assert len(children["ids"]) == pdf["child_chunks"]
    assert {m["parent_id"] for m in children["metadatas"]} == {p["id"] for p in parents}
    assert all(text.strip() for text in children["documents"])
    dimension = len(children["embeddings"][0])
    assert dimension > 0 and all(len(v) == dimension for v in children["embeddings"])
    assert any(abs(float(x)) > 0 for x in children["embeddings"][0])

    # A real query embedding finds this document's chunks by similarity.
    query = EmbeddingClient().embed([children["documents"][0]])[0]
    hits = ChromaDBConnection.get_collection(chunking_module.CHILD_CHUNKS_COLLECTION).query(
        query_embeddings=[query], n_results=1, include=["metadatas"])
    assert hits["ids"][0][0] == children["ids"][0]

    # 4. Knowledge graph: both files extracted by the real LLM and written to Neo4j with provenance
    for entry in (pdf, csv_):
        kg = entry["knowledge_graph"]
        assert kg["status"] in ("completed", "partial"), kg
        assert kg["nodes_created"] + kg["nodes_merged"] > 0, kg
        sourced = _cypher("MATCH (n) WHERE $doc IN n.source_document_ids RETURN n.source_user_ids AS users",
                          doc=entry["id"])
        assert sourced, f"no Neo4j nodes carry document {entry['filename']}"
        assert all(row["users"] == [user_id] for row in sourced)

    # Identifiers are copied from the CSV, not invented: deals from it use the file's opportunity ids.
    opportunity_ids = {line.split(",")[0] for line in LIVE_CSV.read_text("utf-8").strip().splitlines()[1:]}
    deal_ids = {row["id"] for row in _cypher(
        "MATCH (d:Deal) WHERE $doc IN d.source_document_ids RETURN d.deal_id AS id", doc=csv_["id"])}
    assert deal_ids & opportunity_ids, deal_ids
    assert {i for i in deal_ids if i.startswith("OPP")} <= opportunity_ids
