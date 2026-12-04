"""End-to-end tests for PDF chunking through POST /api/upload (spec 07 §7).

Real test MongoDB, real in-memory Chroma, and ``FakeEmbeddingClient`` in place of OpenAI. AC-8 and
AC-22 need a real key and are manual. Skipped if MongoDB cannot be reached.
"""

import logging

import pymupdf
import pytest
from bson import ObjectId
from fastapi.testclient import TestClient
from pymongo.errors import PyMongoError

from src.api import upload as upload_api
from src.db.chroma_connection import ChromaDBConnection
from src.db.mongo_connection import MongoDBConnection
from src.repository.chunking import ChildChunkVectorRepository, ChunkingRepository
from src.services import chunking as chunking_module
from src.utils.embeddings import EmbeddingError, EmbeddingUnavailableError
from src.utils.text_chunker import count_tokens
from tests.chunking_fakes import FakeEmbeddingClient, fake_vector, long_text
from tests.e2e.test_signup_api import _mongo_available
from tests.upload_samples import csv_bytes, file_item, pdf_bytes, txt_bytes, xls_bytes, xlsx_bytes

URL = "/api/upload"
SERVER_ERROR = "Something went wrong. Please try again later."
SECRET = "CHUNK-E2E-SENTINEL-0a9c"

pytestmark = pytest.mark.skipif(not _mongo_available(), reason="MongoDB test instance not reachable")


def multiline_pdf(pages: list[str]) -> bytes:
    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page()
        if text:
            page.insert_textbox(pymupdf.Rect(36, 36, 576, 806), text, fontsize=7)
    data = doc.tobytes()
    doc.close()
    return data


def long_pdf(seed: int = 0, sentences_per_page: int = 34, pages: int = 3, extra: str = "") -> bytes:
    texts = [long_text(sentences_per_page, seed=seed + i).replace("\n\n", " ") for i in range(pages)]
    texts[0] += extra
    return multiline_pdf(texts)


# Fixtures fake_embedder, client, auth and user_id come from tests/e2e/conftest.py (spec 08 FR-10.2).


def post(client: TestClient, auth: dict, *items: dict):
    return client.post(URL, json={"files": list(items)}, headers=auth)


def db(name: str):
    return MongoDBConnection.get_database()[name]


def chroma_all() -> dict:
    collection = ChromaDBConnection.get_collection(chunking_module.CHILD_CHUNKS_COLLECTION)
    return collection.get(include=["documents", "metadatas", "embeddings"])


def assert_nothing_stored() -> None:
    assert db("documents").count_documents({}) == 0
    assert db("parent_chunks").count_documents({}) == 0
    assert ChildChunkVectorRepository().count() == 0
    assert "row_chunks" not in {c.name for c in ChromaDBConnection._client.list_collections()}


# ----------------------------------------------------------------------------- happy path


def test_pdf_chunked_end_to_end(client: TestClient, auth: dict, user_id: str,
                                fake_embedder: FakeEmbeddingClient) -> None:
    response = post(client, auth, file_item("report.pdf", long_pdf(), content_type="application/pdf"))
    assert response.status_code == 200, response.text
    entry = response.json()["files"][0]
    assert entry["pages"] == 3
    assert entry["parent_chunks"] >= 2  # AC-1

    parents = ChunkingRepository().find_by_document_id(entry["id"])  # AC-2
    assert len(parents) == entry["parent_chunks"]
    assert [p["chunk_index"] for p in parents] == list(range(len(parents)))
    assert all(p["user_id"] == user_id and p["page_start"] <= p["page_end"] for p in parents)
    assert all(p["token_count"] == count_tokens(p["text"]) <= 500 for p in parents)
    assert all(p["token_count"] >= 250 for p in parents[:-1])
    stored = db("parent_chunks").find({}, {"_id": 1})
    assert {str(p["_id"]) for p in stored} == {p["id"] for p in parents}  # AC-7: MongoDB's own ids

    children = chroma_all()  # AC-3, AC-4, AC-6
    assert len(children["ids"]) == entry["child_chunks"] == sum(p["child_count"] for p in parents)
    by_id = {p["id"]: p for p in parents}
    for chunk_id, text, metadata, vector in zip(children["ids"], children["documents"], children["metadatas"],
                                                children["embeddings"], strict=True):
        parent = by_id[metadata["parent_id"]]
        assert chunk_id == f"{parent['id']}:{metadata['child_index']}"
        assert text in parent["text"]
        assert metadata["document_id"] == entry["id"] and metadata["user_id"] == user_id
        assert metadata["token_count"] == count_tokens(text) <= 100
        assert metadata["embedding_model"] == "text-embedding-3-small"
        assert vector == pytest.approx(fake_vector(text))
    assert sorted(fake_embedder.texts) == sorted(children["documents"])


