"""MongoDB connection singleton.

Collections index:
    users      - registered accounts (signup, login)
    documents      - uploaded files and their extracted content (upload)
    parent_chunks  - ~500-token parent chunks of uploaded PDFs (chunking)
"""

import logging

from pymongo import MongoClient
from pymongo.collection import Collection
from pymongo.database import Database

from src.utils.exception import AppException

logger = logging.getLogger(__name__)


class MongoDBConnection:
    _client: MongoClient | None = None
    _db: Database | None = None

    @classmethod
    def connect(cls, uri: str, database_name: str, server_selection_timeout_ms: int = 5000) -> None:
        """Create the shared client. Calling it again replaces the previous connection."""
        cls.close()
        logger.info("Connecting to MongoDB database: %s", database_name)
        cls._client = MongoClient(uri, serverSelectionTimeoutMS=server_selection_timeout_ms, tz_aware=True)
        cls._db = cls._client[database_name]

    @classmethod
    def get_collection(cls, name: str) -> Collection:
        if cls._db is None:
            logger.error("MongoDB used before connect(): collection=%s", name)
            raise AppException("Something went wrong. Please try again later.", status_code=500)
        return cls._db[name]

    @classmethod
    def get_database(cls) -> Database:
        if cls._db is None:
            raise AppException("Something went wrong. Please try again later.", status_code=500)
        return cls._db

    @classmethod
    def close(cls) -> None:
        if cls._client is not None:
            cls._client.close()
        cls._client = None
        cls._db = None
