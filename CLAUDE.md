# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Decision Intelligence is a full-stack application with:
- **Backend**: FastAPI REST API (`src/`) serving on port 8000
- **Frontend**: NiceGUI web app (`frontend/`) serving on port 8080
- **Database**: MongoDB (singleton connection pattern)
- **Auth**: bcrypt password hashing + JWT tokens via `python-jose`

## Running the Application

Both services must be started separately.

**Backend:**
```bash
python -m src.main
```

**Frontend** (from the `frontend/` directory):
```bash
cd frontend && python main.py
```

**Environment variables** (`.env` in project root):
```
MONGO_URI=mongodb://localhost:27017
DATABASE_NAME=decision_intelligence_db
JWT_SECRET=<your-secret>
JWT_EXPIRES_IN=3600
JWT_ALGORITHM=HS256
API_URL=http://localhost:8000
STORAGE_SECRET=<long-random-string>   # required by the frontend for app.storage.user (login token)
OPENAI_API_KEY=<your-openai-key>      # required for PDF uploads (embeddings) and KG extraction
OPENAI_EMBEDDINGS_MODEL=text-embedding-3-small   # uploads and chat queries (spec 13): change it only with a re-upload
OPENAI_KG_MODEL=gpt-4.1-mini          # chat model for knowledge-graph extraction (spec 09)
OPENAI_CHAT_MODEL=gpt-4.1-mini        # chat model for the planner, direct and synthesis agents (spec 11) and graph retrieval (spec 12)
TIKTOKEN_CACHE_DIR=<optional cache dir>   # tokenizer file cache, for offline/Docker use
NEO4J_URL=neo4j://localhost:7687      # optional: without the NEO4J_* vars uploads skip the knowledge graph
NEO4J_USERNAME=neo4j
NEO4J_PASSWORD=<password>
NEO4J_DATABASE=<optional database name>
KG_ENABLED=true                       # false turns the knowledge-graph step off
```

Seed the ontology into Neo4j once: `python -m ontology.seed.ontology_seed`.

**Tests against Neo4j** (integration + KG e2e) need a *dedicated* database — every test wipes it. Set
`NEO4J_TEST_URL`, `NEO4J_TEST_USERNAME`, `NEO4J_TEST_PASSWORD` (refused if equal to `NEO4J_URL`); otherwise
those tests are skipped. For example: `docker run -d -p 17687:7687 -e NEO4J_AUTH=neo4j/<pw> neo4j:5-community`.

## Architecture

### Backend Layer Structure (`src/`)

The backend follows a strict layered architecture — requests flow through:

```
api/ → services/ → repository/ → db/
```

- **`api/`** — FastAPI routers. Each router file instantiates its service directly. Catches exceptions and wraps them as `AppException`.
- **`services/`** — Business logic. Orchestrates repository calls and utility functions.
- **`repository/`** — MongoDB query layer. Accesses collections via `MongoDBConnection.get_collection(name)`.
- **`db/mongo_connection.py`** — `MongoDBConnection` singleton class. Must be initialized via `MongoDBConnection.connect(uri, database_name)` before any repository is used. The `src/main.py` entrypoint calls this on startup.
- **`schemas/`** — Pydantic request/response models with validation.
- **`agents/`** — LangGraph chat workflow (spec 11): planner → vector / graph / direct agents → answer synthesis. Called only from `services/chat.py`; never imports `openai`, `fastapi` or DB drivers and never raises `AppException`. New retrieval agents are added through `agents/registry.py`. Uses `utils/llm.py` (`LLMClient`), not `langchain-openai`. `graph_search` delegates to `services/graph_retrieval.py`. Pure query steps live in `utils/graph_query/`. `vector_search` delegates to `services/vector_retrieval.py`.
- **`utils/auth.py`** — `AuthUtils` class for bcrypt hashing and JWT encode/decode. Reads `JWT_SECRET`, `JWT_ALGORITHM`, `JWT_EXPIRES_IN` from env.
- **`utils/exception.py`** — `AppException(message, status_code)` is the single custom exception type. Registered as a global handler in `main.py`.
- **`logging/logger.py`** — `setup_logging()` configures root logger once (idempotent). Logs to console and to a rotating file at `logs/app.log`. Call it before any `logging.getLogger()` use.

### Frontend (`frontend/`)

Built with NiceGUI. Pages are registered by importing the page modules in `frontend/main.py`. Each page module uses `@ui.page("/route")` decorators. The frontend calls the backend API via `requests` (not async).

### Key Invariants

- `MongoDBConnection` is a singleton — `get_collection()` raises `AppException` if called before `connect()`.
- `ChromaDBConnection` (`src/db/chroma_connection.py`) is an in-memory singleton; PDF child chunks (`child_chunks`) are lost on restart. Like MongoDB, only repository classes may use it.
- `Neo4jConnection` (`src/db/neo4j_connection.py`) is a singleton driver; only repository classes may use it. KG labels, relationship types and property keys are put into Cypher text only after ontology validation; every value is a parameter.
- Graph retrieval (spec 12): the LLM produces a DSL, never Cypher. Labels, types and properties are validated against `load_ontology_schema()`. The compiler renames every variable and alias, and every value is a parameter. `run_query` is read-only.
- Vector retrieval (spec 13): the query is embedded with `OPENAI_EMBEDDINGS_MODEL` and searches only the asking user's child chunks (`where user_id`). The top 3 children's parents are loaded from MongoDB in rank order and joined into one context item. `user_id` reaches the tools through `configurable.user_id`, taken from the token's `sub` (`get_current_user`).
- Upload flow (spec 09): PDFs go through the vector path (all-or-nothing) **and** the knowledge graph; CSV/XLS/XLSX go to the knowledge graph only; TXT to neither. KG extraction runs in parallel, KG writes happen only after the upload is stored, and a KG failure never fails the upload (`knowledge_graph.status` per file).
- Tests must never call OpenAI: `tests/conftest.py` blocks `openai.OpenAI`; use `tests/chunking_fakes.FakeEmbeddingClient`, `tests/kg_fakes.FakeLLMClient` and `tests/agent_fakes.FakeChatLLM`.
- Chat memory (spec 11) lives in an in-memory LangGraph `MemorySaver`, compiled once per process: history is lost on restart, there is one thread per user (`thread_id` = the token's `username`), and the backend must run as a **single worker**.
- `setup_logging()` is idempotent — safe to call multiple times (guards on `root.handlers`), but should be called once at app startup before other imports log.
- The canonical password-check method is `AuthUtils.validate_hash_password(plain, hashed)` — do not rename or alias it.
- All imports inside `src/` use the full `src.` prefix (e.g., `from src.utils.exception import AppException`).

## Dependencies

Managed via `pyproject.toml` with `uv`. Python 3.12 required.

```bash
uv sync        # install dependencies
uv add <pkg>   # add a new dependency
```
