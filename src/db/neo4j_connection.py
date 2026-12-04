"""Neo4j driver singleton (spec 09 FR-8.1), same shape as ``MongoDBConnection``.

Labels index (data labels written by the KG pipeline; schema in ``ontology/seed/ontology_seed.py``):
    Quarter, Industry, Region, Account, ServiceOffering, Technology, SalesRep, PipelineStage, Deal,
    LossReason, Competitor, Skill, Employee, Project, DeliveryIssue, RevenueRecord, RevenueForecast
Meta labels (seed script only, never written by the app): NodeClass, PropertyDef, RelationshipType

The driver is thread-safe and shared; repositories open one session per call. Only repository classes
may use this module (api-design.md §12).
"""

import logging

from neo4j import Driver, GraphDatabase

from src.utils.exception import AppException

logger = logging.getLogger(__name__)

MSG_SERVER_ERROR = "Something went wrong. Please try again later."
# The driver retries managed transactions for 30 s by default. Uploads wait for the KG, so an unreachable
# Neo4j must fail fast instead (spec 09 NFR-2).
MAX_TRANSACTION_RETRY_SECONDS = 2.0


class Neo4jConnection:
    _driver: Driver | None = None
    _database: str | None = None

    @classmethod
    def connect(cls, uri: str, user: str, password: str, database: str | None = None,
                connection_timeout: float = 5.0) -> None:
        """Create the shared driver. Calling it again replaces the previous one. Does not contact the server."""
        cls.close()
        logger.info("Connecting to Neo4j (database=%s)", database or "default")
        cls._driver = GraphDatabase.driver(uri, auth=(user, password), connection_timeout=connection_timeout,
                                           max_transaction_retry_time=MAX_TRANSACTION_RETRY_SECONDS)
        cls._database = database or None

    @classmethod
    def is_connected(cls) -> bool:
        return cls._driver is not None

    @classmethod
    def get_driver(cls) -> Driver:
        if cls._driver is None:
            logger.error("Neo4j used before connect()")
            raise AppException(MSG_SERVER_ERROR, status_code=500)
        return cls._driver

    @classmethod
    def get_database(cls) -> str | None:
        return cls._database

    @classmethod
    def verify(cls) -> None:
        """Contact the server; raises the driver's exception when it cannot be reached."""
        cls.get_driver().verify_connectivity()

    @classmethod
    def close(cls) -> None:
        if cls._driver is not None:
            try:
                cls._driver.close()
            except Exception as e:  # noqa: BLE001 - closing must never fail shutdown
                logger.error("Neo4j driver close failed: %s", type(e).__name__)
        cls._driver = None
        cls._database = None
