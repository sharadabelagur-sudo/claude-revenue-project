"""Unit tests for the chunking repositories (spec 07 §7).

``ChildChunkVectorRepository`` runs against a real in-memory Chroma client; ``ChunkingRepository``
uses a mocked MongoDB collection.
"""

import logging
from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from bson import ObjectId
from pymongo.errors import PyMongoError

from src.db.chroma_connection import ChromaDBConnection
from src.repository.chunking import PARENT_FIELDS, ChildChunkVectorRepository, ChunkingRepository
from src.utils.exception import AppException
from tests.chunking_fakes import fake_vector


@pytest.fixture
def chroma() -> Iterator[None]:
    ChromaDBConnection.connect()
    yield
    ChromaDBConnection.close()


def rows(parent_id: str, batch_id: str, count: int):
    ids = [f"{parent_id}:{i}" for i in range(count)]
    texts = [f"child {parent_id} {i}" for i in range(count)]
    metadatas = [{"parent_id": parent_id, "batch_id": batch_id, "child_index": i} for i in range(count)]
    return ids, [fake_vector(t) for t in texts], texts, metadatas


def test_add_in_slices_get_count_and_delete(chroma: None) -> None:
    repo = ChildChunkVectorRepository()
    assert repo.add(*rows("p1", "b1", 5), batch_size=2) == 5
    repo.add(*rows("p2", "b2", 3))
    assert repo.count() == 8

    found = repo.get_by_parent_id("p1")
    assert sorted(found["ids"]) == [f"p1:{i}" for i in range(5)]
    assert all(m["parent_id"] == "p1" for m in found["metadatas"])
    assert "child p1 0" in found["documents"]

    repo.delete_by_batch_id("b1")
    assert repo.count() == 3
    assert repo.get_by_parent_id("p1")["ids"] == []


def test_add_slices_calls(chroma: None) -> None:
    repo = ChildChunkVectorRepository()
    collection = MagicMock()
    with patch.object(ChromaDBConnection, "get_collection", return_value=collection):
        repo.add(*rows("p", "b", 5), batch_size=2)
    assert [len(c.kwargs["ids"]) for c in collection.add.call_args_list] == [2, 2, 1]


def test_collection_uses_no_embedding_function_and_cosine(chroma: None) -> None:
    collection = ChromaDBConnection.get_collection("child_chunks")
    assert collection.configuration["hnsw"]["space"] == "cosine"
    assert collection is ChromaDBConnection.get_collection("child_chunks")


def test_reset_clears_everything(chroma: None) -> None:
    repo = ChildChunkVectorRepository()
    repo.add(*rows("p", "b", 2))
    ChromaDBConnection.reset()
    assert repo.count() == 0


def test_get_collection_before_connect_is_500() -> None:
    ChromaDBConnection.close()
    with pytest.raises(AppException) as info:
        ChromaDBConnection.get_collection("child_chunks")
    assert info.value.status_code == 500


def test_parent_insert_returns_ids_in_order() -> None:
    generated = [ObjectId() for _ in range(3)]
    collection = MagicMock()
    collection.insert_many.return_value = SimpleNamespace(inserted_ids=generated)
    with patch("src.repository.chunking.MongoDBConnection.get_collection", return_value=collection):
        ids = ChunkingRepository().insert_many([{"document_id": "d", "chunk_index": i} for i in range(3)])
    assert ids == [str(g) for g in generated]
    assert collection.insert_many.call_args.kwargs == {"ordered": True}


def test_find_by_document_id_maps_id() -> None:
    oid = ObjectId()
    collection = MagicMock()
    collection.find.return_value.sort.return_value = [{"_id": oid, "chunk_index": 0, "text": "t"}]
    with patch("src.repository.chunking.MongoDBConnection.get_collection", return_value=collection):
        found = ChunkingRepository().find_by_document_id("d")
    assert found == [{"id": str(oid), "chunk_index": 0, "text": "t"}]
    collection.find.assert_called_once_with({"document_id": "d"})


def test_ensure_indexes() -> None:
    collection = MagicMock()
    with patch("src.repository.chunking.MongoDBConnection.get_collection", return_value=collection):
        ChunkingRepository().ensure_indexes()
    names = {c.kwargs["name"]: c for c in collection.create_index.call_args_list}
    assert set(names) == {"document_chunk", "batch_id", "user_created"}
    assert names["document_chunk"].kwargs["unique"] is True


# --- Spec 13 FR-5: Chroma search -------------------------------------------------------------------

def user_rows(user_id: str, count: int, prefix: str | None = None):
    prefix = prefix or user_id
    ids = [f"{prefix}-p{i}:0" for i in range(count)]
    texts = [f"child {prefix} {i}" for i in range(count)]
    metadatas = [{"parent_id": f"{prefix}-p{i}", "user_id": user_id, "batch_id": "b"} for i in range(count)]
    return ids, [fake_vector(t) for t in texts], texts, metadatas


def test_ut_crepo_v01_has_chunks(chroma: None) -> None:
    repo = ChildChunkVectorRepository()
    assert repo.has_chunks({"user_id": "u1"}) is False  # empty collection
    repo.add(*user_rows("u1", 2))
    assert repo.has_chunks({"user_id": "u1"}) is True
    assert repo.has_chunks({"user_id": "u2"}) is False


