"""Vector RAG retrieval (spec 13 FR-4): question -> query embedding -> top-3 child chunks in Chroma ->
their parent chunks in MongoDB -> one context string.

Only the asking user's chunks are searched (``where user_id``), and parents are checked again against
``user_id``. Every failure becomes an ``AppException`` (503 when OpenAI is unavailable, 500 otherwise);
``vector_search`` turns those into a ``failed`` retrieval result. Logs carry counts, statuses and
durations only: never the question, chunk text, file names, ids or the user.

Must not import ``src.agents`` (import cycle through ``src.agents.tools``).
"""

import logging
import time
from dataclasses import dataclass
from typing import Any, Literal

from pymongo.errors import PyMongoError

from src.repository.chunking import ChildChunkVectorRepository, ChunkingRepository
from src.utils.embeddings import EmbeddingClient, EmbeddingError, EmbeddingUnavailableError
from src.utils.exception import AppException

logger = logging.getLogger(__name__)

VECTOR_TOP_K = 3                  # child chunks requested from Chroma (story AC)
PARENT_SEPARATOR = "\n\n"         # between parent texts in the context string

MSG_VECTOR_UNAVAILABLE = "The document search service is not available."
MSG_VECTOR_SEARCH_FAILED = "Document search failed."


@dataclass(frozen=True)
class VectorSource:
    filename: str
    page_start: int
    page_end: int


@dataclass(frozen=True)
class VectorSearchResult:
    status: Literal["ok", "empty"]
    context: str                            # "" when status == "empty"
    sources: tuple[VectorSource, ...] = ()  # one per parent, in context order
    hits: int = 0                           # child chunks returned by Chroma


EMPTY = VectorSearchResult("empty", "")


def _failed(step: str, error: BaseException, message: str = MSG_VECTOR_SEARCH_FAILED,
            status_code: int = 500) -> AppException:
    logger.error("Vector search failed: step=%s error=%s", step, type(error).__name__)
    return AppException(message, status_code=status_code)


def _source(parent: dict[str, Any]) -> VectorSource:
    def page(key: str) -> int:
        value = parent.get(key)
        return value if isinstance(value, int) and not isinstance(value, bool) else 0

    filename = parent.get("filename")
    return VectorSource(filename if isinstance(filename, str) else "", page("page_start"), page("page_end"))


class VectorRetrievalService:
    def __init__(self, embedder: Any = None, vectors: Any = None, parents: Any = None) -> None:
        self._embedder = embedder or EmbeddingClient()
        self._vectors = vectors or ChildChunkVectorRepository()
        self._parents = parents or ChunkingRepository()

    def search(self, question: str, *, user_id: str) -> VectorSearchResult:
        started = time.perf_counter()
        if not isinstance(user_id, str) or not user_id.strip():
            logger.error("Vector search failed: step=input error=missing_user_id")
            raise AppException(MSG_VECTOR_SEARCH_FAILED, status_code=500)
        where = {"user_id": user_id}

        # Step 1: no chunks for this user -> no OpenAI call.
        try:
            has_chunks = self._vectors.has_chunks(where)
        except AppException:
            raise  # e.g. Chroma not connected: already a clean 500
        except Exception as e:  # noqa: BLE001 - chromadb raises several unrelated exception types
            raise _failed("has_chunks", e) from None
        if not has_chunks:
            logger.info("Vector search: status=empty reason=no_chunks")
            return EMPTY

        # Step 2: embed the question.
        vector = self._embed(question)

        # Step 3: top-k children of this user.
        try:
            hits = self._vectors.query_by_embedding(vector, n_results=VECTOR_TOP_K, where=where)
        except AppException:
            raise
        except Exception as e:  # noqa: BLE001
            raise _failed("query", e) from None

        # Steps 4-5: parent ids, deduplicated in rank order.
        ids: list[str] = []
        bad_hits = 0
        for hit in hits:
            metadata = hit.get("metadata") if isinstance(hit, dict) else None
            parent_id = metadata.get("parent_id") if isinstance(metadata, dict) else None
            if isinstance(parent_id, str) and parent_id.strip():
                ids.append(parent_id)
            else:
                bad_hits += 1
        ids = list(dict.fromkeys(ids))
        if bad_hits:
            logger.warning("Vector search: %d hits without a parent id", bad_hits)
        if not ids:
            return self._done(EMPTY, started, hits=len(hits), bad_hits=bad_hits)

        # Step 6: load the parents.
        try:
            rows = self._parents.find_parent_chunks_by_ids(ids)
        except AppException:
            raise
        except PyMongoError as e:
            raise _failed("parents", e) from None

        # Step 7: same user, non-blank text, rank order.
        by_id: dict[str, dict] = {}
        foreign = 0
        for row in rows or []:
            if not isinstance(row, dict) or row.get("id") not in ids:
                continue
            if row.get("user_id") != user_id:
                foreign += 1
                continue
            text = row.get("text")
            if isinstance(text, str) and text.strip():
                by_id[row["id"]] = row
        if foreign:
            logger.warning("Vector search: dropped %d parents of another user", foreign)
        ordered = [by_id[pid] for pid in ids if pid in by_id]
        missing = len(ids) - len(ordered)
        if not ordered:
            return self._done(EMPTY, started, hits=len(hits), bad_hits=bad_hits, missing=missing)

        # Steps 8-9.
        context = PARENT_SEPARATOR.join(row["text"] for row in ordered)
        result = VectorSearchResult("ok", context, tuple(_source(row) for row in ordered), hits=len(hits))
        return self._done(result, started, hits=len(hits), bad_hits=bad_hits, missing=missing)

    def _embed(self, question: str) -> Any:
        try:
            vectors = self._embedder.embed([question])
        except EmbeddingUnavailableError as e:
            raise _failed("embed", e, MSG_VECTOR_UNAVAILABLE, 503) from None
        except EmbeddingError as e:
            raise _failed("embed", e) from None
        if not isinstance(vectors, list) or len(vectors) != 1:
            logger.error("Vector search failed: step=embed error=unexpected_vector_count")
            raise AppException(MSG_VECTOR_SEARCH_FAILED, status_code=500)
        return vectors[0]

    @staticmethod
    def _done(result: VectorSearchResult, started: float, *, hits: int, bad_hits: int = 0,
              missing: int = 0) -> VectorSearchResult:
        logger.info(
            "Vector search: status=%s hits=%d parents=%d bad_hits=%d missing=%d context_chars=%d seconds=%.2f",
            result.status, hits, len(result.sources), bad_hits, missing, len(result.context),
            time.perf_counter() - started,
        )
        return result
