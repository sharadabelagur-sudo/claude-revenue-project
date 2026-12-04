"""Spec 13 §7.2: ``VectorRetrievalService`` (FR-3, FR-4)."""

import logging

import numpy
import pytest
from pymongo.errors import PyMongoError

from src.repository.chunking import ChildChunkVectorRepository, ChunkingRepository
from src.services import vector_retrieval as vr_module
from src.services.vector_retrieval import (
    MSG_VECTOR_SEARCH_FAILED,
    MSG_VECTOR_UNAVAILABLE,
    VECTOR_TOP_K,
    VectorRetrievalService,
    VectorSearchResult,
    VectorSource,
)
from src.utils.embeddings import EmbeddingClient, EmbeddingError, EmbeddingUnavailableError
from src.utils.exception import AppException
from tests.chunking_fakes import FakeEmbeddingClient, fake_vector
from tests.vector_fakes import (
    SENTINEL_F,
    SENTINEL_Q,
    SENTINEL_T,
    A,
    B,
    C,
    FakeChildVectors,
    FakeParentRepository,
    hit,
    make_service,
    parent,
)

Q = "What does the contract say?"
PARENTS = [parent(A, "a", filename="a.pdf", page_start=1, page_end=2),
           parent(B, "b", filename="b.pdf", page_start=3, page_end=3),
           parent(C, "c", filename="c.pdf", page_start=4, page_end=5)]


def build(hits=(), parents=PARENTS, **kwargs):
    embedder = FakeEmbeddingClient()
    vectors = FakeChildVectors(hits, **kwargs)
    repo = FakeParentRepository(parents)
    return VectorRetrievalService(embedder, vectors, repo), embedder, vectors, repo


def assert_app_error(service: VectorRetrievalService, status: int, message: str, user_id: str = "u1") -> AppException:
    with pytest.raises(AppException) as info:
        service.search(Q, user_id=user_id)
    assert info.value.status_code == status and info.value.message == message
    return info.value


def test_ut_vsvc_01_happy_path() -> None:
    service, *_ = build([hit(A), hit(B), hit(C)])
    result = service.search(Q, user_id="u1")
    assert result == VectorSearchResult(
        "ok", "a\n\nb\n\nc",
        (VectorSource("a.pdf", 1, 2), VectorSource("b.pdf", 3, 3), VectorSource("c.pdf", 4, 5)), hits=3)


def test_ut_vsvc_02_query_embedded_once() -> None:
    service, embedder, *_ = build([hit(A)])
    service.search(Q, user_id="u1")
    assert embedder.calls == [[Q]]


def test_ut_vsvc_03_top_k_and_user_filter() -> None:
    service, _, vectors, _ = build([hit(A)])
    service.search(Q, user_id="u1")
    assert len(vectors.queries) == 1
    _, embedding, n_results, where = vectors.queries[0]
    assert n_results == VECTOR_TOP_K == 3
    assert where == {"user_id": "u1"}
    numpy.testing.assert_array_equal(embedding, fake_vector(Q))


def test_ut_vsvc_04_deduplicated_in_rank_order() -> None:
    service, _, _, repo = build([hit(A), hit(B), hit(A)])
    result = service.search(Q, user_id="u1")
    assert repo.calls == [[A, B]]
    assert result.context == "a\n\nb"
    assert result.hits == 3


def test_ut_vsvc_05_mongodb_order_ignored() -> None:
    service, *_ = build([hit(C), hit(A)])  # the fake returns parents reversed (A, C order from the store)
    assert service.search(Q, user_id="u1").context == "c\n\na"


def test_ut_vsvc_06_no_hits() -> None:
    service, _, _, repo = build([])
    assert service.search(Q, user_id="u1") == VectorSearchResult("empty", "")
    assert repo.calls == []


def test_ut_vsvc_07_no_chunks_for_user() -> None:
    service, embedder, vectors, repo = build([hit(A)], has=False)
    assert service.search(Q, user_id="u1") == VectorSearchResult("empty", "")
    assert embedder.calls == [] and vectors.queries == [] and repo.calls == []
    assert vectors.calls == [("has_chunks", {"user_id": "u1"})]


def test_ut_vsvc_08_bad_parent_id_metadata(caplog: pytest.LogCaptureFixture) -> None:
    hits = [hit(None, metadata={}), hit(""), hit(None), hit(5), hit(A)]
    service, _, _, repo = build(hits)
    with caplog.at_level(logging.INFO, logger=vr_module.__name__):
        result = service.search(Q, user_id="u1")
    assert repo.calls == [[A]]
    assert result.context == "a"
    assert "bad_hits=4" in caplog.text


def test_ut_vsvc_09_all_hits_bad() -> None:
    service, _, _, repo = build([hit(None, metadata={}), hit("  ")])
    assert service.search(Q, user_id="u1").status == "empty"
    assert repo.calls == []


def test_ut_vsvc_10_missing_parent(caplog: pytest.LogCaptureFixture) -> None:
    service, *_ = build([hit(A), hit(B)], parents=[PARENTS[0]])
    with caplog.at_level(logging.INFO, logger=vr_module.__name__):
        assert service.search(Q, user_id="u1").context == "a"
    assert "missing=1" in caplog.text


def test_ut_vsvc_11_all_parents_missing() -> None:
    service, *_ = build([hit(A), hit(B)], parents=[])
    result = service.search(Q, user_id="u1")
    assert result.status == "empty" and result.context == ""


def test_ut_vsvc_12_other_users_parent_dropped(caplog: pytest.LogCaptureFixture) -> None:
    parents = [parent(A, "a"), parent(B, "b", user_id="u2")]
    service, *_ = build([hit(A), hit(B)], parents=parents)
    with caplog.at_level(logging.WARNING, logger=vr_module.__name__):
        assert service.search(Q, user_id="u1").context == "a"
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert warnings == ["Vector search: dropped 1 parents of another user"]
    assert B not in caplog.text


