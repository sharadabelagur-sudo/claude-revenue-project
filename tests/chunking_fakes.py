"""Test doubles for the chunking pipeline (spec 07 FR-11.2). No test calls OpenAI."""

import hashlib

import numpy

from src.utils.embeddings import EmbeddingError

FAKE_DIMENSION = 8


def fake_vector(text: str) -> numpy.ndarray:
    """Deterministic float32 vector seeded from the text."""
    seed = int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], "big")
    return numpy.random.default_rng(seed).random(FAKE_DIMENSION, dtype=numpy.float32)


class FakeEmbeddingClient:
    """Stands in for ``EmbeddingClient``: records inputs, returns ``fake_vector`` or raises ``error``."""

    def __init__(self, model: str = "text-embedding-3-small") -> None:
        self.model = model
        self.calls: list[list[str]] = []
        self.batch_sizes: list[int] = []
        self.token_counts: list[list[int] | None] = []
        self.max_batch_tokens: list[int | None] = []
        self.error: EmbeddingError | None = None

    @property
    def texts(self) -> list[str]:
        return [text for call in self.calls for text in call]

    def embed(self, texts: list[str], batch_size: int = 256, *, token_counts: list[int] | None = None,
              max_batch_tokens: int | None = None) -> list[numpy.ndarray]:
        self.calls.append(list(texts))
        self.batch_sizes.append(batch_size)
        self.token_counts.append(None if token_counts is None else list(token_counts))
        self.max_batch_tokens.append(max_batch_tokens)
        if self.error is not None:
            raise self.error
        return [fake_vector(text) for text in texts]


def long_text(sentences: int, seed: int = 0) -> str:
    """Readable multi-sentence text with paragraph breaks; about 12 tokens per sentence."""
    import random

    rng = random.Random(seed)
    words = ("revenue forecast pipeline customer churn quarter growth margin segment "
             "retention pricing analysis market region product signal").split()
    out = []
    for i in range(sentences):
        sentence = " ".join(rng.choice(words) for _ in range(rng.randint(6, 14))).capitalize() + "."
        out.append(sentence + ("\n\n" if i % 7 == 6 else " "))
    return "".join(out).strip()
