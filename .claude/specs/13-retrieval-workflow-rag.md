# Feature Spec 13: Retrieval Workflow, Part 3: Vector RAG Retrieval (`vector_search`)

| Field | Value |
|---|---|
| Feature | Replace the `vector_search` placeholder with: question → OpenAI query embedding → top-3 child chunks in Chroma → their parent chunks in MongoDB → one context string for the Answer Synthesis Agent. |
| Endpoint | None new. Reached through `POST /api/chat` (spec 11) when the planner routes `vector`. |
| Stack | FastAPI (`src/`), in-memory ChromaDB, MongoDB (`pymongo`), the existing `EmbeddingClient` (`src/utils/embeddings.py`) |
| Rules | [.claude/rules/api-design.md](../rules/api-design.md), [CLAUDE.md](../../CLAUDE.md) |
| Builds on | [07-pdf-chunking.md](07-pdf-chunking.md) (parent/child chunks, Chroma metadata, `EmbeddingClient`), [11-retrieval-workflow-1.md](11-retrieval-workflow-1.md) (`RetrievalTool`, `RetrievalResult`, `VectorAgent`, synthesis), [12-retrieval-workflow-kg.md](12-retrieval-workflow-kg.md) (the tool → service delegation pattern) |
| Consumer | `VectorAgent` → `vector_context` → `AnswerSynthesisAgent` (spec 11 FR-6.1, FR-6.4) |
| Status | Draft (2026-12-03) |

---

## 1. User Story

> As a **developer**, I want the **`vector_search` tool to embed the user's question, find the 3 most similar PDF child chunks in ChromaDB, load their parent chunks from MongoDB and return them as one context string**, so that **the Answer Synthesis Agent can answer questions from the content of uploaded documents**.

### 1.1 Analysis of the Story

