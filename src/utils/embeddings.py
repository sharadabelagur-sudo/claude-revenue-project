"""OpenAI embeddings for PDF child chunks and table row chunks (spec 07 FR-5, spec 08 FR-5).

``OPENAI_API_KEY`` and ``OPENAI_EMBEDDINGS_MODEL`` are read from the environment when the client is
first used; ``src/main.py`` loads ``.env`` with ``load_dotenv()``. The key, the input texts and the
vectors are never logged, and OpenAI error text is never put in our messages (NFR-1).
"""

import logging
import os
import threading
import time

import numpy
import openai

logger = logging.getLogger(__name__)

DEFAULT_EMBEDDINGS_MODEL = "text-embedding-3-small"
DEFAULT_BATCH_SIZE = 256
REQUEST_TIMEOUT_SECONDS = 30.0
MAX_RETRIES = 2

_UNAVAILABLE = (openai.APIConnectionError, openai.RateLimitError, openai.InternalServerError)


class EmbeddingError(ValueError):
    """Embeddings could not be created (configuration, bad request, bad response). Maps to 500."""


class EmbeddingUnavailableError(EmbeddingError):
    """OpenAI is unreachable, timed out, rate-limited or failing. Maps to 503."""


def _batch_ranges(count: int, batch_size: int, token_counts: list[int] | None,
                  max_batch_tokens: int | None) -> list[tuple[int, int]]:
    """``(start, end)`` slices: by count only, or also closed before a text would pass the token budget."""
    batch_size = max(batch_size, 1)
    if token_counts is None or max_batch_tokens is None:
        return [(start, min(start + batch_size, count)) for start in range(0, count, batch_size)]
    ranges: list[tuple[int, int]] = []
    start, tokens = 0, 0
    for index, text_tokens in enumerate(token_counts):
        if index > start and (index - start >= batch_size or tokens + text_tokens > max_batch_tokens):
            ranges.append((start, index))
            start, tokens = index, 0
        tokens += text_tokens
    if start < count:
        ranges.append((start, count))
    return ranges


class EmbeddingClient:
    def __init__(self) -> None:
        self._client: openai.OpenAI | None = None
        self._lock = threading.Lock()

    @property
    def model(self) -> str:
        return os.getenv("OPENAI_EMBEDDINGS_MODEL", "").strip() or DEFAULT_EMBEDDINGS_MODEL

    def _get_client(self) -> openai.OpenAI:
        with self._lock:
            if self._client is None:
                api_key = os.getenv("OPENAI_API_KEY", "").strip()
                if not api_key:
                    raise EmbeddingError("OpenAI API key is not configured")
                self._client = openai.OpenAI(api_key=api_key, timeout=REQUEST_TIMEOUT_SECONDS,
                                             max_retries=MAX_RETRIES)
            return self._client

    def embed(self, texts: list[str], batch_size: int = DEFAULT_BATCH_SIZE, *,
              token_counts: list[int] | None = None, max_batch_tokens: int | None = None) -> list[numpy.ndarray]:
        """One float32 vector per text, in input order.

        Sends at most ``batch_size`` texts per call. With ``token_counts`` and ``max_batch_tokens``, a call
        also stays within ``max_batch_tokens`` tokens; a single text over the budget is sent alone
        (spec 08 FR-5).
        """
        if token_counts is not None and len(token_counts) != len(texts):
            raise EmbeddingError("unexpected embedding input")
        if not texts:
            return []
        client = self._get_client()
        model = self.model
        vectors: list[numpy.ndarray] = []
        dimension: int | None = None
        for start, end in _batch_ranges(len(texts), batch_size, token_counts, max_batch_tokens):
            batch = texts[start:end]
            started = time.perf_counter()
            try:
                response = client.embeddings.create(model=model, input=batch, encoding_format="float")
            except _UNAVAILABLE as e:
                logger.error("Embedding request failed: %s status=%s", type(e).__name__, getattr(e, "status_code", None))
                raise EmbeddingUnavailableError("embedding service unavailable") from None
            except openai.OpenAIError as e:
                logger.error("Embedding request rejected: %s status=%s", type(e).__name__, getattr(e, "status_code", None))
                raise EmbeddingError("embedding request failed") from None

            data = sorted(response.data, key=lambda item: item.index)
            if len(data) != len(batch):
                logger.error("Embedding response has %d vectors for %d inputs", len(data), len(batch))
                raise EmbeddingError("unexpected embedding response")
            for item in data:
                vector = numpy.asarray(item.embedding, dtype=numpy.float32)
                if dimension is None:
                    dimension = vector.shape[0]
                if vector.ndim != 1 or vector.shape[0] != dimension or dimension == 0:
                    logger.error("Embedding response has inconsistent vector dimensions")
                    raise EmbeddingError("unexpected embedding response")
                vectors.append(vector)

            usage = getattr(response, "usage", None)
            logger.info(
                "Embedded batch: model=%s inputs=%d tokens=%s seconds=%.2f",
                model, len(batch), getattr(usage, "total_tokens", None), time.perf_counter() - started,
            )
        return vectors
