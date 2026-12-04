"""Unit tests for ChunkingService (spec 07 §7). Repositories are MagicMocks; embeddings are faked."""

import logging
from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest
from pymongo.errors import PyMongoError

from src.services import chunking as chunking_module
from src.services.chunking import (
    MSG_EMBEDDING_UNAVAILABLE,
    MSG_TOO_LARGE,
    ChunkCounts,
    ChunkingService,
    DocumentChunkPlan,
)
from src.utils.embeddings import EmbeddingError, EmbeddingUnavailableError
from src.utils.exception import AppException
from src.utils.text_chunker import count_tokens
from tests.chunking_fakes import FakeEmbeddingClient, fake_vector, long_text

SERVER_ERROR = "Something went wrong. Please try again later."
NOW = datetime(2026, 1, 1, tzinfo=UTC)
STORE_ARGS = {"document_id": "doc1", "user_id": "user1", "batch_id": "batch1", "filename": "r.pdf", "created_at": NOW}


@pytest.fixture
def service() -> ChunkingService:
    svc = ChunkingService()
    svc._embedder = FakeEmbeddingClient()
    svc._repo = MagicMock()
    svc._repo.insert_many.side_effect = lambda docs: [f"{i:024x}" for i in range(len(docs))]
    svc._vectors = MagicMock()
    return svc


def pages_and_text(page_count: int = 3, sentences: int = 40) -> tuple[list[str], str]:
    pages = [long_text(sentences, seed=i) for i in range(page_count)]
    return pages, "\n\n".join(pages)


def raises(status: int, call) -> AppException:
    with pytest.raises(AppException) as info:
        call()
    assert info.value.status_code == status
    return info.value


# ----------------------------------------------------------------------------- plan


def test_plan_builds_two_levels_within_limits(service: ChunkingService) -> None:
    pages, text = pages_and_text()
    plan = service.plan(text, pages)

    assert len(plan.parents) >= 2
    for parent in plan.parents:
        assert parent.chunk.token_count <= 500
        assert text[parent.chunk.start:parent.chunk.end] == parent.chunk.text
        assert parent.children
        for child in parent.children:
            assert child.chunk.token_count <= 100
            # Children never cross their parent; offsets are absolute in the document.
            assert parent.chunk.start <= child.chunk.start < child.chunk.end <= parent.chunk.end
            assert text[child.chunk.start:child.chunk.end] == child.chunk.text
            assert parent.page_start <= child.page_start <= child.page_end <= parent.page_end
    assert all(p.chunk.token_count >= 250 for p in plan.parents[:-1])
    assert plan.child_count == sum(len(p.children) for p in plan.parents)


def test_page_ranges(service: ChunkingService) -> None:
    pages = ["First page sentence.", "Second page sentence.", "Third page sentence."]
    plan = service.plan("\n\n".join(pages), pages)
    assert len(plan.parents) == 1
    assert (plan.parents[0].page_start, plan.parents[0].page_end) == (1, 3)
    children = plan.parents[0].children
    assert len(children) == 1 and children[0].chunk.text == plan.parents[0].chunk.text


def test_page_range_with_empty_pages(service: ChunkingService) -> None:
    pages = ["", long_text(30, seed=1), "", long_text(30, seed=2)]
    plan = service.plan("\n\n".join(pages), pages)
    assert plan.parents[0].page_start == 2
    assert plan.parents[-1].page_end == 4
    assert all(child.page_start in (2, 4) for p in plan.parents for child in p.children)


def test_small_parent_has_one_identical_child(service: ChunkingService) -> None:
    plan = service.plan("Short text. Only a few tokens.", ["Short text. Only a few tokens."])
    assert [c.chunk.text for c in plan.parents[0].children] == [plan.parents[0].chunk.text]


def test_empty_text_gives_empty_plan(service: ChunkingService) -> None:
    assert service.plan("", [""]).parents == []


def test_tokenizer_failure_is_500(service: ChunkingService, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_a, **_k):
        raise OSError("cannot download encoding")

    monkeypatch.setattr(chunking_module, "split_text", boom)
    assert raises(500, lambda: service.plan("text.", ["text."])).message == SERVER_ERROR


