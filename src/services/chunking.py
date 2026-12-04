"""Chunking of extracted PDF text (spec 07 FR-2 to FR-7).

Called by ``UploadService`` in this order: :meth:`ChunkingService.plan` per PDF (pure), :meth:`check_limit`,
:meth:`embed` once for the whole request (before anything is stored), then :meth:`store` per PDF after its
``documents`` row exists. :meth:`delete_batch` undoes a failed batch. Chunk text and embeddings are never
logged (NFR-1). Spec 09 removed the CSV/XLS/XLSX row-chunk path: tables now go to the knowledge graph only.
"""

import logging
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime

import numpy
from pymongo.errors import PyMongoError

from src.repository.chunking import (
    CHILD_CHUNKS_COLLECTION,
    PARENT_CHUNKS_COLLECTION,
    ChildChunkVectorRepository,
    ChunkingRepository,
)
from src.services.signup import MSG_SERVER_ERROR
from src.utils.embeddings import EmbeddingClient, EmbeddingError, EmbeddingUnavailableError
from src.utils.exception import AppException
from src.utils.text_chunker import TOKEN_ENCODING, TextChunk, split_text

logger = logging.getLogger(__name__)

__all__ = [
    "CHILD_CHUNKS_COLLECTION",
    "PARENT_CHUNKS_COLLECTION",
    "TOKEN_ENCODING",
    "ChildPlan",
    "ChunkCounts",
    "ChunkingService",
    "DocumentChunkPlan",
    "ParentPlan",
]

# Spec 07 FR-2. Read at call time, so tests can patch them.
PARENT_CHUNK_TOKENS = 500
PARENT_CHUNK_OVERLAP_TOKENS = 0
CHILD_CHUNK_TOKENS = 100
CHILD_CHUNK_OVERLAP_TOKENS = 20
EMBEDDING_BATCH_SIZE = 256
CHROMA_ADD_BATCH_SIZE = 500
MAX_CHILD_CHUNKS_PER_REQUEST = 2000
MAX_EMBEDDING_TOKENS_PER_REQUEST = 250_000  # PDF children
EMBEDDING_BATCH_MAX_TOKENS = 250_000  # per OpenAI call (the API allows 300k)

MSG_TOO_LARGE = "The uploaded files are too large to process."  # same text as src.services.upload
MSG_EMBEDDING_UNAVAILABLE = "The document processing service is unavailable. Please try again later."

PAGE_SEPARATOR = "\n\n"  # how extract_pdf() joins pages into ``text``


@dataclass
class ChildPlan:
    chunk: TextChunk  # offsets are absolute in the document text
    page_start: int
    page_end: int
    embedding: numpy.ndarray | None = None


@dataclass
class ParentPlan:
    chunk: TextChunk
    page_start: int
    page_end: int
    children: list[ChildPlan] = field(default_factory=list)


@dataclass
class DocumentChunkPlan:
    parents: list[ParentPlan] = field(default_factory=list)

    @property
    def child_count(self) -> int:
        return sum(len(parent.children) for parent in self.parents)

    @property
    def token_count(self) -> int:
        return sum(parent.chunk.token_count for parent in self.parents)

    @property
    def child_token_count(self) -> int:
        return sum(child.chunk.token_count for parent in self.parents for child in parent.children)


@dataclass(frozen=True)
class ChunkCounts:
    parents: int = 0
    children: int = 0


class _PageLocator:
    """Absolute offset in ``"\\n\\n".join(pages)`` -> 1-based page number (FR-3.7)."""

    def __init__(self, pages: list[str]) -> None:
        self._starts: list[int] = []
        self._lengths: list[int] = []
        position = 0
        for page in pages:
            self._starts.append(position)
            self._lengths.append(len(page))
            position += len(page) + len(PAGE_SEPARATOR)

    def page_of(self, offset: int) -> int:
        if not self._starts:
            return 1
        index = max(bisect_right(self._starts, offset) - 1, 0)
        # An offset inside the separator after a page belongs to the next page.
        if offset >= self._starts[index] + self._lengths[index] and index + 1 < len(self._starts):
            index += 1
        return index + 1

    def page_range(self, chunk: TextChunk) -> tuple[int, int]:
        return self.page_of(chunk.start), self.page_of(max(chunk.end - 1, chunk.start))


