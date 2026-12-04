"""In-memory ChromaDB connection singleton (spec 07 FR-7.1).

Collections index:
    child_chunks  - ~100-token child chunks of uploaded PDFs with OpenAI embeddings (chunking)
    (row_chunks was removed by spec 09: CSV/XLS/XLSX files now go to the knowledge graph only)

The client is ``chromadb.EphemeralClient``: everything is lost when the process stops. Only repository
classes may use this module (api-design.md §12).
"""

import logging
import threading

import chromadb
from chromadb.api import ClientAPI
from chromadb.api.models.Collection import Collection
from chromadb.config import Settings

from src.utils.exception import AppException

logger = logging.getLogger(__name__)

MSG_SERVER_ERROR = "Something went wrong. Please try again later."


class ChromaDBConnection:
    _client: ClientAPI | None = None
    _collections: dict[str, Collection] = {}
    _lock = threading.Lock()

    @classmethod
    def connect(cls) -> None:
        """Create the shared in-memory client. Calling it again replaces the previous one."""
        cls.close()
        logger.info("Starting in-memory ChromaDB")
        # Telemetry off: no usage data is sent to a third party (NFR-1).
        cls._client = chromadb.EphemeralClient(settings=Settings(anonymized_telemetry=False, allow_reset=True))

    @classmethod
    def get_collection(cls, name: str) -> Collection:
        if cls._client is None:
            logger.error("ChromaDB used before connect(): collection=%s", name)
            raise AppException(MSG_SERVER_ERROR, status_code=500)
        with cls._lock:
            collection = cls._collections.get(name)
            if collection is None:
                # embedding_function=None: we always pass our own OpenAI vectors, so Chroma must not
                # download or run its default ONNX model.
                collection = cls._client.get_or_create_collection(
                    name, embedding_function=None, configuration={"hnsw": {"space": "cosine"}},
                )
                cls._collections[name] = collection
            return collection

    @classmethod
    def reset(cls) -> None:
        """Delete every collection (tests only)."""
        with cls._lock:
            cls._collections = {}
            if cls._client is not None:
                cls._client.reset()

    @classmethod
    def close(cls) -> None:
        # In-process Ephemeral clients share one store, so clear it: a later connect() starts empty.
        cls.reset()
        cls._client = None