def test_children_stay_inside_parents_with_small_overlap(client: TestClient, auth: dict) -> None:  # AC-5
    entry = post(client, auth, file_item("report.pdf", long_pdf())).json()["files"][0]
    for parent in ChunkingRepository().find_by_document_id(entry["id"]):
        found = ChildChunkVectorRepository().get_by_parent_id(parent["id"])
        ordered = [t for _, t in sorted(zip((m["child_index"] for m in found["metadatas"]), found["documents"]))]
        assert len(ordered) == parent["child_count"]
        positions = [parent["text"].index(t) for t in ordered]
        for (a_start, a), b_start in zip(zip(positions, ordered), positions[1:]):
            overlap = parent["text"][b_start:a_start + len(a)] if b_start < a_start + len(a) else ""
            assert count_tokens(overlap.strip()) <= 21


def test_two_pdfs_and_a_csv(client: TestClient, auth: dict) -> None:  # AC-17
    response = post(client, auth, file_item("a.pdf", long_pdf(0)), file_item("b.pdf", long_pdf(10)),
                    file_item("c.csv", csv_bytes()))
    assert response.status_code == 200
    a, b, c = response.json()["files"]
    assert "parent_chunks" not in c
    assert not {"row_chunks"} & (set(a) | set(b) | set(c))  # spec 09: tables are not vector-chunked
    assert c["knowledge_graph"]["status"] == "skipped"  # Neo4j not connected in this suite
    for entry in (a, b):
        parent_ids = {p["id"] for p in ChunkingRepository().find_by_document_id(entry["id"])}
        metadatas = chroma_all()["metadatas"]
        mine = [m for m in metadatas if m["document_id"] == entry["id"]]
        assert len(mine) == entry["child_chunks"]
        assert {m["parent_id"] for m in mine} == parent_ids


def test_scanned_pdf_has_no_chunks(client: TestClient, auth: dict) -> None:  # AC-15
    response = post(client, auth, file_item("scan.pdf", pdf_bytes(["", ""])))
    assert response.status_code == 200
    entry = response.json()["files"][0]
    assert (entry["parent_chunks"], entry["child_chunks"]) == (0, 0)
    assert db("documents").count_documents({}) == 1
    assert db("parent_chunks").count_documents({}) == 0 and ChildChunkVectorRepository().count() == 0


def test_txt_uploads_unchanged(client: TestClient, auth: dict, fake_embedder: FakeEmbeddingClient) -> None:
    # TXT is neither vector-chunked nor sent to the knowledge graph (spec 09 AC-23).
    response = post(client, auth, file_item("n.txt", txt_bytes()))
    assert response.status_code == 200
    entry = response.json()["files"][0]
    assert not {"parent_chunks", "child_chunks", "row_chunks", "knowledge_graph"} & set(entry)
    assert fake_embedder.calls == []
    assert db("parent_chunks").count_documents({}) == 0


