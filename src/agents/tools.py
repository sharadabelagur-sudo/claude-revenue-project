"""Retrieval tools of the chat workflow (spec 11 FR-5).

Both tools delegate to a service: ``vector_search`` (spec 13) to ``src/services/vector_retrieval.py`` and
``graph_search`` (spec 12) to ``src/services/graph_retrieval.py``. Each service is built lazily on the
first call, so importing ``src.agents`` does no I/O and needs no API key. Tools never raise
``AppException`` and never log the query text, the username or the user id.
"""

import functools
import logging
from collections.abc import Callable
from typing import Protocol

from src.agents.state import RetrievalResult
from src.services.graph_retrieval import GraphRetrievalService
from src.services.vector_retrieval import VectorRetrievalService
from src.utils.exception import AppException

logger = logging.getLogger(__name__)


class RetrievalTool(Protocol):
    def __call__(self, query: str, *, username: str, user_id: str) -> RetrievalResult: ...


def make_vector_search(service_factory: Callable[[], VectorRetrievalService]) -> RetrievalTool:
    """Spec 13 FR-7: a ``RetrievalTool`` over ``VectorRetrievalService.search``.

    ``ok`` -> one item holding the concatenated parent texts; ``empty`` -> no items; ``AppException`` ->
    ``failed``. Any other exception propagates and ``RetrievalAgent`` turns it into ``failed``.
    ``username`` is accepted but not used: the search is scoped by ``user_id``.
    """

    def vector_search(query: str, *, username: str, user_id: str) -> RetrievalResult:
        try:
            result = service_factory().search(query, user_id=user_id)
        except AppException as e:
            logger.warning("vector_search failed: status=%d", e.status_code)
            return {"source": "vector", "status": "failed", "items": []}
        if result.status == "empty" or not result.context:
            return {"source": "vector", "status": "empty", "items": []}
        metadata = {
            "sources": [{"filename": s.filename, "page_start": s.page_start, "page_end": s.page_end}
                        for s in result.sources],
            "chunks": result.hits,
        }
        return {"source": "vector", "status": "ok", "items": [{"text": result.context, "metadata": metadata}]}

    return vector_search


def make_graph_search(service_factory: Callable[[], GraphRetrievalService]) -> RetrievalTool:
    """Spec 12 FR-11: a ``RetrievalTool`` over ``GraphRetrievalService.search``.

    ``AppException`` (Neo4j off, invalid DSL, LLM or Neo4j failure) -> ``failed`` with no items; any other
    exception propagates and ``RetrievalAgent`` turns it into ``failed``. ``username`` and ``user_id`` are
    accepted but not used: the knowledge graph is shared.
    """

    def graph_search(query: str, *, username: str, user_id: str) -> RetrievalResult:
        try:
            result = service_factory().search(query)
        except AppException as e:
            logger.warning("graph_search failed: status=%d", e.status_code)
            return {"source": "graph", "status": "failed", "items": []}
        metadata = {"rows": result.rows, "truncated": result.truncated,
                    "labels": list(result.labels), "relationships": list(result.relationships)}
        return {"source": "graph", "status": result.status,
                "items": [{"text": result.answer, "metadata": metadata}]}

    return graph_search


@functools.cache
def _default_vector_service() -> VectorRetrievalService:
    return VectorRetrievalService()


@functools.cache
def _default_graph_service() -> GraphRetrievalService:
    return GraphRetrievalService()


vector_search = make_vector_search(_default_vector_service)
graph_search = make_graph_search(_default_graph_service)