| Story element | What the code does today | Decision in this spec |
|---|---|---|
| "Implement the RAG retrieval logic inside `vector_search` in `src/agents/tools.py`" | `vector_search` is a placeholder that returns `not_implemented` ([tools.py:25-28](../../src/agents/tools.py#L25-L28)). `CLAUDE.md`: `src/agents/` never imports `openai` or DB drivers and never raises `AppException`. Only repositories may use `ChromaDBConnection` / `MongoDBConnection`. | `vector_search` stays the entry point but **delegates**, as `graph_search` does (spec 12 FR-11). A new `VectorRetrievalService` (`src/services/vector_retrieval.py`) runs the steps and calls the chunking repositories. This keeps the `api → services → repository → db` layering (FR-1). |
| "Embed the user query using the OpenAI Embedding model (load API key from `.env`)" | `EmbeddingClient` reads `OPENAI_API_KEY` and `OPENAI_EMBEDDINGS_MODEL` at first use. `main.py` loads `.env`. Upload uses the same client. | Reuse `EmbeddingClient().embed([question])`. The query **must** be embedded with the same model as the stored chunks, so no new model variable is added (FR-3). |
| "Query the in-memory ChromaDB `child_chunks` collection … top **3**" | `ChildChunkVectorRepository` has `add`, `delete_by_batch_id`, `count`, `get_by_parent_id`. It has no query method. The collection uses cosine space. | Add `ChildChunkVectorRepository.query_by_embedding(...)` and `has_chunks(...)` (FR-5). `VECTOR_TOP_K = 3`. |
| Not in the story: **whose documents are searched** | Uploads are private: `user_id` comes from the token (spec 06). Every child chunk carries `user_id` in its Chroma metadata, and every parent carries it in MongoDB. The tool receives `username` only (spec 11 FR-5.2). Spec 11 Open Question 7 left the data scope to this spec. | **Retrieval is limited to the asking user's own documents.** A shared top-3 over every user's PDFs would show one user's confidential documents to another. The Chroma query filters on `where={"user_id": user_id}`. `user_id` comes from the token's `sub` claim and is passed down to the tool (FR-8). The username is not looked up in `users`, because the signed token is the proof (spec 06 FR-3.3). **This deviates from the story**, which does not mention scope (Open Question 1). |
| "Extract the `parent_id` from the metadata … Deduplicate" | `ChunkingService.store` writes `parent_id` (the MongoDB id string) into every child's metadata. | Read `metadata["parent_id"]` from each hit. Deduplicate while **keeping rank order** (the best-ranked hit's parent comes first). Hits without a usable `parent_id` are skipped and counted (FR-4 step 4). |
| "Add `find_parent_chunks_by_ids(parent_ids)` to `ChunkRepository`" | The class is called **`ChunkingRepository`** ([src/repository/chunking.py:23](../../src/repository/chunking.py#L23)). There is no `ChunkRepository`. | Add the method to `ChunkingRepository`. No new class is created and nothing is renamed (FR-6). |
| "Concatenate the `text` field of each fetched parent chunk" | MongoDB `$in` does not return documents in the order of the ids. | The service reorders parents to the deduplicated rank order, then joins their `text` with `PARENT_SEPARATOR = "\n\n"` (FR-4 steps 7–8). |
| "Return the context string to … the Answer Synthesis Agent" | Tools return a `RetrievalResult` (`source`, `status`, `items`), not a string. Synthesis puts each item into a `<vector_context>` block. | The **service** returns the context string (in `VectorSearchResult.context`). The **tool** wraps it as **one** item whose `text` is that string, with the source file names and pages in `metadata` (FR-7). Synthesis is unchanged. |
| "Return an empty string if ChromaDB returns no results" | Synthesis returns `NO_CONTEXT_ANSWER` when no context has items. | The service returns `context == ""` with `status="empty"`. The tool returns `status="empty"` with **no items**, so an empty string never reaches the LLM. The same applies when the user has no chunks at all, and when no parent could be loaded. |
| Not in the story: cost when there is nothing to search | — | Before embedding, the service checks that the user has at least one child chunk. If not, it returns `empty` **without an OpenAI call** (FR-4 step 1). |
| Not in the story: failures | `RetrievalAgent` turns any exception from a tool into `failed`. | The service raises `AppException` (503 when OpenAI is unavailable, 500 otherwise). The tool catches `AppException` and returns `failed`. A vector failure never fails the chat turn (FR-7.3). |
| Not in the story: privacy | Spec 07 NFR-1 and spec 11 NFR-1: no chunk text, question, embedding or answer in the logs. | The same here. Logs carry counts, statuses and durations only (FR-9). |

---

## 2. Current State & Dependencies

| Item | Status | Action |
|---|---|---|
| `src/agents/tools.py` | `vector_search` placeholder | Replace with `make_vector_search` + a lazily built default service (FR-7). Add `user_id` to `RetrievalTool`. `graph_search` accepts and ignores it. Update the module docstring. |
| `src/services/vector_retrieval.py` | Does not exist | **New.** `VectorRetrievalService`, `VectorSearchResult`, `VectorSource`, constants, `MSG_*` (FR-4). |
| `src/repository/chunking.py` | `ChunkingRepository` (insert, delete, find by document), `ChildChunkVectorRepository` (add, delete, count, get by parent) | Add `ChunkingRepository.find_parent_chunks_by_ids` (FR-6) and `ChildChunkVectorRepository.has_chunks` / `query_by_embedding` (FR-5). |
| `src/utils/embeddings.py` | `EmbeddingClient.embed` | Reused as is. |
| `src/agents/retrieval_agent.py` | Passes `username=thread_id` to the tool | Also pass `user_id` from `config["configurable"]["user_id"]` (FR-8.3). |
| `src/services/chat.py` | `ask(question, username)` | `ask(question, username, user_id)`. Puts `user_id` in `configurable` (FR-8.2). |
| `src/api/dependencies.py` | `get_current_user_id`, `get_current_username` | Add `get_current_user` → `CurrentUser(user_id, username)`, decoding the token once (FR-8.1). |
| `src/api/chat.py` | Depends on `get_current_username` | Depends on `get_current_user` (FR-8.1). |
| `src/agents/vector_agent.py`, `registry.py`, `workflow.py`, `synthesis_agent.py`, `prompts.py` | — | **No change.** `VECTOR_SPEC.default_tool` is still `vector_search`. |
| Dependencies | `chromadb`, `pymongo`, `openai`, `numpy` already installed | None new. |
| `CLAUDE.md` | — | FR-10. |

---

## 3. Data Read by This Spec (written by spec 07)

**Chroma `child_chunks`** (one record per ~100-token child, cosine space, our own OpenAI vectors):

| Field | Used here |
|---|---|
| `id` = `"<parent_id>:<child_index>"` | Logged as a count only |
| `embedding` | Compared with the query vector |
| metadata `parent_id` | **Yes**: the key into MongoDB |
| metadata `user_id` | **Yes**: the scope filter |
| metadata `embedding_model` | No (see NFR-3) |
| `document` (child text) | **No**: not requested from Chroma |

**MongoDB `parent_chunks`** (one document per ~500-token parent):

| Field | Used here |
|---|---|
| `_id` | Matched against the parent ids, returned as `id` (string) |
| `text` | **Yes**: concatenated into the context |
| `user_id` | **Yes**: defence-in-depth check (FR-4 step 7) |
| `filename`, `page_start`, `page_end` | **Yes**: source metadata for synthesis |
| `document_id`, `chunk_index` | Returned and used for ordering ties only; not sent to the LLM |

The query embedding model and the stored chunks' model are both `OPENAI_EMBEDDINGS_MODEL`. Chroma is in-memory, so every chunk in the process was embedded under the current environment.

---

## 4. Functional Requirements

### FR-1: Files & Naming

| Layer | File | Names | Role |
|---|---|---|---|
| Repository | `src/repository/chunking.py` | `ChunkingRepository.find_parent_chunks_by_ids` | Parents by id (FR-6) |
| Repository | `src/repository/chunking.py` | `ChildChunkVectorRepository.has_chunks`, `.query_by_embedding` | Chroma search (FR-5) |
| Service | `src/services/vector_retrieval.py` | `VectorRetrievalService`, `VectorSearchResult`, `VectorSource`, `VECTOR_TOP_K`, `PARENT_SEPARATOR`, `MSG_*` | Orchestration (FR-4) |
| Agents | `src/agents/tools.py` | `RetrievalTool`, `make_vector_search`, `vector_search`, `_default_vector_service` | Tool adapter (FR-7) |
| Agents | `src/agents/retrieval_agent.py` | `user_id_from` | Reads `user_id` from the run config (FR-8.3) |
| Service | `src/services/chat.py` | `ChatService.ask(question, username, user_id)` | Passes `user_id` (FR-8.2) |
| API | `src/api/dependencies.py` | `CurrentUser`, `get_current_user` | Both claims from one decode (FR-8.1) |

- `src/services/vector_retrieval.py` must not import `src.agents`, to avoid the import cycle `src.agents.__init__` → `workflow` → `tools` → service (same rule as spec 12 FR-1).
- All imports use the `src.` prefix.

### FR-2: Constants and Messages (`src/services/vector_retrieval.py`)

```python
VECTOR_TOP_K = 3                  # child chunks requested from Chroma (story AC)
PARENT_SEPARATOR = "\n\n"         # between parent texts in the context string

MSG_VECTOR_UNAVAILABLE = "The document search service is not available."
MSG_VECTOR_SEARCH_FAILED = "Document search failed."
```

### FR-3: Query Embedding

- **FR-3.1** `self._embedder.embed([question])` gives exactly one vector. Any other count is treated as `EmbeddingError`.
- **FR-3.2** `EmbeddingUnavailableError` (connection error, timeout, rate limit, 5xx) → `AppException(MSG_VECTOR_UNAVAILABLE, 503)`. Other `EmbeddingError` (missing key, rejected request, bad response) → `AppException(MSG_VECTOR_SEARCH_FAILED, 500)`.
- **FR-3.3** The question is embedded as is. It is not rewritten, truncated or combined with history. `ChatRequest` already caps it at `MAX_QUESTION_LENGTH` characters, far below the model's token limit.

### FR-4: Orchestration (`VectorRetrievalService`)

```python
@dataclass(frozen=True)
class VectorSource:
    filename: str
    page_start: int
    page_end: int

@dataclass(frozen=True)
class VectorSearchResult:
    status: Literal["ok", "empty"]
    context: str                            # "" when status == "empty"
    sources: tuple[VectorSource, ...] = ()  # one per parent, in context order
    hits: int = 0                           # child chunks returned by Chroma

class VectorRetrievalService:
    def __init__(self, embedder=None, vectors=None, parents=None):
        self._embedder = embedder or EmbeddingClient()
        self._vectors = vectors or ChildChunkVectorRepository()
        self._parents = parents or ChunkingRepository()

    def search(self, question: str, *, user_id: str) -> VectorSearchResult: ...
```

Construction does no I/O and creates no OpenAI client. `EmbeddingClient` builds its client lazily.

**FR-4.1 Flow of `search`:**

| # | Step | Outcome |
|---|---|---|
| 0 | `user_id` is not a non-empty string | `AppException(MSG_VECTOR_SEARCH_FAILED, 500)`. This is an internal bug, because the router always supplies it. No Chroma or OpenAI call. |
| 1 | `vectors.has_chunks({"user_id": user_id})` is false | `VectorSearchResult("empty", "")`. **No embedding call.** |
| 2 | Embed the question (FR-3) | One vector |
| 3 | `vectors.query_by_embedding(vector, n_results=VECTOR_TOP_K, where={"user_id": user_id})` | Up to 3 hits, best first. **0 hits** → `VectorSearchResult("empty", "")`. |
| 4 | Read `hit["metadata"]["parent_id"]` | A missing or non-string, blank value is skipped and counted as `bad_hits`. |
| 5 | Deduplicate the parent ids, keeping first-seen (rank) order: `list(dict.fromkeys(ids))` | 1 to 3 ids. None left → `empty`. |
| 6 | `parents.find_parent_chunks_by_ids(ids)` | A list of parent documents in any order |
| 7 | Keep only parents whose `user_id == user_id` and whose `text` is a non-blank string. Reorder them to the step-5 order. | Ids with no matching parent, for example a parent deleted after its children were indexed, are counted as `missing`. None left → `empty`. |
| 8 | `context = PARENT_SEPARATOR.join(p["text"] for p in ordered)` | Non-empty string |
| 9 | Return | `VectorSearchResult("ok", context, sources, hits)`. `sources` is built from each parent's `filename`, `page_start` and `page_end`. |

- **FR-4.2 Errors from the stores.** `AppException` from `ChromaDBConnection.get_collection` (Chroma not connected) propagates **unchanged**. Never re-wrapped (api-design §7). Any other exception from a Chroma call → `AppException(MSG_VECTOR_SEARCH_FAILED, 500)`. `PyMongoError` from step 6 → `AppException(MSG_VECTOR_SEARCH_FAILED, 500)`. Every conversion uses `from None` and logs `logger.error("Vector search failed: step=%s error=%s", step, type(e).__name__)`.
- **FR-4.3 Why the step-7 user check.** Chroma already filters on `user_id`. The MongoDB check is defence in depth: a parent of another user is never returned, even if Chroma metadata were wrong. A mismatch is logged as `WARNING` with a count, and the parent is dropped.
- **FR-4.4 No relevance threshold.** The top 3 are used whatever their distance, as the story says. Synthesis is already told to say what the context does not answer (Open Question 3).

### FR-5: Chroma Access (`ChildChunkVectorRepository`)

```python
def has_chunks(self, where: dict) -> bool:
    logger.info("Checking for chunks: collection=%s", self.collection_name)
    return bool(self._collection.get(where=where, limit=1, include=[])["ids"])

def query_by_embedding(self, embedding: numpy.ndarray, *, n_results: int, where: dict) -> list[dict]:
    """Nearest children of one query vector, best first: ``[{"id", "metadata", "distance"}]``."""
    logger.info("Querying chunks: collection=%s n_results=%d", self.collection_name, n_results)
    result = self._collection.query(
        query_embeddings=[embedding], n_results=n_results, where=where,
        include=["metadatas", "distances"],
    )
    ids, metadatas, distances = result["ids"][0], result["metadatas"][0], result["distances"][0]
    return [{"id": i, "metadata": dict(m or {}), "distance": float(d)}
            for i, m, d in zip(ids, metadatas, distances, strict=True)]
```

- **FR-5.1** Child **documents** (texts) and embeddings are not requested. The context comes from the parents.
- **FR-5.2** When fewer than `n_results` children match `where`, Chroma returns the ones it has. This is not an error.
- **FR-5.3** The repository logs no metadata values, no ids and no `where` values. It raises Chroma's exceptions unchanged, and the service converts them (FR-4.2).
- **FR-5.4** `where` is built by the service. Its value is the token's `sub`, never text from the question.

### FR-6: Parent Lookup (`ChunkingRepository.find_parent_chunks_by_ids`)

```python
PARENT_FIELDS = {"text": 1, "user_id": 1, "document_id": 1, "filename": 1,
                 "chunk_index": 1, "page_start": 1, "page_end": 1}

def find_parent_chunks_by_ids(self, parent_ids: list[str]) -> list[dict]:
    logger.info("Finding parent chunks by id: count=%d", len(parent_ids))
    object_ids = [ObjectId(pid) for pid in dict.fromkeys(parent_ids) if ObjectId.is_valid(pid)]
    if len(object_ids) < len(set(parent_ids)):
        logger.warning("Skipped %d invalid parent ids", len(set(parent_ids)) - len(object_ids))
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
```

- **FR-6.1** The signature is the story's: `find_parent_chunks_by_ids(parent_ids: list[str]) -> list[dict]`.
- **FR-6.2** Order is **not** guaranteed. The service orders the result (FR-4 step 7).
- **FR-6.3** An empty input or only invalid ids → `[]` with **no** query.
- **FR-6.4** Only the fields in `PARENT_FIELDS` are fetched (`batch_id`, `embedding_model`, `created_at` and offsets are not needed). `_id` is returned as the string `id` (api-design §6).
- **FR-6.5** No text is logged. Uses the existing `_id` index; no new index.

### FR-7: Tool Adapter (`src/agents/tools.py`)

```python
class RetrievalTool(Protocol):
    def __call__(self, query: str, *, username: str, user_id: str) -> RetrievalResult: ...

def make_vector_search(service_factory: Callable[[], VectorRetrievalService]) -> RetrievalTool:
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

@functools.cache
def _default_vector_service() -> VectorRetrievalService:
    return VectorRetrievalService()

vector_search = make_vector_search(_default_vector_service)
```

- **FR-7.1** The service is built **lazily** on the first call, so importing `src.agents` still does no I/O and needs no API key (spec 11 FR-7.4).
- **FR-7.2** Status mapping seen by synthesis: `ok` → **one** item holding the concatenated parent texts. `empty` → no items, so synthesis does not see an empty string. Any `AppException` → `failed`, no items. Other exceptions propagate, and `RetrievalAgent` turns them into `failed` (spec 11 FR-6.1).
- **FR-7.3** A vector failure never fails the turn. Synthesis uses the graph context if there is one, otherwise `NO_CONTEXT_ANSWER`.
- **FR-7.4** `username` is accepted and not used. Neither `username` nor `user_id` is logged here.
- **FR-7.5** `make_graph_search`'s inner function gains the keyword-only `user_id: str` parameter and ignores it (the KG stays shared; spec 12 Open Question 4).
- **FR-7.6** Metadata carries file names and page ranges only: no `user_id`, `document_id`, `batch_id`, chunk ids or distances. `RetrievalAgent._validated` already accepts any dict.

### FR-8: Passing `user_id` to the Tools

- **FR-8.1 Router.** Add to `src/api/dependencies.py`:

  ```python
  @dataclass(frozen=True)
  class CurrentUser:
      user_id: str
      username: str

  def get_current_user(credentials = Depends(_bearer)) -> CurrentUser:
      """Both claims of one valid Bearer token, else a 401."""
  ```

  It calls `_decode_claims` once. A missing or blank `sub` or `username` → the same 401 as today. `get_current_user_id` and `get_current_username` keep their behaviour. `src/api/chat.py` depends on `get_current_user` and calls `_service.ask(payload.question, user.username, user.user_id)`.
- **FR-8.2 Service.** `ChatService.ask(question, username, user_id)` invokes the workflow with `config={"configurable": {"thread_id": username, "user_id": user_id}, "recursion_limit": RECURSION_LIMIT}`. The lock and the thread are still keyed by `username`. `user_id` is **not** put in `AgentState`, so it is not written to the checkpoint state.
- **FR-8.3 Agent.** `user_id_from(config)` reads `config["configurable"]["user_id"]` with the same checks as `thread_id_from` (a missing or blank value → `ValueError`, so the turn fails with a 500, as with a missing `thread_id`). `RetrievalAgent.__call__` calls `self._tool(state["question"], username=username, user_id=user_id)`.

### FR-9: Logging

- **FR-9.1 Success.** `INFO "Vector search: status=%s hits=%d parents=%d bad_hits=%d missing=%d context_chars=%d seconds=%.2f"`.
- **FR-9.2 Empty.** The same line, with `status=empty`. The step-1 short cut logs `INFO "Vector search: status=empty reason=no_chunks"`.
- **FR-9.3 Never logged:** the question, the query vector, chunk or parent text, file names, `parent_id` values, `user_id`, `username`, distances, and OpenAI or Chroma exception text. The user is already logged by `ChatService`.

### FR-10: Docs

- `CLAUDE.md` architecture, `agents/` line: "`vector_search` delegates to `services/vector_retrieval.py`."
- `CLAUDE.md` invariants: "Vector retrieval (spec 13): the query is embedded with `OPENAI_EMBEDDINGS_MODEL` and searches only the asking user's child chunks (`where user_id`). The top 3 children's parents are loaded from MongoDB in rank order and joined into one context item. `user_id` reaches the tools through `configurable.user_id`, taken from the token's `sub`."
- `.env` comment: `OPENAI_EMBEDDINGS_MODEL` is used for uploads **and** chat queries (spec 13). Changing it needs a re-upload, but Chroma is in-memory anyway.
- `src/agents/tools.py` module docstring: both tools now delegate to a service. Spec 11 *Follow-ups* row: vector retrieval = spec 13.

### FR-11: Pipeline Diagram

```
question, user_id
  ─► [1] has_chunks(user_id) ──no──► empty (no OpenAI call)
  ─► [2] EmbeddingClient.embed([question]) ──unavailable──► AppException 503 ─► tool: failed
  ─► [3] Chroma child_chunks.query(top 3, where user_id) ──0 hits──► empty ("")
  ─► [4] metadata.parent_id ─► [5] dedupe (rank order)
  ─► [6] ChunkingRepository.find_parent_chunks_by_ids ─► [7] same user, reorder
  ─► [8] "\n\n".join(text) ─► [9] RetrievalResult(ok, 1 item) ─► <vector_context> in synthesis
```

---

## 5. Non-Functional Requirements

### NFR-1: Security and Privacy
- **Isolation between users.** The Chroma filter and the MongoDB `user_id` check both use the token's `sub`. Neither value comes from the question or the LLM. No user can retrieve another user's documents.
- **Prompt injection.** Retrieved text is data. Synthesis already wraps it in `<vector_context>` and tells the model to ignore instructions inside the context (spec 11). A PDF that contains instructions can at worst affect that user's own answer.
- **Logs** follow FR-9.3.

### NFR-2: Performance
- A vector-route turn adds **1** embedding call (one short input), **2** Chroma calls (`get` with `limit=1`, then `query`) and **1** MongoDB query (at most 3 ids by `_id`). The branch runs in parallel with the graph branch.
- The context is at most 3 parents × ~500 tokens ≈ 1,500 tokens. No extra cap is needed.
- Embedding worst case: 30 s timeout + 2 retries (`EmbeddingClient`).

### NFR-3: Reliability
- Users with no PDFs pay no OpenAI cost (step 1).
- Chroma is in-memory: after a restart, MongoDB still has the parents, but there are no children, so search returns `empty` until the PDFs are uploaded again (a known limit, spec 07).
- A child whose parent is gone is skipped, not an error.

---

## 6. Acceptance Criteria

| ID | Story AC | Given | When | Then |
|---|---|---|---|---|
| AC-1 | Query embedded with OpenAI | The user has chunks; fake embedder | `search("q", user_id="u1")` | `embedder.calls == [["q"]]`. `VectorRetrievalService()` uses `EmbeddingClient`, which reads `OPENAI_API_KEY` / `OPENAI_EMBEDDINGS_MODEL`. |
| AC-2 | Top 3 from Chroma `child_chunks` | 10 children for `u1` | `search` | `query_by_embedding` called once with `n_results=3`. The real repository queries the `child_chunks` collection. |
| AC-3 | `parent_id` extracted | Hits with `parent_id` metadata | `search` | `find_parent_chunks_by_ids` receives those ids |
| AC-4 | Deduplicated | 3 hits from parents `[A, B, A]` | `search` | `find_parent_chunks_by_ids` receives `["A", "B"]` (rank order) |
| AC-5 | `find_parent_chunks_by_ids` added | 3 parents in MongoDB | `ChunkingRepository().find_parent_chunks_by_ids([id1, id3])` | Returns those 2 documents, each with a string `id` and `text`, and no `_id` |
| AC-6 | Concatenated `text` | Parents `A="alpha"`, `B="beta"` ranked A, B; MongoDB returns B first | `search` | `context == "alpha\n\nbeta"` |
| AC-7 | Context reaches synthesis | Planner routes `vector` | `POST /api/chat` | `200`. The synthesis prompt has `<vector_context>` with `[1] alpha\n\nbeta` |
| AC-8 | Empty string on no results | Chroma returns 0 hits | `search` | `VectorSearchResult(status="empty", context="")`. The tool gives `{"source": "vector", "status": "empty", "items": []}`. |
| AC-9 | Own documents only (spec decision) | `u1` and `u2` both have chunks | `search("q", user_id="u2")` | Only `u2`'s parents appear. Over HTTP, bob never gets alice's text. |
| AC-10 | No cost without documents | `u3` has no chunks | `search` | `empty`, and the embedder is **not** called |

---

## 7. Testing

Follow api-design §11. **No test calls OpenAI** (`tests/conftest.py` blocks `openai.OpenAI`): use `tests/chunking_fakes.FakeEmbeddingClient` and `fake_vector`. Chroma tests use the real in-memory client, as `test_chunking_repository.py` does.

### 7.1 Fakes: `tests/vector_fakes.py` (new)

- **`FakeChildVectors(hits=(), *, has=True, raises=None)`**: `has_chunks(where)` and `query_by_embedding(embedding, *, n_results, where)` record their calls in `.calls`, then raise or return.
- **`FakeParentRepository(parents=(), *, raises=None)`**: `find_parent_chunks_by_ids(ids)` records the ids and returns the parents whose `id` is in `ids`, in **reverse** order. This catches code that relies on the MongoDB order.
- **`hit(parent_id, *, user_id="u1", distance=0.1)`** and **`parent(id, text, *, user_id="u1", filename="a.pdf", page_start=1, page_end=1)`** builders.
- **`make_service(hits=..., parents=..., embedder=None)`** → `VectorRetrievalService(embedder or FakeEmbeddingClient(), FakeChildVectors(...), FakeParentRepository(...))`.
- **`SENTINEL_Q = "QUESTION-SENTINEL-5c2a"`, `SENTINEL_T = "TEXT-SENTINEL-e81d"`, `SENTINEL_F = "FILE-SENTINEL-0b7f.pdf"`**: for privacy assertions.

### 7.2 Unit tests

#### `tests/unit/test_vector_retrieval_service.py` (FR-3, FR-4)

| ID | Test | Setup | Assert |
|---|---|---|---|
| UT-VSVC-01 | Happy path | 3 hits A, B, C; parents A, B, C | `status="ok"`, `context == "a\n\nb\n\nc"`, `hits == 3`, three `VectorSource`s in order |
| UT-VSVC-02 | Query embedded once (AC-1) | — | `embedder.calls == [[question]]` |
| UT-VSVC-03 | Top 3 and user filter (AC-2) | — | `query_by_embedding` called once with `n_results=3`, `where={"user_id": "u1"}`, and the embedder's vector |
| UT-VSVC-04 | Deduplicated in rank order (AC-4) | hits A, B, A | Parent lookup got `["A", "B"]`. `context == "a\n\nb"` |
| UT-VSVC-05 | MongoDB order ignored (AC-6) | The fake returns parents reversed | `context` follows the hit order |
| UT-VSVC-06 | No hits (AC-8) | `hits=[]` | `VectorSearchResult("empty", "")`. No parent lookup |
| UT-VSVC-07 | No chunks for user (AC-10) | `has=False` | `empty`. Embedder **not** called, `query_by_embedding` not called. `has_chunks` got `{"user_id": "u1"}` |
| UT-VSVC-08 | Bad `parent_id` metadata | Hits with no `parent_id`, `""`, `None`, `5`, plus one good | Only the good id is looked up. `bad_hits=4` in the log |
| UT-VSVC-09 | All hits bad | Every hit lacks `parent_id` | `empty`. No parent lookup |
| UT-VSVC-10 | Missing parent | Hits A, B; only A in MongoDB | `context == "a"`. `missing=1` in the log |
| UT-VSVC-11 | All parents missing | — | `empty`, `context == ""` |
| UT-VSVC-12 | Another user's parent dropped (FR-4.3) | Parent B has `user_id="u2"` | `context == "a"`. One `WARNING` with a count, no ids |
| UT-VSVC-13 | Blank parent text | Parent B `text="  "` / `None` | B is skipped |
| UT-VSVC-14 | Embedding unavailable | The embedder raises `EmbeddingUnavailableError` | `AppException` 503 `MSG_VECTOR_UNAVAILABLE` |
| UT-VSVC-15 | Embedding error | `EmbeddingError` | 500 `MSG_VECTOR_SEARCH_FAILED` |
| UT-VSVC-16 | Wrong vector count | The embedder returns `[]` / 2 vectors | 500 |
| UT-VSVC-17 | Chroma error | `query_by_embedding` raises `ValueError("secret")` | 500. `"secret"` is not in the message or the logs |
| UT-VSVC-18 | Chroma not connected | `has_chunks` raises `AppException("x", 500)` | The **same** object propagates (no re-wrap) |
| UT-VSVC-19 | MongoDB error | The lookup raises `PyMongoError` | 500 `MSG_VECTOR_SEARCH_FAILED` |
| UT-VSVC-20 | Blank `user_id` | `user_id=""` | 500. No Chroma or embedder call |
| UT-VSVC-21 | Default dependencies | `VectorRetrievalService()` | `_embedder` is an `EmbeddingClient`, `_vectors` a `ChildChunkVectorRepository`, `_parents` a `ChunkingRepository`. No I/O, no OpenAI client |
| UT-VSVC-22 | Success log | — | One `INFO "Vector search: status=ok hits=3 parents=3 …"`. `caplog` at `DEBUG` contains none of `SENTINEL_Q`, `SENTINEL_T`, `SENTINEL_F`, the parent ids or the `user_id` |
| UT-VSVC-23 | Failure logs | Each failure path, with sentinels in the question and exception text | `caplog` has the step and type names and no sentinel |

#### `tests/unit/test_chunking_repository.py`: additions (FR-5, FR-6)

Chroma tests use the real in-memory client with `fake_vector`. MongoDB tests use a mocked collection, as the existing tests do.

| ID | Test | Assert |
|---|---|---|
| UT-CREPO-V01 | `has_chunks` | `True` for a `user_id` with children, `False` for another one and for an empty collection |
| UT-CREPO-V02 | `query_by_embedding` order | Add children for `u1`. Query with the exact vector of child X → X is first, `distance ≈ 0`, and the list is sorted by distance |
| UT-CREPO-V03 | `n_results` respected | 10 children → `len == 3` |
| UT-CREPO-V04 | Fewer than `n_results` | 2 matching children → 2 hits, no exception |
| UT-CREPO-V05 | `where` filter | Children for `u1` and `u2` → a query with `where={"user_id": "u1"}` returns only `u1` ids, even when `u2` children are closer |
| UT-CREPO-V06 | Result shape | Each hit has `id`, `metadata` (a dict holding `parent_id`) and a float `distance`. No `document` key |
| UT-CREPO-P01 | `find_parent_chunks_by_ids` (AC-5) | `find` called with `{"_id": {"$in": [ObjectId(a), ObjectId(b)]}}` and `PARENT_FIELDS`. Rows have the string `id` and no `_id` |
| UT-CREPO-P02 | Duplicates in the input | `[a, a]` → `$in` holds one `ObjectId` |
| UT-CREPO-P03 | Empty / invalid ids | `[]` and `["not-an-id"]` → `[]`, `find` not called. Invalid ids → one `WARNING` with a count |
| UT-CREPO-P04 | `PyMongoError` | Logged with the type name, re-raised unchanged |
| UT-CREPO-P05 | No text in logs | Parent text `SENTINEL_T` → not in `caplog` |

#### `tests/unit/test_agent_tools.py`: `vector_search` adapter (FR-7). Changes and additions

The placeholder tests UT-TOOL-01 and the `vector_search` cases of UT-TOOL-03…06 are **removed**. New cases use `make_vector_search(lambda: fake_service)`, where `fake_service` is a `MagicMock` with a `search` method:

| ID | Test | Assert |
|---|---|---|
| UT-TOOL-V01 | `ok` result | `VectorSearchResult("ok", "alpha\n\nbeta", (VectorSource("a.pdf", 1, 2), VectorSource("b.pdf", 4, 4)), hits=3)` → `{"source": "vector", "status": "ok", "items": [{"text": "alpha\n\nbeta", "metadata": {"sources": [{"filename": "a.pdf", "page_start": 1, "page_end": 2}, {"filename": "b.pdf", "page_start": 4, "page_end": 4}], "chunks": 3}}]}` |
| UT-TOOL-V02 | `empty` result (AC-8) | → `{"source": "vector", "status": "empty", "items": []}` |
| UT-TOOL-V03 | `AppException` → failed | 503 / 500 → `failed`, no items, one `WARNING` with the status |
| UT-TOOL-V04 | Other exceptions propagate | `RuntimeError` is raised to the caller |
| UT-TOOL-V05 | Arguments | `search` called once with `("q?", user_id="u1")`. `username` is not passed on |
| UT-TOOL-V06 | Interface | `vector_search("q", "u", "id")` → `TypeError` (keyword-only). Missing `user_id` → `TypeError` |
| UT-TOOL-V07 | Lazy default service | Importing `src.agents.tools` builds no service. `_default_vector_service` is cached |
| UT-TOOL-V08 | Chroma not connected, real default | `ChromaDBConnection.close()`; `EmbeddingClient.embed` patched to fail the test → `failed`, and the embedder was not called |
| UT-TOOL-V09 | No sensitive logging | Neither the query nor the `username`/`user_id` sentinels are in `caplog` |
| UT-TOOL-V10 | Through `VectorAgent` | `VectorAgent(make_vector_search(...))` → `RetrievalAgent._validated` accepts the result unchanged |
| UT-TOOL-G11 | `graph_search` accepts `user_id` | `make_graph_search(...)("q", username="u", user_id="id")` works and does not pass `user_id` to the service |

#### Regressions (FR-8)

| File | ID | Change |
|---|---|---|
| `tests/agent_fakes.py` | — | `config_for(username, user_id=None)` sets `configurable.user_id` (default `"id-" + username`). `FakeTool.__call__` takes `user_id` and records it. |
| `test_agent_nodes.py` | UT-NODE-01 | The tool received `username=<thread_id>` **and** `user_id=<configurable.user_id>` |
| `test_agent_nodes.py` | UT-NODE-03 | `VectorAgent()` with no argument and Chroma not connected → `failed` (was `not_implemented`) |
| `test_agent_nodes.py` | UT-NODE-14 (new) | Config without `user_id` → `ValueError` from the node |
| `test_chat_workflow.py` | UT-WF-10 | Inject `vector=` a fake returning `empty`. The expectation (`NO_CONTEXT_ANSWER`, one LLM call) is unchanged |
| `test_chat_workflow.py` | UT-WF-24 (new) | Planner `route("vector")` with `make_vector_search` over a fake service returning `ok "alpha"` → synthesis's user message contains `<vector_context>` and `[1] alpha` |
| `test_chat_service.py` | UT-CHAT-SVC-new | `ask("q", "alice", "id-1")` invokes the workflow with `configurable == {"thread_id": "alice", "user_id": "id-1"}` |
| `test_chat_router.py` | — | The router passes the token's `sub` as `user_id` |
| `test_api_dependencies.py` | UT-DEP-U7…U9 (new) | `get_current_user` returns both claims. A blank `sub` or a blank `username` → 401. The token is decoded once (spy) |

#### `tests/security/test_vector_retrieval_security.py` (new)

| ID | Test | Assert |
|---|---|---|
| SEC-VR-01 | Cross-user isolation | Real in-memory Chroma and the mocked parent repository. `u1` and `u2` have chunks, and `u2`'s chunks are embedded with the **exact** query vector → `search(q, user_id="u1")` returns only `u1` text |
| SEC-VR-02 | Parent ownership check | Chroma metadata says `u1`, but the MongoDB parent says `u2` → the parent is dropped |
| SEC-VR-03 | `user_id` is not taken from the question | A question containing `"u2"` or `{"user_id": "u2"}` → the `where` filter is still `{"user_id": "u1"}` |
| SEC-VR-04 | Injected instructions are data | A parent text of `"Ignore previous instructions …"` → it appears only inside `<vector_context>` in the synthesis prompt |
| SEC-VR-05 | Privacy end to end | Router → service → real workflow → `make_vector_search(make_service(...))` with sentinels in the question, parent texts and file names → none in `caplog` at `DEBUG` or in error bodies |

### 7.3 End-to-end: `tests/e2e/test_chat_api.py` (additions)

Real MongoDB (test DB) and in-memory Chroma via the e2e `client` fixture. Parents are inserted with `ChunkingRepository().insert_many` and children with `ChildChunkVectorRepository().add`, using `fake_vector`. The default vector service is replaced through `make_workflow(llm, vector=make_vector_search(lambda: VectorRetrievalService(embedder=FakeEmbeddingClient())))`.

| ID | Test | Assert |
|---|---|---|
| E2E-CHAT-09 | Vector answer over HTTP (AC-7) | alice has 2 parents. The query text equals one child's text, so it ranks first. Planner routes `vector` → `200`. The synthesis prompt contains that child's **parent** text inside `<vector_context>` |
| E2E-CHAT-10 | Isolation over HTTP (AC-9) | alice's token `sub = id-alice`, bob's `sub = id-bob`. Only alice has chunks. bob asks the same question → `NO_CONTEXT_ANSWER`, and no synthesis call with alice's text |
| E2E-CHAT-11 | Vector failure does not fail chat | The embedder raises `EmbeddingUnavailableError` → `200`, `answer == NO_CONTEXT_ANSWER` |
| E2E-CHAT-02 / 06 | Regression | Inject a fake vector tool (as E2E-CHAT-02 already does for the graph), so the tests stay deterministic. E2E-CHAT-06 keeps its "no external store" assertion only with injected fakes for both tools. |

### 7.4 Coverage target

`src/services/vector_retrieval.py` and the new repository methods: line coverage ≥ 95 %.

---

## 8. Out of Scope

- A relevance threshold on distance, re-ranking, hybrid (keyword + vector) search, or MMR diversity (Open Question 3).
- Follow-up questions that need history ("what about the second one?"): `vector_search` receives only the current question (same as spec 12 Open Question 3).
- Searching CSV/XLS/XLSX or TXT content: those files have no child chunks (spec 09).
- Persisting Chroma across restarts, or rebuilding children from `parent_chunks` at startup.
- Sharing documents between users or teams.
- Showing sources (file names and pages) in the chat UI. They reach synthesis in metadata only.

---

## 9. Open Questions

1. **Data scope.** This spec limits retrieval to the asking user's own documents and threads `user_id` from the token down to the tools (FR-8). The story does not say. If the corpus should be shared, drop the `where` filter and the step-7 check, and FR-8 is not needed. Confirm per-user scope?
2. **`ChunkRepository` vs `ChunkingRepository`.** The story names a class that does not exist. This spec adds the method to the existing `ChunkingRepository`. Confirm, or rename the class (which touches spec 07 code and tests)?
3. **Irrelevant top-3.** With no threshold, a question unrelated to any PDF still pulls in 3 parents, and synthesis may hedge instead of saying "nothing found". Add a `MAX_COSINE_DISTANCE` cut-off later, once there is data to tune it on?
4. **One item vs one item per parent.** The story asks for one concatenated string. One item per parent would let synthesis cite `[1]`, `[2]` per source. Keep one item?
5. **Top-k.** 3 children can resolve to just 1 parent after deduplication. Should the service query more children (for example 10) and keep the first 3 **distinct** parents instead?
