"""Read access to the ``users`` collection for login (spec 04 FR-5)."""

import logging

from src.db.mongo_connection import MongoDBConnection

logger = logging.getLogger(__name__)

USERS_COLLECTION = "users"


class LoginRepository:

    @property
    def _collection(self):
        return MongoDBConnection.get_collection(USERS_COLLECTION)

    def find_by_username_normalized(self, username_normalized: str) -> dict | None:
        """Return ``{"id", "username", "password_hash"}`` or None. Uses the unique signup index.

        The document is never logged: it holds the password hash.
        """
        logger.info("Finding user for login: username=%s", username_normalized)
        document = self._collection.find_one(
            {"username_normalized": username_normalized},
            {"_id": 1, "username": 1, "password_hash": 1},
        )
        if document is None:
            return None
        return {
            "id": str(document["_id"]),
            "username": document.get("username"),
            "password_hash": document.get("password_hash"),
        }