def test_check_limit(service: ChunkingService, monkeypatch: pytest.MonkeyPatch) -> None:
    pages, text = pages_and_text()
    plan = service.plan(text, pages)
    monkeypatch.setattr(chunking_module, "MAX_CHILD_CHUNKS_PER_REQUEST", plan.child_count)
    service.check_limit([plan])
    monkeypatch.setattr(chunking_module, "MAX_CHILD_CHUNKS_PER_REQUEST", plan.child_count - 1)
    assert raises(413, lambda: service.check_limit([plan])).message == MSG_TOO_LARGE


# ----------------------------------------------------------------------------- embed


def test_embed_one_pass_over_all_plans(service: ChunkingService) -> None:
    plans = [service.plan(*reversed(pages_and_text(2))), service.plan(*reversed(pages_and_text(1, 20)))]
    service.embed(plans)

    children = [c for plan in plans for p in plan.parents for c in p.children]
    assert len(service._embedder.calls) == 1
    assert service._embedder.texts == [c.chunk.text for c in children]
    assert service._embedder.batch_sizes == [chunking_module.EMBEDDING_BATCH_SIZE]
    for child in children:
        assert (child.embedding == fake_vector(child.chunk.text)).all()


def test_embed_without_children_makes_no_call(service: ChunkingService) -> None:
    service.embed([DocumentChunkPlan()])
    assert service._embedder.calls == []


def test_embed_unavailable_is_503(service: ChunkingService) -> None:
    service._embedder.error = EmbeddingUnavailableError("down")
    plan = service.plan(*reversed(pages_and_text(1)))
    assert raises(503, lambda: service.embed([plan])).message == MSG_EMBEDDING_UNAVAILABLE


def test_embed_error_is_500(service: ChunkingService) -> None:
    service._embedder.error = EmbeddingError("OpenAI API key is not configured")
    plan = service.plan(*reversed(pages_and_text(1)))
    assert raises(500, lambda: service.embed([plan])).message == SERVER_ERROR


def test_wrong_vector_count_is_500(service: ChunkingService) -> None:
    service._embedder.embed = lambda texts, batch_size=256, **_kwargs: [fake_vector("x")]
    plan = service.plan(*reversed(pages_and_text(1)))
    raises(500, lambda: service.embed([plan]))


# ----------------------------------------------------------------------------- store


def embedded_plan(service: ChunkingService) -> DocumentChunkPlan:
    plan = service.plan(*reversed(pages_and_text()))
    service.embed([plan])
    return plan


def test_store_inserts_parents_then_children_with_parent_ids(service: ChunkingService) -> None:
    plan = embedded_plan(service)
    counts = service.store(plan, **STORE_ARGS)

    parents = service._repo.insert_many.call_args.args[0]
    assert [p["chunk_index"] for p in parents] == list(range(len(plan.parents)))
    first = parents[0]
    assert set(first) == {"user_id", "document_id", "batch_id", "filename", "chunk_index", "text", "token_count",
                          "char_start", "char_end", "page_start", "page_end", "child_count", "embedding_model",
                          "created_at"}
    assert first["user_id"] == "user1" and first["document_id"] == "doc1" and first["created_at"] == NOW
    assert first["text"] == plan.parents[0].chunk.text
    assert first["token_count"] == count_tokens(first["text"])
    assert first["embedding_model"] == "text-embedding-3-small"

    parent_ids = [f"{i:024x}" for i in range(len(plan.parents))]
    ids, embeddings, texts, metadatas = service._vectors.add.call_args.args
    assert service._vectors.add.call_args.kwargs == {"batch_size": chunking_module.CHROMA_ADD_BATCH_SIZE}
    assert len(ids) == len(embeddings) == len(texts) == len(metadatas) == plan.child_count
    for chunk_id, text, metadata in zip(ids, texts, metadatas, strict=True):
        assert chunk_id == f"{metadata['parent_id']}:{metadata['child_index']}"
        assert metadata["parent_id"] == parent_ids[metadata["parent_index"]]
        assert text in plan.parents[metadata["parent_index"]].chunk.text
        assert None not in metadata.values()
        assert metadata["user_id"] == "user1" and metadata["batch_id"] == "batch1"
    assert counts == ChunkCounts(parents=len(plan.parents), children=plan.child_count)


