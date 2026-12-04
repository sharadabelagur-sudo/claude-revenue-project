"""Data access for parent chunks (MongoDB ``parent_chunks``) and PDF child chunks (Chroma ``child_chunks``).

Spec 07 FR-6 and FR-7. Never log chunk text or embeddings: only counts and ids. (Spec 09 removed the
table ``row_chunks`` collection.)
"""

import logging
from collections.abc import Sequence

import numpy
from bson import ObjectId
from pymongo import ASCENDING, DESCENDING
from pymongo.errors import PyMongoError

from src.db.chroma_connection import ChromaDBConnection
from src.db.mongo_connection import MongoDBConnection

logger = logging.getLogger(__name__)

PARENT_CHUNKS_COLLECTION = "parent_chunks"
CHILD_CHUNKS_COLLECTION = "child_chunks"
DEFAULT_CHROMA_ADD_BATCH_SIZE = 500

# Spec 13 FR-6.4: the parent fields vector retrieval needs.
PARENT_FIELDS = {"text": 1, "user_id": 1, "document_id": 1, "filename": 1,
                 "chunk_index": 1, "page_start": 1, "page_end": 1}


class ChunkingRepository:
    """Parent chunks in MongoDB."""

    @property
    def _collection(self):
        return MongoDBConnection.get_collection(PARENT_CHUNKS_COLLECTION)

    def insert_many(self, parents: list[dict]) -> list[str]:
        """Insert in order and return MongoDB's generated ids as strings, in the same order."""
        document_ids = sorted({p.get("document_id") for p in parents if p.get("document_id")})
        logger.info("Inserting %d parent chunks: document_id=%s", len(parents), ",".join(document_ids))
        result = self._collection.insert_many(parents, ordered=True)
        return [str(inserted_id) for inserted_id in result.inserted_ids]

    def delete_by_batch_id(self, batch_id: str) -> int:
        logger.info("Deleting parent chunks: batch_id=%s", batch_id)
        return self._collection.delete_many({"batch_id": batch_id}).deleted_count

    def find_by_document_id(self, document_id: str) -> list[dict]:
        logger.info("Finding parent chunks: document_id=%s", document_id)
        parents = []
        for row in self._collection.find({"document_id": document_id}).sort("chunk_index", ASCENDING):
            row["id"] = str(row.pop("_id"))
            parents.append(row)
        return parents

    def find_parent_chunks_by_ids(self, parent_ids: list[str]) -> list[dict]:
        """Parents by MongoDB id (spec 13 FR-6). Order is not guaranteed; ``_id`` becomes the string ``id``."""
        logger.info("Finding parent chunks by id: count=%d", len(parent_ids))
        unique = list(dict.fromkeys(parent_ids))
        object_ids = [ObjectId(pid) for pid in unique if isinstance(pid, str) and ObjectId.is_valid(pid)]
        if len(object_ids) < len(unique):
            logger.warning("Skipped %d invalid parent ids", len(unique) - len(object_ids))
        if not object_ids:
            return []
        try:
            rows = list(self._collection.find({"_id": {"$in": object_ids}}, PARENT_FIELDS))
        except PyMongoError as e:
            logger.error("Finding parent chunks failed: %s", type(e).__name__)
            raise
        for row in rows:
            row["id"] = str(row.pop("_id"))
        return rows

    def ensure_indexes(self) -> None:
        logger.info("Ensuring indexes on %s", PARENT_CHUNKS_COLLECTION)
        self._collection.create_index(
            [("document_id", ASCENDING), ("chunk_index", ASCENDING)], name="document_chunk", unique=True,
        )
        self._collection.create_index([("batch_id", ASCENDING)], name="batch_id")
        self._collection.create_index([("user_id", ASCENDING), ("created_at", DESCENDING)], name="user_created")


class _ChromaVectorRepository:
    """Shared Chroma access for chunk collections. Subclasses set ``collection_name``."""

    collection_name: str = ""

    @property
    def _collection(self):
        return ChromaDBConnection.get_collection(self.collection_name)

    def add(self, ids: Sequence[str], embeddings: Sequence[numpy.ndarray], documents: Sequence[str],
            metadatas: Sequence[dict], batch_size: int = DEFAULT_CHROMA_ADD_BATCH_SIZE) -> int:
        logger.info("Adding %d chunks: collection=%s", len(ids), self.collection_name)
        collection = self._collection
        for offset in range(0, len(ids), batch_size):
            end = offset + batch_size
            collection.add(
                ids=list(ids[offset:end]),
                embeddings=list(embeddings[offset:end]),
                documents=list(documents[offset:end]),
                metadatas=list(metadatas[offset:end]),
            )
        return len(ids)

    def delete_by_batch_id(self, batch_id: str) -> None:
        logger.info("Deleting chunks: collection=%s batch_id=%s", self.collection_name, batch_id)
        self._collection.delete(where={"batch_id": batch_id})

    def count(self) -> int:
        logger.info("Counting chunks: collection=%s", self.collection_name)
        return self._collection.count()


class ChildChunkVectorRepository(_ChromaVectorRepository):
    """PDF child chunks with embeddings in the in-memory Chroma collection ``child_chunks``."""

    collection_name = CHILD_CHUNKS_COLLECTION

    def get_by_parent_id(self, parent_id: str) -> dict:
        logger.info("Getting child chunks: parent_id=%s", parent_id)
        return self._collection.get(where={"parent_id": parent_id}, include=["documents", "metadatas"])

    def has_chunks(self, where: dict) -> bool:
        """Whether any child matches ``where`` (spec 13 FR-5)."""
        logger.info("Checking for chunks: collection=%s", self.collection_name)
        return bool(self._collection.get(where=where, limit=1, include=[])["ids"])

    def query_by_embedding(self, embedding: numpy.ndarray, *, n_results: int, where: dict) -> list[dict]:
        """Nearest children of one query vector, best first: ``[{"id", "metadata", "distance"}]`` (FR-5)."""
        logger.info("Querying chunks: collection=%s n_results=%d", self.collection_name, n_results)
        result = self._collection.query(
            query_embeddings=[embedding], n_results=n_results, where=where,
            include=["metadatas", "distances"],
        )
        ids = (result.get("ids") or [[]])[0]
        metadatas = (result.get("metadatas") or [[]])[0]
        distances = (result.get("distances") or [[]])[0]
        return [{"id": i, "metadata": dict(m or {}), "distance": float(d)}
                for i, m, d in zip(ids, metadatas, distances, strict=True)]