def test_ut_crepo_v02_query_order(chroma: None) -> None:
    repo = ChildChunkVectorRepository()
    repo.add(*user_rows("u1", 6))
    hits = repo.query_by_embedding(fake_vector("child u1 4"), n_results=3, where={"user_id": "u1"})
    assert hits[0]["id"] == "u1-p4:0"
    assert hits[0]["distance"] == pytest.approx(0.0, abs=1e-5)
    distances = [h["distance"] for h in hits]
    assert distances == sorted(distances)


def test_ut_crepo_v03_n_results_respected(chroma: None) -> None:
    repo = ChildChunkVectorRepository()
    repo.add(*user_rows("u1", 10))
    assert len(repo.query_by_embedding(fake_vector("q"), n_results=3, where={"user_id": "u1"})) == 3


def test_ut_crepo_v04_fewer_than_n_results(chroma: None) -> None:
    repo = ChildChunkVectorRepository()
    repo.add(*user_rows("u1", 2))
    repo.add(*user_rows("u2", 5))
    assert len(repo.query_by_embedding(fake_vector("q"), n_results=3, where={"user_id": "u1"})) == 2


def test_ut_crepo_v05_where_filter(chroma: None) -> None:
    repo = ChildChunkVectorRepository()
    repo.add(*user_rows("u1", 3))
    repo.add(*user_rows("u2", 3))
    # The query vector is exactly a u2 child: u2 would rank first without the filter.
    hits = repo.query_by_embedding(fake_vector("child u2 0"), n_results=3, where={"user_id": "u1"})
    assert hits and all(h["id"].startswith("u1-") for h in hits)


def test_ut_crepo_v06_result_shape(chroma: None) -> None:
    repo = ChildChunkVectorRepository()
    repo.add(*user_rows("u1", 2))
    for h in repo.query_by_embedding(fake_vector("q"), n_results=3, where={"user_id": "u1"}):
        assert set(h) == {"id", "metadata", "distance"}
        assert isinstance(h["metadata"], dict) and h["metadata"]["parent_id"].startswith("u1-p")
        assert isinstance(h["distance"], float)


# --- Spec 13 FR-6: parents by id ------------------------------------------------------------------

def parent_collection(rows: list[dict]) -> MagicMock:
    collection = MagicMock()
    collection.find.return_value = rows
    return collection


def test_ut_crepo_p01_find_parent_chunks_by_ids() -> None:
    a, b = ObjectId(), ObjectId()
    collection = parent_collection([{"_id": b, "text": "tb"}, {"_id": a, "text": "ta"}])
    with patch("src.repository.chunking.MongoDBConnection.get_collection", return_value=collection):
        found = ChunkingRepository().find_parent_chunks_by_ids([str(a), str(b)])
    assert found == [{"id": str(b), "text": "tb"}, {"id": str(a), "text": "ta"}]
    collection.find.assert_called_once_with({"_id": {"$in": [a, b]}}, PARENT_FIELDS)


def test_ut_crepo_p02_duplicates() -> None:
    a = ObjectId()
    collection = parent_collection([])
    with patch("src.repository.chunking.MongoDBConnection.get_collection", return_value=collection):
        ChunkingRepository().find_parent_chunks_by_ids([str(a), str(a)])
    assert collection.find.call_args.args[0] == {"_id": {"$in": [a]}}


@pytest.mark.parametrize("ids", [[], ["not-an-id"]])
def test_ut_crepo_p03_empty_or_invalid(ids: list[str], caplog: pytest.LogCaptureFixture) -> None:
    collection = parent_collection([])
    with patch("src.repository.chunking.MongoDBConnection.get_collection", return_value=collection), \
            caplog.at_level(logging.WARNING):
        assert ChunkingRepository().find_parent_chunks_by_ids(ids) == []
    collection.find.assert_not_called()
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert warnings == ([] if not ids else ["Skipped 1 invalid parent ids"])


def test_ut_crepo_p04_pymongo_error(caplog: pytest.LogCaptureFixture) -> None:
    collection = MagicMock()
    collection.find.side_effect = PyMongoError("secret")
    with patch("src.repository.chunking.MongoDBConnection.get_collection", return_value=collection), \
            caplog.at_level(logging.ERROR), pytest.raises(PyMongoError):
        ChunkingRepository().find_parent_chunks_by_ids([str(ObjectId())])
    assert "PyMongoError" in caplog.text and "secret" not in caplog.text


def test_ut_crepo_p05_no_text_in_logs(caplog: pytest.LogCaptureFixture) -> None:
    a = ObjectId()
    collection = parent_collection([{"_id": a, "text": "TEXT-SENTINEL-e81d"}])
    with patch("src.repository.chunking.MongoDBConnection.get_collection", return_value=collection), \
            caplog.at_level(logging.DEBUG):
        ChunkingRepository().find_parent_chunks_by_ids([str(a)])
    assert "TEXT-SENTINEL-e81d" not in caplog.text and str(a) not in caplog.text
