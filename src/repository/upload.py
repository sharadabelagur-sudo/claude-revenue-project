"""Data access for the ``documents`` collection used by upload (spec 06 FR-7).

Never log document contents: only counts and ids.
"""

import logging

from pymongo import ASCENDING, DESCENDING

from src.db.mongo_connection import MongoDBConnection

logger = logging.getLogger(__name__)

DOCUMENTS_COLLECTION = "documents"


class UploadRepository:

    @property
    def _collection(self):
        return MongoDBConnection.get_collection(DOCUMENTS_COLLECTION)

    def insert_many(self, documents: list[dict]) -> list[str]:
        batch_ids = sorted({d.get("batch_id") for d in documents if d.get("batch_id")})
        logger.info("Inserting %d documents: batch_id=%s", len(documents), ",".join(batch_ids))
        result = self._collection.insert_many(documents, ordered=True)
        return [str(inserted_id) for inserted_id in result.inserted_ids]

    def delete_by_batch_id(self, batch_id: str) -> int:
        logger.info("Deleting documents: batch_id=%s", batch_id)
        return self._collection.delete_many({"batch_id": batch_id}).deleted_count

    def ensure_indexes(self) -> None:
        logger.info("Ensuring indexes on %s", DOCUMENTS_COLLECTION)
        self._collection.create_index([("user_id", ASCENDING), ("created_at", DESCENDING)], name="user_created")
        self._collection.create_index([("batch_id", ASCENDING)], name="batch_id")