def test_store_empty_plan_writes_nothing(service: ChunkingService) -> None:
    assert service.store(DocumentChunkPlan(), **STORE_ARGS) == ChunkCounts(0, 0)
    service._repo.insert_many.assert_not_called()
    service._vectors.add.assert_not_called()


def test_store_before_embed_is_500(service: ChunkingService) -> None:
    plan = service.plan(*reversed(pages_and_text(1)))
    raises(500, lambda: service.store(plan, **STORE_ARGS))
    service._repo.insert_many.assert_not_called()


def test_parent_insert_failure_is_500(service: ChunkingService) -> None:
    service._repo.insert_many.side_effect = PyMongoError("down")
    raises(500, lambda: service.store(embedded_plan(service), **STORE_ARGS))
    service._vectors.add.assert_not_called()


def test_chroma_failure_is_500(service: ChunkingService) -> None:
    service._vectors.add.side_effect = ValueError("chroma rejected")
    assert raises(500, lambda: service.store(embedded_plan(service), **STORE_ARGS)).message == SERVER_ERROR


def test_app_exception_from_chroma_is_not_wrapped(service: ChunkingService) -> None:
    original = AppException(SERVER_ERROR, status_code=500)
    service._vectors.add.side_effect = original
    with pytest.raises(AppException) as info:
        service.store(embedded_plan(service), **STORE_ARGS)
    assert info.value is original


def test_delete_batch_calls_both_and_swallows_errors(service: ChunkingService,
                                                     caplog: pytest.LogCaptureFixture) -> None:
    service._vectors.delete_by_batch_id.side_effect = RuntimeError("chroma")
    service._repo.delete_by_batch_id.side_effect = PyMongoError("mongo")
    with caplog.at_level(logging.ERROR):
        service.delete_batch("batch1")
    service._vectors.delete_by_batch_id.assert_called_once_with("batch1")
    service._repo.delete_by_batch_id.assert_called_once_with("batch1")
    assert "Child chunk clean-up failed" in caplog.text and "Parent chunk clean-up failed" in caplog.text


def test_table_path_removed() -> None:  # spec 09 FR-10
    for name in ("plan_table", "store_table", "_fit_group", "_row_vectors"):
        assert not hasattr(ChunkingService(), name)
    for name in ("RowChunkPlan", "TableChunkPlan", "ROWS_PER_CHUNK", "MAX_ROW_CHUNKS_PER_REQUEST"):
        assert not hasattr(chunking_module, name)


def test_check_limit_total_tokens(service: ChunkingService, monkeypatch: pytest.MonkeyPatch) -> None:
    plan = service.plan(*reversed(pages_and_text(1)))
    monkeypatch.setattr(chunking_module, "MAX_EMBEDDING_TOKENS_PER_REQUEST", plan.child_token_count)
    service.check_limit([plan])
    monkeypatch.setattr(chunking_module, "MAX_EMBEDDING_TOKENS_PER_REQUEST", plan.child_token_count - 1)
    assert raises(413, lambda: service.check_limit([plan])).message == MSG_TOO_LARGE


def test_embed_passes_token_budget(service: ChunkingService) -> None:
    plan = service.plan(*reversed(pages_and_text(1)))
    service.embed([plan])
    children = [c for p in plan.parents for c in p.children]
    assert service._embedder.token_counts == [[c.chunk.token_count for c in children]]
    assert service._embedder.max_batch_tokens == [chunking_module.EMBEDDING_BATCH_MAX_TOKENS]


def test_chunk_text_never_logged(service: ChunkingService, caplog: pytest.LogCaptureFixture) -> None:
    secret = "CHUNK-SENTINEL-4d1e"
    pages = [long_text(40, seed=1) + f" {secret}.", long_text(40, seed=2)]
    with caplog.at_level(logging.DEBUG):
        plan = service.plan("\n\n".join(pages), pages)
        service.embed([plan])
        service.store(plan, **STORE_ARGS)
    assert secret not in caplog.text
