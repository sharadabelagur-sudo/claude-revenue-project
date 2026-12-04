"""FastAPI entrypoint. Run with ``python -m src.main`` (port 8000)."""

from src.logging.logger import setup_logging

setup_logging()  # before anything else logs

import logging  # noqa: E402
import os  # noqa: E402
from collections.abc import AsyncIterator  # noqa: E402
from contextlib import asynccontextmanager  # noqa: E402

from dotenv import load_dotenv  # noqa: E402
from fastapi import FastAPI, Request  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402
from pymongo.errors import PyMongoError  # noqa: E402

load_dotenv()

from src.api.chat import chat_router  # noqa: E402
from src.api.login import login_router  # noqa: E402
from src.api.signup import signup_router  # noqa: E402
from src.api.upload import upload_router  # noqa: E402
from src.db.chroma_connection import ChromaDBConnection  # noqa: E402
from src.db.mongo_connection import MongoDBConnection  # noqa: E402
from src.db.neo4j_connection import Neo4jConnection  # noqa: E402
from src.repository.chunking import ChunkingRepository  # noqa: E402
from src.repository.knowledge_graph import KnowledgeGraphRepository  # noqa: E402
from src.repository.signup import SignupRepository  # noqa: E402
from src.repository.upload import UploadRepository  # noqa: E402
from src.utils.auth import AuthUtils  # noqa: E402
from src.utils.exception import AppException  # noqa: E402
from src.utils.ontology import OntologyError, load_ontology_context, load_ontology_schema  # noqa: E402
from src.utils.text_chunker import count_tokens  # noqa: E402

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    # Fail fast: signup issues a JWT, so a missing JWT_SECRET must stop the app, not each request.
    AuthUtils.jwt_settings()
    MongoDBConnection.connect(
        os.getenv("MONGO_URI", "mongodb://localhost:27017"),
        os.getenv("DATABASE_NAME", "decision_intelligence_db"),
    )
    ChromaDBConnection.connect()  # in memory: PDF child chunks are lost on restart (spec 07)
    try:
        SignupRepository().ensure_indexes()
        UploadRepository().ensure_indexes()
        ChunkingRepository().ensure_indexes()
    except PyMongoError as e:
        # Keep serving: requests will fail with a clean 500 until MongoDB is reachable.
        logger.error("Could not ensure MongoDB indexes at startup: %s", type(e).__name__)
    _connect_neo4j()
    _check_chunking_setup()
    yield
    Neo4jConnection.close()
    ChromaDBConnection.close()
    MongoDBConnection.close()


def _connect_neo4j() -> None:
    """Spec 09 FR-11.1: optional. Without it uploads still work and skip the knowledge graph."""
    uri, user, password = (os.getenv(name, "").strip() for name in ("NEO4J_URL", "NEO4J_USERNAME", "NEO4J_PASSWORD"))
    if not (uri and user and password):
        logger.warning("Neo4j is not configured: uploads will skip the knowledge graph")
        return
    Neo4jConnection.connect(uri, user, password, os.getenv("NEO4J_DATABASE", "").strip() or None)
    try:
        Neo4jConnection.verify()
        KnowledgeGraphRepository().ensure_constraints()
    except Exception as e:  # noqa: BLE001 - keep serving; KG writes report graph_unavailable until it is up
        logger.error("Neo4j is not reachable at startup: %s", type(e).__name__)


def _check_chunking_setup() -> None:
    """Spec 07 FR-9.2/9.3, spec 09 FR-11.2: warn, but keep serving."""
    if not os.getenv("OPENAI_API_KEY", "").strip():
        logger.warning("OPENAI_API_KEY is not set: PDF uploads will fail, knowledge-graph extraction is disabled "
                       "and chat requests will fail")
    try:
        count_tokens("warm-up")  # tiktoken downloads and caches its encoding file on first use
    except Exception as e:  # noqa: BLE001 - network, disk or tiktoken errors
        logger.error("Tokenizer could not be loaded: %s. PDF uploads and knowledge-graph extraction will fail",
                     type(e).__name__)
    try:
        load_ontology_schema()
        load_ontology_context()
    except OntologyError as e:
        logger.error("Ontology could not be loaded: %s. Knowledge-graph extraction is disabled", e)


app = FastAPI(title="Decision Intelligence API", lifespan=lifespan)


@app.exception_handler(AppException)
async def app_exception_handler(_request: Request, exc: AppException) -> JSONResponse:
    # Both keys: "error" is the documented contract, "message" is what the frontend reads (spec §3.4).
    return JSONResponse(
        status_code=exc.status_code,
        content={"success": False, "error": exc.message, "message": exc.message},
        headers=exc.headers,
    )


app.include_router(signup_router)
app.include_router(login_router)
app.include_router(upload_router)
app.include_router(chat_router)


def main() -> None:
    import uvicorn

    uvicorn.run(app, host=os.getenv("HOST", "127.0.0.1"), port=8000)


if __name__ == "__main__":
    main()
