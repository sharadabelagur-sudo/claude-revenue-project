"""Test doubles for vector retrieval (spec 13 §7.1). No test calls OpenAI."""

from collections.abc import Iterable
from typing import Any

from src.services.vector_retrieval import VectorRetrievalService
from tests.chunking_fakes import FakeEmbeddingClient

SENTINEL_Q = "QUESTION-SENTINEL-5c2a"
SENTINEL_T = "TEXT-SENTINEL-e81d"
SENTINEL_F = "FILE-SENTINEL-0b7f.pdf"

# Valid ObjectId strings, so the same ids also work against the real repository.
A, B, C = "64b000000000000000000a01", "64b000000000000000000b02", "64b000000000000000000c03"


def hit(parent_id: Any, *, user_id: str = "u1", distance: float = 0.1, metadata: dict | None = None) -> dict:
    meta = {"parent_id": parent_id, "user_id": user_id} if metadata is None else metadata
    return {"id": f"{parent_id}:0", "metadata": meta, "distance": distance}


def parent(id_: str, text: Any, *, user_id: str = "u1", filename: str = "a.pdf", page_start: int = 1,
           page_end: int = 1) -> dict:
    return {"id": id_, "text": text, "user_id": user_id, "document_id": "doc-1", "filename": filename,
            "chunk_index": 0, "page_start": page_start, "page_end": page_end}


class FakeChildVectors:
    """Stands in for ``ChildChunkVectorRepository``: records calls, then raises or returns."""

    def __init__(self, hits: Iterable[dict] = (), *, has: bool = True, raises: BaseException | None = None,
                 has_raises: BaseException | None = None) -> None:
        self.hits = list(hits)
        self.has = has
        self.raises = raises
        self.has_raises = has_raises
        self.calls: list[tuple] = []

    def has_chunks(self, where: dict) -> bool:
        self.calls.append(("has_chunks", dict(where)))
        if self.has_raises is not None:
            raise self.has_raises
        return self.has

    def query_by_embedding(self, embedding: Any, *, n_results: int, where: dict) -> list[dict]:
        self.calls.append(("query", embedding, n_results, dict(where)))
        if self.raises is not None:
            raise self.raises
        return [dict(h) for h in self.hits]

    @property
    def queries(self) -> list[tuple]:
        return [c for c in self.calls if c[0] == "query"]


class FakeParentRepository:
    """Stands in for ``ChunkingRepository``: returns matching parents in **reverse** order."""

    def __init__(self, parents: Iterable[dict] = (), *, raises: BaseException | None = None) -> None:
        self.parents = list(parents)
        self.raises = raises
        self.calls: list[list[str]] = []

    def find_parent_chunks_by_ids(self, parent_ids: list[str]) -> list[dict]:
        self.calls.append(list(parent_ids))
        if self.raises is not None:
            raise self.raises
        return [dict(p) for p in reversed(self.parents) if p["id"] in parent_ids]


def make_service(hits: Iterable[dict] = (), parents: Iterable[dict] = (), *, embedder: Any = None,
                 vectors: Any = None, parent_repo: Any = None, **vector_kwargs: Any) -> VectorRetrievalService:
    return VectorRetrievalService(
        embedder if embedder is not None else FakeEmbeddingClient(),
        vectors if vectors is not None else FakeChildVectors(hits, **vector_kwargs),
        parent_repo if parent_repo is not None else FakeParentRepository(parents),
    )