def test_huge_word_and_special_tokens(client: TestClient, auth: dict) -> None:  # AC-18, AC-19
    text = "z" * 3000 + " <|endoftext|> end."
    response = post(client, auth, file_item("odd.pdf", multiline_pdf([text])))
    assert response.status_code == 200, response.text
    assert all(m["token_count"] <= 100 for m in chroma_all()["metadatas"])


def test_response_has_no_chunk_content(client: TestClient, auth: dict) -> None:  # AC-21
    response = post(client, auth, file_item("r.pdf", long_pdf(extra=f" {SECRET}.")))
    body = response.text
    assert SECRET not in body
    for parent in db("parent_chunks").find():
        assert str(parent["_id"]) not in body


# ----------------------------------------------------------------------------- errors


def test_missing_key_fails_pdf_but_not_csv_or_txt(client: TestClient, auth: dict,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    from src.utils.embeddings import EmbeddingClient
    monkeypatch.setattr(upload_api._service._chunking, "_embedder", EmbeddingClient())  # AC-9, spec 09 AC-20
    monkeypatch.delenv("OPENAI_API_KEY")
    response = post(client, auth, file_item("r.pdf", long_pdf()))
    assert response.status_code == 500 and response.json()["error"] == SERVER_ERROR
    assert_nothing_stored()
    for item in (file_item("c.csv", csv_bytes()), file_item("h.csv", csv_bytes([])), file_item("n.txt", txt_bytes())):
        assert post(client, auth, item).status_code == 200  # tables no longer need embeddings


@pytest.mark.parametrize(("error", "status"), [(EmbeddingUnavailableError("x"), 503), (EmbeddingError("x"), 500)])
def test_embedding_failures_store_nothing(client: TestClient, auth: dict, fake_embedder: FakeEmbeddingClient,
                                          error: EmbeddingError, status: int) -> None:  # AC-10, AC-11
    fake_embedder.error = error
    response = post(client, auth, file_item("r.pdf", long_pdf()), file_item("c.csv", csv_bytes()))
    assert response.status_code == status
    assert response.json()["success"] is False and response.json()["error"] == response.json()["message"]
    assert_nothing_stored()


def test_chroma_failure_rolls_back(client: TestClient, auth: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_a, **_k):  # AC-12
        raise RuntimeError("chroma down")

    monkeypatch.setattr(ChildChunkVectorRepository, "add", boom)
    response = post(client, auth, file_item("r.pdf", long_pdf()), file_item("c.csv", csv_bytes()))
    assert response.status_code == 500
    assert_nothing_stored()


def test_parent_insert_failure_rolls_back(client: TestClient, auth: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_a, **_k):  # AC-13
        raise PyMongoError("down")

    monkeypatch.setattr(ChunkingRepository, "insert_many", boom)
    assert post(client, auth, file_item("r.pdf", long_pdf())).status_code == 500
    assert_nothing_stored()


def test_child_limit_is_413(client: TestClient, auth: dict, fake_embedder: FakeEmbeddingClient,
                            monkeypatch: pytest.MonkeyPatch) -> None:  # AC-14
    monkeypatch.setattr(chunking_module, "MAX_CHILD_CHUNKS_PER_REQUEST", 5)
    response = post(client, auth, file_item("r.pdf", long_pdf()))
    assert response.status_code == 413
    assert fake_embedder.calls == []
    assert_nothing_stored()


def test_nothing_sensitive_logged(client: TestClient, auth: dict, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):  # AC-20
        post(client, auth, file_item("r.pdf", long_pdf(extra=f" {SECRET}.")))
    assert SECRET not in caplog.text
    assert "test-openai-key-not-real" not in caplog.text
    assert auth["Authorization"].split()[1] not in caplog.text


def test_parent_ids_are_object_ids(client: TestClient, auth: dict) -> None:
    post(client, auth, file_item("r.pdf", long_pdf()))
    assert all(ObjectId.is_valid(m["parent_id"]) for m in chroma_all()["metadatas"])
