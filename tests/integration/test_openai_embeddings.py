"""Optional live check against OpenAI (spec 07 FR-11.3, AC-8).

Runs only with ``RUN_OPENAI_TESTS=1`` and a real key in ``OPENAI_API_KEY_LIVE`` (the suite forces
``OPENAI_API_KEY`` to a dummy value). Costs a fraction of a cent.
"""

import os

import openai
import pytest

from src.utils import embeddings as embeddings_module
from src.utils.embeddings import EmbeddingClient

REAL_OPENAI = openai.OpenAI  # captured before the autouse guard in conftest replaces it

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_OPENAI_TESTS") != "1" or not os.getenv("OPENAI_API_KEY_LIVE"),
    reason="live OpenAI test: set RUN_OPENAI_TESTS=1 and OPENAI_API_KEY_LIVE",
)


def test_live_embeddings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(embeddings_module.openai, "OpenAI", REAL_OPENAI)
    monkeypatch.setenv("OPENAI_API_KEY", os.environ["OPENAI_API_KEY_LIVE"])
    vectors = EmbeddingClient().embed(["Quarterly revenue grew.", "Customer churn fell."])
    assert len(vectors) == 2
    assert vectors[0].shape == vectors[1].shape and vectors[0].shape[0] > 0