class ChunkingService:
    def __init__(self):
        self._repo = ChunkingRepository()
        self._vectors = ChildChunkVectorRepository()
        self._embedder = EmbeddingClient()

    @property
    def embedding_model(self) -> str:
        return self._embedder.model

    # ------------------------------------------------------------------ plan

    def plan(self, text: str, pages: list[str] | None) -> DocumentChunkPlan:
        """Split into parents, and each parent into children, with page ranges. No I/O (FR-4.1)."""
        try:
            parents = split_text(text, PARENT_CHUNK_TOKENS, PARENT_CHUNK_OVERLAP_TOKENS)
            locator = _PageLocator(pages if pages else [text])
            plan = DocumentChunkPlan()
            for parent in parents:
                parent_plan = ParentPlan(parent, *locator.page_range(parent))
                for child in split_text(parent.text, CHILD_CHUNK_TOKENS, CHILD_CHUNK_OVERLAP_TOKENS):
                    absolute = replace(child, start=child.start + parent.start, end=child.end + parent.start)
                    parent_plan.children.append(ChildPlan(absolute, *locator.page_range(absolute)))
                plan.parents.append(parent_plan)
        except Exception as e:  # noqa: BLE001 - tokenizer load/encode failure (tiktoken, network, disk)
            logger.error("Chunking failed: %s", type(e).__name__)
            raise AppException(MSG_SERVER_ERROR, status_code=500) from None
        logger.info("Chunk plan: parents=%d children=%d tokens=%d",
                    len(plan.parents), plan.child_count, plan.token_count)
        return plan

    def check_limit(self, plans: Sequence[DocumentChunkPlan]) -> None:
        """FR-4.2: bound the OpenAI work per request, before any call or write."""
        children = sum(plan.child_count for plan in plans)
        if children > MAX_CHILD_CHUNKS_PER_REQUEST:
            logger.warning("Upload rejected: %d child chunks over the limit of %d",
                           children, MAX_CHILD_CHUNKS_PER_REQUEST)
            raise AppException(MSG_TOO_LARGE, status_code=413)

        tokens = sum(plan.child_token_count for plan in plans)
        if tokens > MAX_EMBEDDING_TOKENS_PER_REQUEST:
            logger.warning("Upload rejected: %d embedding tokens over the limit of %d",
                           tokens, MAX_EMBEDDING_TOKENS_PER_REQUEST)
            raise AppException(MSG_TOO_LARGE, status_code=413)

    # ------------------------------------------------------------------ embed

    def embed(self, plans: Sequence[DocumentChunkPlan]) -> None:
        """Embed every PDF child of the request in one pass, before anything is stored."""
        targets = [child for plan in plans for parent in plan.parents for child in parent.children]
        if not targets:
            return
        try:
            vectors = self._embedder.embed(
                [child.chunk.text for child in targets],
                batch_size=EMBEDDING_BATCH_SIZE,
                token_counts=[child.chunk.token_count for child in targets],
                max_batch_tokens=EMBEDDING_BATCH_MAX_TOKENS,
            )
        except EmbeddingUnavailableError:
            raise AppException(MSG_EMBEDDING_UNAVAILABLE, status_code=503) from None
        except EmbeddingError as e:
            logger.error("Embedding failed: %s", e)  # our own fixed reasons only, never OpenAI text
            raise AppException(MSG_SERVER_ERROR, status_code=500) from None
        if len(vectors) != len(targets):
            logger.error("Embedding returned %d vectors for %d inputs", len(vectors), len(targets))
            raise AppException(MSG_SERVER_ERROR, status_code=500)
        for child, vector in zip(targets, vectors, strict=True):
            child.embedding = vector

    # ------------------------------------------------------------------ store

    def store(self, plan: DocumentChunkPlan, *, document_id: str, user_id: str, batch_id: str,
              filename: str, created_at: datetime) -> ChunkCounts:
        """Insert the parents, collect their MongoDB ids, then add the children to Chroma (FR-6, FR-7)."""
        if not plan.parents:
            return ChunkCounts()
        if any(child.embedding is None for parent in plan.parents for child in parent.children):
            logger.error("Child chunks stored before they were embedded: document_id=%s", document_id)
            raise AppException(MSG_SERVER_ERROR, status_code=500)

        model = self.embedding_model
        parent_documents = [
            self._parent_document(index, parent, document_id, user_id, batch_id, filename, model, created_at)
            for index, parent in enumerate(plan.parents)
        ]
        try:
            parent_ids = self._repo.insert_many(parent_documents)
        except PyMongoError as e:
            logger.error("Storing parent chunks failed: %s document_id=%s", type(e).__name__, document_id)
            raise AppException(MSG_SERVER_ERROR, status_code=500) from None
        if len(parent_ids) != len(parent_documents):
            logger.error("Parent insert returned %d ids for %d chunks", len(parent_ids), len(parent_documents))
            raise AppException(MSG_SERVER_ERROR, status_code=500)

        ids, embeddings, texts, metadatas = [], [], [], []
        for parent_index, (parent, parent_id) in enumerate(zip(plan.parents, parent_ids, strict=True)):
            for child_index, child in enumerate(parent.children):
                ids.append(f"{parent_id}:{child_index}")
                embeddings.append(child.embedding)
                texts.append(child.chunk.text)
                metadatas.append({
                    "parent_id": parent_id,
                    "document_id": document_id,
                    "user_id": user_id,
                    "batch_id": batch_id,
                    "filename": filename,
                    "parent_index": parent_index,
                    "child_index": child_index,
                    "token_count": child.chunk.token_count,
                    "page_start": child.page_start,
                    "page_end": child.page_end,
                    "embedding_model": model,
                })
        try:
            self._vectors.add(ids, embeddings, texts, metadatas, batch_size=CHROMA_ADD_BATCH_SIZE)
        except AppException:
            raise  # e.g. Chroma not connected: already a clean 500
        except Exception as e:  # noqa: BLE001 - chromadb raises several unrelated exception types
            logger.error("Storing child chunks failed: %s document_id=%s", type(e).__name__, document_id)
            raise AppException(MSG_SERVER_ERROR, status_code=500) from None

        logger.info("Chunks stored: document_id=%s parents=%d children=%d", document_id, len(parent_ids), len(ids))
        return ChunkCounts(parents=len(parent_ids), children=len(ids))

    def delete_batch(self, batch_id: str) -> None:
        """Best-effort removal of a failed batch from Chroma and ``parent_chunks``. Never raises (FR-4.4)."""
        # Clean-up must not replace the original error, so every failure here is logged and dropped.
        try:
            self._vectors.delete_by_batch_id(batch_id)
        except Exception as e:  # noqa: BLE001
            logger.error("Child chunk clean-up failed %s: batch_id=%s", type(e).__name__, batch_id)
        try:
            self._repo.delete_by_batch_id(batch_id)
        except Exception as e:  # noqa: BLE001
            logger.error("Parent chunk clean-up failed %s: batch_id=%s", type(e).__name__, batch_id)

    @staticmethod
    def _parent_document(index: int, parent: ParentPlan, document_id: str, user_id: str, batch_id: str,
                         filename: str, model: str, created_at: datetime) -> dict:
        """FR-6.3."""
        return {
            "user_id": user_id,
            "document_id": document_id,
            "batch_id": batch_id,
            "filename": filename,
            "chunk_index": index,
            "text": parent.chunk.text,
            "token_count": parent.chunk.token_count,
            "char_start": parent.chunk.start,
            "char_end": parent.chunk.end,
            "page_start": parent.page_start,
            "page_end": parent.page_end,
            "child_count": len(parent.children),
            "embedding_model": model,
            "created_at": created_at,
        }