@pytest.mark.parametrize("text", ["  ", None, 5])
def test_ut_vsvc_13_blank_parent_text(text) -> None:
    service, *_ = build([hit(A), hit(B)], parents=[parent(A, "a"), parent(B, text)])
    assert service.search(Q, user_id="u1").context == "a"


def test_ut_vsvc_14_embedding_unavailable() -> None:
    service, embedder, *_ = build([hit(A)])
    embedder.error = EmbeddingUnavailableError("down")
    assert_app_error(service, 503, MSG_VECTOR_UNAVAILABLE)


def test_ut_vsvc_15_embedding_error() -> None:
    service, embedder, *_ = build([hit(A)])
    embedder.error = EmbeddingError("bad")
    assert_app_error(service, 500, MSG_VECTOR_SEARCH_FAILED)


class CountingEmbedder:
    def __init__(self, vectors) -> None:
        self.vectors = vectors

    def embed(self, texts, *args, **kwargs):
        return self.vectors


@pytest.mark.parametrize("vectors", [[], [fake_vector("x"), fake_vector("y")]])
def test_ut_vsvc_16_wrong_vector_count(vectors) -> None:
    service = make_service([hit(A)], PARENTS, embedder=CountingEmbedder(vectors))
    assert_app_error(service, 500, MSG_VECTOR_SEARCH_FAILED)


def test_ut_vsvc_17_chroma_error(caplog: pytest.LogCaptureFixture) -> None:
    service = make_service(PARENTS, vectors=FakeChildVectors([hit(A)], raises=ValueError("secret")))
    with caplog.at_level(logging.DEBUG):
        error = assert_app_error(service, 500, MSG_VECTOR_SEARCH_FAILED)
    assert "secret" not in error.message and "secret" not in caplog.text
    assert "step=query error=ValueError" in caplog.text


def test_ut_vsvc_17b_has_chunks_chroma_error() -> None:
    service = make_service(vectors=FakeChildVectors(has_raises=RuntimeError("secret")))
    assert_app_error(service, 500, MSG_VECTOR_SEARCH_FAILED)


def test_ut_vsvc_18_chroma_not_connected_not_rewrapped() -> None:
    original = AppException("x", 500)
    service = make_service(vectors=FakeChildVectors(has_raises=original))
    with pytest.raises(AppException) as info:
        service.search(Q, user_id="u1")
    assert info.value is original


def test_ut_vsvc_19_mongodb_error() -> None:
    service = make_service(parent_repo=FakeParentRepository(raises=PyMongoError("secret")),
                           vectors=FakeChildVectors([hit(A)]))
    error = assert_app_error(service, 500, MSG_VECTOR_SEARCH_FAILED)
    assert "secret" not in error.message


@pytest.mark.parametrize("user_id", ["", "   ", None])
def test_ut_vsvc_20_blank_user_id(user_id) -> None:
    service, embedder, vectors, _ = build([hit(A)])
    assert_app_error(service, 500, MSG_VECTOR_SEARCH_FAILED, user_id=user_id)
    assert embedder.calls == [] and vectors.calls == []


def test_ut_vsvc_21_default_dependencies(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(EmbeddingClient, "_get_client",
                        lambda self: (_ for _ in ()).throw(AssertionError("client created")))
    service = VectorRetrievalService()
    assert isinstance(service._embedder, EmbeddingClient)
    assert isinstance(service._vectors, ChildChunkVectorRepository)
    assert isinstance(service._parents, ChunkingRepository)
    assert service._embedder._client is None


def test_ut_vsvc_22_success_log(caplog: pytest.LogCaptureFixture) -> None:
    user = "user-sentinel-77"
    parents = [parent(A, SENTINEL_T, filename=SENTINEL_F, user_id=user), parent(B, "b", user_id=user),
               parent(C, "c", user_id=user)]
    service, *_ = build([hit(A), hit(B), hit(C)], parents=parents)
    with caplog.at_level(logging.DEBUG):
        service.search(SENTINEL_Q, user_id=user)
    infos = [r.getMessage() for r in caplog.records
             if r.levelno == logging.INFO and r.name == vr_module.__name__]
    assert len(infos) == 1 and infos[0].startswith("Vector search: status=ok hits=3 parents=3 ")
    for secret in (SENTINEL_Q, SENTINEL_T, SENTINEL_F, A, B, C, "user-sentinel-77"):
        assert secret not in caplog.text


@pytest.mark.parametrize("case", ["embed_down", "embed_bad", "chroma", "mongo"])
def test_ut_vsvc_23_failure_logs(case: str, caplog: pytest.LogCaptureFixture) -> None:
    embedder = FakeEmbeddingClient()
    vectors = FakeChildVectors([hit(A)])
    repo = FakeParentRepository(PARENTS)
    if case == "embed_down":
        embedder.error = EmbeddingUnavailableError(SENTINEL_T)
    elif case == "embed_bad":
        embedder.error = EmbeddingError(SENTINEL_T)
    elif case == "chroma":
        vectors.raises = RuntimeError(SENTINEL_T)
    else:
        repo.raises = PyMongoError(SENTINEL_T)
    service = VectorRetrievalService(embedder, vectors, repo)
    with caplog.at_level(logging.DEBUG), pytest.raises(AppException):
        service.search(SENTINEL_Q, user_id="u1")
    assert "Vector search failed: step=" in caplog.text
    assert SENTINEL_Q not in caplog.text and SENTINEL_T not in caplog.text
