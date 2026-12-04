"""Data access for the ``users`` collection used by signup."""

import logging

from pymongo import ASCENDING

from src.db.mongo_connection import MongoDBConnection

logger = logging.getLogger(__name__)

USERS_COLLECTION = "users"


class SignupRepository:

    @property
    def _collection(self):
        return MongoDBConnection.get_collection(USERS_COLLECTION)

    def find_by_username_normalized(self, username_normalized: str) -> dict | None:
        logger.info("Finding user by normalized username: %s", username_normalized)
        return self._collection.find_one({"username_normalized": username_normalized}, {"_id": 1})

    def insert(self, document: dict) -> str:
        # Never log the document: it holds the password hash.
        logger.info("Inserting user: username=%s", document.get("username"))
        result = self._collection.insert_one(document)
        return str(result.inserted_id)

    def ensure_indexes(self) -> None:
        logger.info("Ensuring unique index on %s.username_normalized", USERS_COLLECTION)
        self._collection.create_index(
            [("username_normalized", ASCENDING)], unique=True, name="uniq_username_normalized"
        )
