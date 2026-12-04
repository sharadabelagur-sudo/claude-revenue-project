# Feature Spec 07: PDF Parent-Child Chunking, Embeddings & Vector Storage (Backend)

| Field | Value |
|---|---|
| Feature | Split extracted PDF text into ~500-token parent chunks and ~100-token child chunks. Store parents in MongoDB. Embed children with OpenAI and store them in an in-memory ChromaDB collection, each tagged with its parent's MongoDB id. |
| Endpoint | `POST /api/upload` (existing; this spec extends its PDF path and its response) |
| Stack | FastAPI (`src/`), MongoDB (pymongo), PyMuPDF (already used), `tiktoken`, `openai`, `chromadb` |
| Rules | [.claude/rules/api-design.md](../rules/api-design.md), [CLAUDE.md](../../CLAUDE.md) |
| Builds on | [06-upload-api-file-conversion.md](06-upload-api-file-conversion.md): `extract_pdf()` and `UploadService` |
| Consumer | The future `/chatbot` retrieval story (search children, then load parents for context) |
| Status | Implemented (2026-11-24) |

---

## 1. User Story

> As a **logged-in user**, I want **the PDFs I upload to be split into searchable chunks with embeddings**, so that **the chatbot can find the relevant passages and answer with enough surrounding context**.

**Description (from the story):** Build a document processing pipeline that does parent-child chunking on extracted PDF content. Parent chunks are about 500 tokens and child chunks about 100 tokens. Each parent chunk is stored in MongoDB and its generated id is kept. Each child chunk is embedded with the OpenAI Embedding model (API key from `.env`). Each child chunk is stored in an in-memory ChromaDB collection, with its parent chunk's id as metadata.

### 1.1 Acceptance Criteria as Written

1. Split the extracted PDF text into parent chunks of about 500 tokens.
2. Split each parent chunk into child chunks of about 100 tokens.
3. Store each parent chunk in MongoDB and collect its generated ID.
4. Generate embeddings for every child chunk using the OpenAI Embedding model.
5. Load the OpenAI API key from the `.env` file.
6. Store each child chunk in an in-memory ChromaDB collection.
7. Attach the corresponding parent chunk ID as metadata to every child chunk stored in ChromaDB.
8. Return a success response after all chunks have been processed and stored.

### 1.2 Analysis of the Story

| Story element | Implication | Decision |
|---|---|---|
| "utilise `_extract_pdf()` in `upload.py`" | No `_extract_pdf()` exists. PDF text comes from `extract_pdf(data) -> ExtractionResult` in [src/utils/file_extractors.py](../../src/utils/file_extractors.py). `UploadService._process_file` in [src/services/upload.py](../../src/services/upload.py) calls it through `extract()`. | **Reuse the existing extraction unchanged.** Chunking reads `ExtractionResult.text` and `ExtractionResult.pages` after `_process_file` has run. No second PDF parse. See Open Question 1. |
| "Develop a document processing pipeline" | It needs a trigger. The PDF bytes only exist while `POST /api/upload` is running; afterwards only the extracted text remains in `documents`. | Chunking runs **inside `POST /api/upload`**, for PDF files only, after extraction. A separate endpoint is listed as an alternative in Open Question 2. |
| "~500 tokens" / "~100 tokens" | "Tokens" must be counted with the tokenizer of the embedding model, not by characters or words. `text-embedding-3-*` uses `cl100k_base`. | Count with `tiktoken` (`cl100k_base`). The sizes are **upper limits** (hard maximum). Chunks end on sentence boundaries, so most are a little under the limit (FR-3). |
| "Split each parent chunk into child chunks" | A child must never cross a parent boundary, so that every child has exactly one parent. | Children are cut from their parent's text only. Children inside one parent overlap by about 20 tokens; parents do not overlap (FR-3.5). |
| "Store each parent chunk in MongoDB and collect its generated ID" | The id must be MongoDB's own `_id`, read back after the insert, not one generated beforehand. | Use `insert_many(..., ordered=True)` per document. `inserted_ids` come back in order, so parent *i* gets id *i* (FR-6.2). |
| "OpenAI Embedding model … key from `.env`" | `.env` already has `OPENAI_API_KEY` and `OPENAI_EMBEDDINGS_MODEL`. `load_dotenv()` already runs in `src/main.py`. | Read both from the environment. Model default: `text-embedding-3-small` (FR-5). |
| "in-memory ChromaDB collection" | In-memory means the vectors are **lost when the backend restarts**, while the parents stay in MongoDB. The client must be one shared object per process. | `chromadb.EphemeralClient` held by a singleton `ChromaDBConnection` (FR-7). The restart problem is Open Question 4. |
| "parent chunk ID as metadata" | Chroma metadata values must be `str`, `int`, `float` or `bool`. `None` is not allowed. | `parent_id` is stored as the ObjectId **string**. More metadata (`user_id`, `document_id`, page range …) is added so retrieval can filter by owner and cite pages (FR-7.4). |
| "Return a success response after all chunks are processed and stored" | The response must not be sent until MongoDB and Chroma both have every chunk. A failure part way through must not leave half a document indexed. | Keep spec 06's **all-or-nothing** rule. Embeddings are created **before** anything is stored. A later failure removes this batch's rows from all three stores (FR-4.4). The response gains per-file chunk counts (§3.1). |
| Not in the story: cost & time | Each PDF can produce thousands of children, and every child is an OpenAI call input. The frontend waits up to 60 s (`UPLOAD_TIMEOUT`). | A per-request limit on child chunks (`MAX_CHILD_CHUNKS_PER_REQUEST = 2000`). Above it the request returns `413` (FR-4.2). Inputs are sent in batches (FR-5.3). |
| Not in the story: non-PDF files | The story only mentions PDF. | TXT, CSV, XLS and XLSX uploads behave **exactly as in spec 06**: no chunking. See §8. |

---

## 2. Current State & Dependencies

| Item | Status | Action |
|---|---|---|
| `src/utils/file_extractors.py` | `extract_pdf()` returns `ExtractionResult(text, pages, page_count)`. `text` is `"\n\n".join(pages)`, or `""` when no page has text. Limit 500 pages and 5,000,000 characters. | **No change.** Chunking relies on this exact join to map chunks to pages (FR-3.7). |
| `src/services/upload.py` | `UploadService.upload_files` extracts every file, then does one `insert_many` into `documents` and cleans up by `batch_id` on failure | Call `ChunkingService` for PDFs (FR-4). Extend `_summary` with the chunk counts. Extend clean-up. |
| `src/schemas/upload.py` | `UploadedFileResponse` has `id, filename, file_type, size, characters, pages, sheets, rows` | Add `parent_chunks` and `child_chunks` (FR-8). |
| `src/db/mongo_connection.py` | Collections index lists `users`, `documents` | Add `parent_chunks` to the index comment (api-design.md §9). |
| `src/main.py` | `lifespan` connects MongoDB and ensures indexes | Also connect Chroma, ensure `parent_chunks` indexes and warm the tokenizer (FR-9). |
| `.env` | Has `OPENAI_API_KEY`, `OPENAI_EMBEDDINGS_MODEL`, `OPENAI_MODEL` | No change. Document the first two in `CLAUDE.md` (FR-10.3). |
| `pyproject.toml` | No `openai`, `chromadb` or `tiktoken` | `uv add openai chromadb tiktoken` (FR-10). |
| `tests/conftest.py` | Forces JWT settings so a developer's `.env` can't leak into tests | Also force a dummy `OPENAI_API_KEY` (FR-11). |
| Frontend | Sends PDFs and maps status codes only | **No change.** `413` and `5xx` are already handled. |

---

## 3. API Contract Changes

The request body (spec 06 §3.1) is **unchanged**.

### 3.1 Success Response — `200 OK`

Same as spec 06 §3.2. PDF entries get two more fields:

```json
{
  "success": true,
  "message": "2 files uploaded",
  "files": [
    { "id": "665f…", "filename": "report.pdf", "file_type": "pdf", "size": 48213, "pages": 4, "characters": 9120,
      "parent_chunks": 5, "child_chunks": 27 },
    { "id": "665f…", "filename": "leads.csv", "file_type": "csv", "size": 3120, "rows": 54, "characters": 3088 }
  ]
}
```

| Field | Notes |
|---|---|
| `parent_chunks` | PDF only. Number of parent chunks stored in MongoDB for this file. `0` for a PDF with no text. |
| `child_chunks` | PDF only. Number of child chunks embedded and stored in Chroma for this file. `0` for a PDF with no text. |

- The response **never** contains chunk text, embeddings, parent ids or Chroma ids. The `message` text does not change.
- Non-PDF entries do not have these keys (`response_model_exclude_none=True`, same as `pages`).

### 3.2 Error Responses (additions to spec 06 §3.3)

| Status | Cause | Message |
|---|---|---|
| `413` | The PDFs in one request produce more than `MAX_CHILD_CHUNKS_PER_REQUEST` child chunks in total | `"The uploaded files are too large to process."` (existing `MSG_TOO_LARGE`) |
| `503` | OpenAI is unreachable, timed out, rate-limited after retries, or returned a 5xx | `"The document processing service is unavailable. Please try again later."` |
| `500` | `OPENAI_API_KEY` missing or rejected (401/403), a bad request to OpenAI, a response with the wrong number of vectors, a Chroma failure, a MongoDB failure while storing chunks, or a tokenizer failure | `"Something went wrong. Please try again later."` (existing `MSG_SERVER_ERROR`) |

- The frontend shows its fixed server-error message for every `5xx` (`message_for_status`), so `503` needs no frontend change.
- Messages never contain OpenAI error text, the API key, chunk text or library tracebacks.
- **Every error is all-or-nothing:** after any of these errors, nothing from the request is left in `documents`, `parent_chunks` or Chroma.

---

## 4. Functional Requirements

### FR-1: Files & Naming (api-design.md §2)

| Layer | File | Name | Role |
|---|---|---|---|
| Service | `src/services/chunking.py` | `ChunkingService` | Plans chunks, embeds children, stores both, cleans up |
| Repository (MongoDB) | `src/repository/chunking.py` | `ChunkingRepository` | Collection `parent_chunks` |
| Repository (Chroma) | `src/repository/chunking.py` | `ChildChunkVectorRepository` | Collection `child_chunks` in Chroma |
| Chroma connection | `src/db/chroma_connection.py` | `ChromaDBConnection` | Singleton, like `MongoDBConnection` |
| Text splitting | `src/utils/text_chunker.py` | `count_tokens`, `split_text`, `TextChunk` | Pure functions: no I/O, no logging of text |
| Embeddings | `src/utils/embeddings.py` | `EmbeddingClient`, `EmbeddingError`, `EmbeddingUnavailableError` | Thin wrapper over the `openai` SDK |
| Schemas | `src/schemas/upload.py` | `UploadedFileResponse` (extended) | No new endpoint, so no `src/schemas/chunking.py` and no router |

- `MongoDBConnection` and `ChromaDBConnection` are used **only** inside the repository classes (api-design.md §1, §12).
- `ChunkingService` never imports `openai` or `chromadb` directly. It uses `EmbeddingClient` and the repositories, so unit tests can mock all three.

### FR-2: Configuration (`src/services/chunking.py`, module level)

| Constant | Value | Notes |
|---|---|---|
| `TOKEN_ENCODING` | `"cl100k_base"` | The tokenizer used by `text-embedding-3-small/large` and `ada-002` |
| `PARENT_CHUNK_TOKENS` | `500` | Hard maximum per parent (story AC 1) |
| `PARENT_CHUNK_OVERLAP_TOKENS` | `0` | Parents are context blocks; overlap would repeat text in the chatbot prompt |
| `CHILD_CHUNK_TOKENS` | `100` | Hard maximum per child (story AC 2) |
| `CHILD_CHUNK_OVERLAP_TOKENS` | `20` | About 20 %, so a sentence cut at a child boundary can still be found |
| `EMBEDDING_BATCH_SIZE` | `256` | Inputs per OpenAI call (the API allows up to 2048 inputs and 300k tokens per call) |
| `CHROMA_ADD_BATCH_SIZE` | `500` | Under Chroma's `get_max_batch_size()` |
| `MAX_CHILD_CHUNKS_PER_REQUEST` | `2000` | About 200k tokens, about 8 OpenAI calls. Keeps a request well inside the 60 s frontend timeout |
| `PARENT_CHUNKS_COLLECTION` | `"parent_chunks"` | MongoDB |
| `CHILD_CHUNKS_COLLECTION` | `"child_chunks"` | Chroma |

The code reads these at call time, so tests can patch them (same pattern as `file_extractors.py`).

### FR-3: Token-Aware Splitting (`src/utils/text_chunker.py`, story AC 1 and AC 2)

```python
@dataclass(frozen=True)
class TextChunk:
    text: str          # stripped of leading/trailing whitespace
    token_count: int   # exact count of `text` with TOKEN_ENCODING
    start: int         # offset of text[0] in the input string
    end: int           # offset just past text[-1] in the input string (input[start:end] == text)

def count_tokens(text: str) -> int
def split_text(text: str, max_tokens: int, overlap_tokens: int = 0) -> list[TextChunk]
```

- **FR-3.1 Tokenizer:** `tiktoken.get_encoding(TOKEN_ENCODING)` is loaded **once** and cached at module level (`functools.cache`). `count_tokens` uses `encode(text, disallowed_special=())`, so text that contains `<|endoftext|>` is counted as plain text instead of raising.
- **FR-3.2 Units:** the input is cut into units without losing any characters:
  1. Split at paragraph breaks (`\n\n` and longer), then at single newlines.
  2. Split each piece into sentences after `.`, `!` or `?` followed by whitespace (regex `(?<=[.!?])\s+`). The whitespace stays at the end of the preceding unit.
  3. A unit still over `max_tokens` is split at spaces (words). A single word still over `max_tokens` (e.g. a long URL or base64 blob) is split into token slices of `max_tokens` (decode each slice).
  4. Whitespace-only units are kept for offsets but add no tokens and never start a chunk.

  Joining all units gives back the input exactly. This keeps `start` and `end` correct.
- **FR-3.3 Packing:** units are added to the current chunk in order while `sum(unit tokens) <= max_tokens`. When the next unit doesn't fit, the chunk is closed and a new one starts.
  - **Fill rule:** if the current chunk holds under 50 % of `max_tokens` and the next unit doesn't fit, split that unit at word level and add words until the chunk is full. Then every chunk except the last holds at least half of `max_tokens`.
  - **Hard limit:** after closing a chunk, recount its stripped text exactly. If it is over `max_tokens` (BPE merges at unit edges can differ slightly), move the last unit to the next chunk and recount. **No chunk is ever over `max_tokens`.**
  - The last chunk may be any size above 0 tokens.
- **FR-3.4 Overlap:** when `overlap_tokens > 0`, each new chunk starts with the trailing units of the previous chunk, as many as fit within `overlap_tokens`. Overlap is counted in whole units. If the previous chunk's last unit is longer than `overlap_tokens`, that chunk has no overlap. Overlap tokens count towards `max_tokens`.
- **FR-3.5 Two levels:**
  - Parents: `split_text(document_text, PARENT_CHUNK_TOKENS, PARENT_CHUNK_OVERLAP_TOKENS)`.
  - Children: for **each** parent, `split_text(parent.text, CHILD_CHUNK_TOKENS, CHILD_CHUNK_OVERLAP_TOKENS)`. Child offsets are relative to the parent; add `parent.start` to make them absolute in the document.
  - A parent of 100 tokens or fewer has exactly one child, with the same text as the parent.
- **FR-3.6 Empty input:** `split_text("")` or whitespace-only text returns `[]`.
- **FR-3.7 Page range:** `ChunkingService` maps absolute offsets to 1-based page numbers using `ExtractionResult.pages` and the `"\n\n"` separator that `extract_pdf()` uses: page *k* covers `[page_start_offset[k], page_start_offset[k] + len(pages[k]))`. `page_start` is the page holding `start`; `page_end` is the page holding `end - 1`. An offset inside a separator belongs to the next page.
- **FR-3.8** No function in this module logs, writes to disk or calls the network (apart from tiktoken's first-use download, FR-9.3).

### FR-4: Upload Pipeline Integration (`src/services/upload.py` + `src/services/chunking.py`)

`UploadService.__init__` also creates `self._chunking = ChunkingService()`.

`ChunkingService` public methods (all synchronous):

```python
def plan(self, text: str, pages: list[str]) -> DocumentChunkPlan          # pure: split + page ranges
def embed(self, plans: list[DocumentChunkPlan]) -> None                    # fills each child's vector
def store(self, plan: DocumentChunkPlan, *, document_id: str, user_id: str,
          batch_id: str, filename: str, created_at: datetime) -> ChunkCounts
def delete_batch(self, batch_id: str) -> None                              # best effort, never raises
```

`DocumentChunkPlan` holds a list of `ParentPlan(chunk: TextChunk, page_start, page_end, children: list[ChildPlan])`. `ChildPlan` holds `chunk: TextChunk`, `page_start`, `page_end` and `embedding: numpy.ndarray | None` (float32). `ChunkCounts(parents: int, children: int)`. These are internal dataclasses in `src/services/chunking.py`, not API schemas.

New order of `UploadService.upload_files` (steps in *italics* are unchanged from spec 06):

1. *Batch checks, then decode and extract every file in order (spec 06 FR-4.1, FR-4.2).*
2. **Plan (FR-4.1):** for each PDF result with `characters > 0`, `plan = self._chunking.plan(result.text, result.pages)`. PDFs with no text get an empty plan.
3. **Limit check (FR-4.2).**
4. **Embed (FR-4.3):** `self._chunking.embed(all_pdf_plans)`. One call for the whole request, so batches can span files.
5. *Insert `documents` (spec 06 FR-4.5) → document ids.*
6. **Store chunks:** for each PDF, in request order, `self._chunking.store(plan, document_id=..., ...)`.
7. Build the response with the chunk counts (§3.1). Log `Upload stored` as today, plus total parents and children.

- **FR-4.1 Plan** runs before anything is stored or sent to OpenAI. A tokenizer failure raises `AppException(MSG_SERVER_ERROR, 500)` and is logged with its type name.
- **FR-4.2 Limit:** if the total number of children across all PDFs in the request is over `MAX_CHILD_CHUNKS_PER_REQUEST`, log a `WARNING` (counts only) and raise `AppException(MSG_TOO_LARGE, 413)`. Nothing has been stored yet.
- **FR-4.3 Embed before storing:** the slow, external, most likely to fail step runs **before** any write. An OpenAI failure needs no clean-up. `EmbeddingUnavailableError` → `AppException(MSG_EMBEDDING_UNAVAILABLE, 503)`. Any other `EmbeddingError` → `AppException(MSG_SERVER_ERROR, 500)`.
- **FR-4.4 All or nothing after the first write:** if step 5 or 6 fails, call `self._chunking.delete_batch(batch_id)` and then `self._repo.delete_by_batch_id(batch_id)` (both best effort and logged), and raise:
  - `PyMongoError` while storing parents → `500`.
  - Any Chroma exception while adding children → `500`.
  - `DocumentTooLarge` on `documents` → `413` (unchanged).

  `delete_batch` deletes Chroma rows with `where={"batch_id": batch_id}`, then `parent_chunks` rows with `{"batch_id": batch_id}`. It logs `ERROR` on its own failures and never raises, so the original error is the one returned.
- **FR-4.5 Error wrapping (api-design.md §7):** `ChunkingService` catches only low-level exceptions (`PyMongoError`, `chromadb` errors, `EmbeddingError`, tiktoken errors) and raises `AppException`. It never catches and re-wraps an `AppException`. `UploadService` lets `AppException` from `ChunkingService` pass through, but still runs the FR-4.4 clean-up when the failure happens after step 5 (`try/except AppException: cleanup; raise`, which re-raises the same object instead of wrapping it).
- **FR-4.6** A PDF with no text (`characters == 0`) is still stored in `documents` (spec 06 FR-6.1). It gets `parent_chunks: 0, child_chunks: 0`, nothing is written to `parent_chunks` or Chroma, and a `WARNING` `"PDF has no text to chunk"` is logged.
- **FR-4.7** `MSG_EMBEDDING_UNAVAILABLE = "The document processing service is unavailable. Please try again later."` is defined in `src/services/chunking.py`. `MSG_SERVER_ERROR` and `MSG_TOO_LARGE` are imported, not defined again.
- **FR-4.8** `documents` is unchanged: no chunk data is added to it. A document's parents are found with `parent_chunks.find({"document_id": ...})`.

### FR-5: Embeddings (`src/utils/embeddings.py`, story AC 4 and AC 5)

- **FR-5.1 Configuration:** `OPENAI_API_KEY` (required for PDFs) and `OPENAI_EMBEDDINGS_MODEL` (default `"text-embedding-3-small"`) are read with `os.getenv` **when the client is first used**, not at import time. `load_dotenv()` in `src/main.py` already loads `.env`. The key is never logged, never put in an exception message, and never stored in MongoDB or Chroma.
- **FR-5.2 Client:** `EmbeddingClient` creates one `openai.OpenAI(api_key=..., timeout=30.0, max_retries=2)` lazily and reuses it (the SDK client is thread-safe). If the key is missing or empty, `embed()` raises `EmbeddingError("OpenAI API key is not configured")` **before** any network call.
- **FR-5.3 `embed(texts: list[str]) -> list[numpy.ndarray]`:**
  - Sends `texts` in slices of `EMBEDDING_BATCH_SIZE` with `client.embeddings.create(model=..., input=slice, encoding_format="float")`.
  - Orders each response by `data[i].index`. If the number of vectors is not the number of inputs → `EmbeddingError("unexpected embedding response")`.
  - Converts each vector to `numpy.float32` (about 6 KB per 1536-dim vector instead of about 50 KB as a Python list; 2000 children ≈ 12 MB). `numpy` is already a `chromadb` dependency.
  - All vectors must have the same dimension; the first response sets it.
  - An empty `texts` returns `[]` without calling OpenAI.
- **FR-5.4 Error mapping** (the original exception is logged by type name and status code only, then dropped with `from None`):

  | `openai` exception | Raised as |
  |---|---|
  | `APIConnectionError`, `APITimeoutError`, `RateLimitError`, `InternalServerError` (after the SDK's retries) | `EmbeddingUnavailableError` (→ 503) |
  | `AuthenticationError`, `PermissionDeniedError`, `BadRequestError`, `NotFoundError` (wrong model name), any other `OpenAIError` | `EmbeddingError` (→ 500) |

  `EmbeddingError(ValueError)` and `EmbeddingUnavailableError(EmbeddingError)` are plain exceptions inside this utility, like `ExtractionError`. They are not HTTP exception types.
- **FR-5.5** `EmbeddingClient.model` exposes the model name. It is saved on every parent and child (FR-6.3, FR-7.4), so the chatbot story can embed queries with the **same** model.
- **FR-5.6** Log at `INFO`, per call: model, number of inputs, total tokens from `response.usage`, time taken. Never the texts or vectors.

### FR-6: Parent Chunks in MongoDB (`ChunkingRepository`, story AC 3)

- **FR-6.1** `_collection` is a `@property` returning `MongoDBConnection.get_collection(PARENT_CHUNKS_COLLECTION)`.
- **FR-6.2** Methods, each with `logger.info` on entry (counts and ids only):
  - `insert_many(parents: list[dict]) -> list[str]`: `insert_many(parents, ordered=True)`. Returns `[str(i) for i in result.inserted_ids]`, **in the same order as the input**. This is how each parent's generated id is collected.
  - `delete_by_batch_id(batch_id: str) -> int`: `delete_many({"batch_id": batch_id})`.
  - `find_by_document_id(document_id: str) -> list[dict]`: sorted by `chunk_index`, with `_id` converted to `id: str`. For tests and the chatbot story.
  - `ensure_indexes()`: unique `{"document_id": 1, "chunk_index": 1}` (name `document_chunk`), `{"batch_id": 1}` (name `batch_id`), `{"user_id": 1, "created_at": -1}` (name `user_created`).
- **FR-6.3** Document shape in `parent_chunks`:

  ```python
  {
    "user_id": "<sub from JWT>",
    "document_id": "<documents._id as str>",
    "batch_id": "<upload batch id>",
    "filename": "report.pdf",
    "chunk_index": 0,                 # 0-based order in the document
    "text": "<parent chunk text>",
    "token_count": 487,
    "char_start": 0, "char_end": 2210,   # offsets in documents.text
    "page_start": 1, "page_end": 2,      # 1-based, inclusive
    "child_count": 6,
    "embedding_model": "text-embedding-3-small",
    "created_at": datetime,           # same value as the documents insert
  }
  ```
- **FR-6.4** Parents are inserted **one `insert_many` per PDF**, in chunk order, after that PDF's `documents` row exists (so `document_id` is real).
- **FR-6.5** Add `parent_chunks - ~500-token parent chunks of uploaded PDFs (chunking)` to the collections index comment in `src/db/mongo_connection.py`.

### FR-7: Child Chunks in ChromaDB (`ChromaDBConnection`, `ChildChunkVectorRepository`, story AC 6 and AC 7)

- **FR-7.1 `ChromaDBConnection`** (`src/db/chroma_connection.py`), the same shape as `MongoDBConnection`:
  - `connect()` creates `chromadb.EphemeralClient(settings=chromadb.config.Settings(anonymized_telemetry=False, allow_reset=True))`. Calling it again replaces the old client.
  - `get_collection(name)` returns `client.get_or_create_collection(name, embedding_function=None, metadata={"hnsw:space": "cosine"})` (on Chroma ≥ 1.0, use the equivalent `configuration={"hnsw": {"space": "cosine"}}`). Before `connect()` it raises `AppException(MSG_SERVER_ERROR, 500)`.
  - `reset()` deletes all collections (tests only). `close()` drops the client.
  - `embedding_function=None` is **required**. Without it Chroma would download and run its default ONNX model. We always pass our own OpenAI vectors.
  - Telemetry is off so that no usage data is sent to a third party.
- **FR-7.2 `ChildChunkVectorRepository`** (`src/repository/chunking.py`): `_collection` is a `@property` returning `ChromaDBConnection.get_collection(CHILD_CHUNKS_COLLECTION)`. Methods, each with `logger.info` on entry:
  - `add(ids, embeddings, documents, metadatas) -> int`: calls `collection.add(...)` in slices of `CHROMA_ADD_BATCH_SIZE`. Returns the count.
  - `delete_by_batch_id(batch_id) -> None`: `collection.delete(where={"batch_id": batch_id})`.
  - `get_by_parent_id(parent_id) -> dict`: `collection.get(where={"parent_id": parent_id}, include=["documents", "metadatas"])`. For tests and the chatbot story.
  - `count() -> int`.
- **FR-7.3 Child ids:** `f"{parent_id}:{child_index}"`. They are unique (the parent id is a unique ObjectId) and the same on every run. Chroma rejects duplicate ids within one `add`.
- **FR-7.4 Child metadata** (every value is `str`, `int` or `bool`; none is `None`):

  | Key | Value |
  |---|---|
  | `parent_id` | The parent's MongoDB `_id` as a string (**story AC 7**) |
  | `document_id` | `documents._id` as a string |
  | `user_id` | The owner, so retrieval can filter with `where={"user_id": ...}` |
  | `batch_id` | For all-or-nothing clean-up |
  | `filename` | For citations |
  | `parent_index`, `child_index` | `int`, both 0-based |
  | `token_count` | `int` |
  | `page_start`, `page_end` | `int`, 1-based |
  | `embedding_model` | e.g. `"text-embedding-3-small"` |

- **FR-7.5** `documents=[child.text ...]`: the child text is stored in Chroma, so a search hit can be shown without a MongoDB lookup. `embeddings` are the float32 arrays from FR-5.3.
- **FR-7.6** Children are added **after** their parents are inserted (the ids come from FR-6.2). For each PDF: insert parents → build child ids and metadata → `add`.
- **FR-7.7** `ChromaDBConnection` must never be used outside repository classes (api-design.md §12).

### FR-8: Schema (`src/schemas/upload.py`)

- **FR-8.1** `UploadedFileResponse` gets `parent_chunks: int | None = None` and `child_chunks: int | None = None`.
- **FR-8.2** `UploadService._summary` sets them for PDFs (including `0`) and leaves them `None` for other types, so `response_model_exclude_none=True` drops them.

### FR-9: Startup & Shutdown (`src/main.py` `lifespan`)

- **FR-9.1** After `MongoDBConnection.connect(...)`: `ChromaDBConnection.connect()`. Inside the existing `try` that handles `PyMongoError`: `ChunkingRepository().ensure_indexes()`.
- **FR-9.2** If `OPENAI_API_KEY` is missing, log `WARNING "OPENAI_API_KEY is not set: PDF uploads will fail"`. Do **not** stop the app: signup, login and non-PDF uploads must keep working. (This differs on purpose from `JWT_SECRET`, which every request needs.)
- **FR-9.3** Warm the tokenizer with `count_tokens("warm-up")`. On first use, tiktoken downloads the `cl100k_base` file (~1.7 MB) from `openaipublic.blob.core.windows.net` and caches it (`TIKTOKEN_CACHE_DIR`, default the OS temp dir). On failure, log `ERROR` with the type name and keep serving; PDF uploads will then return `500`. Document `TIKTOKEN_CACHE_DIR` for offline or Docker setups (FR-10.3).
- **FR-9.4** On shutdown: `ChromaDBConnection.close()` next to `MongoDBConnection.close()`.

### FR-10: Dependencies & Docs

- **FR-10.1** `uv add openai tiktoken chromadb`, pinned with `>=` like the rest. Check that wheels exist for the project's Python (`pyproject.toml` says `>=3.14`; `chromadb` and `tiktoken` ship compiled wheels, so confirm 3.14 support or resolve Open Question 7 of spec 06 first).
- **FR-10.2** `chromadb` pulls in `numpy`, `onnxruntime`, `tokenizers` and others. That is a large install. See Open Question 5.
- **FR-10.3** Add to the env block in `CLAUDE.md` and to `README.md`:
  ```
  OPENAI_API_KEY=<your-openai-key>              # required for PDF uploads (embeddings)
  OPENAI_EMBEDDINGS_MODEL=text-embedding-3-small
  TIKTOKEN_CACHE_DIR=<optional cache dir>       # tokenizer file cache, for offline/Docker use
  ```
  Also note in `CLAUDE.md` under *Key Invariants*: "`ChromaDBConnection` is an in-memory singleton; child chunks are lost on restart."

### FR-11: Test Isolation

- **FR-11.1** `tests/conftest.py` forces `os.environ["OPENAI_API_KEY"] = "test-openai-key-not-real"` and `OPENAI_EMBEDDINGS_MODEL = "text-embedding-3-small"` before imports, so a developer's real key is never used by the test suite.
- **FR-11.2** No unit or e2e test calls OpenAI. A `FakeEmbeddingClient` returns deterministic vectors (e.g. dimension 8, seeded from a hash of the text) and records the inputs.
- **FR-11.3** An optional live test (`tests/integration/test_openai_embeddings.py`) runs only when `RUN_OPENAI_TESTS=1` and a real key is set. It embeds two short texts and checks the vector dimension.

---

## 5. Non-Functional Requirements

### NFR-1: Security & Privacy
- Chunk text, embeddings, the OpenAI key and the JWT are **never** logged at any level. Logs carry counts, ids, token totals, timings, model names and exception type names only.
- Every parent and child stores `user_id` from the token. The chatbot story **must** filter by `user_id` (Mongo query and Chroma `where`) so users never retrieve each other's chunks.
- PDF text is sent to OpenAI. This is a third-party data transfer and must be stated in the README (see Open Question 6).
- Chroma telemetry is disabled (FR-7.1).
- OpenAI error text is never passed to the client; it could contain request details.

### NFR-2: Performance
- Splitting a 500-page, 5 M-character PDF takes under 3 s locally. The tokenizer is cached; each unit is encoded once.
- Embedding 2000 children takes 8 OpenAI calls, typically 5–20 s. The whole upload, at the limit, finishes within the frontend's 60 s `UPLOAD_TIMEOUT`. Everything still runs in the router's threadpool (spec 06 FR-2.2); the event loop is never blocked.
- Extra peak memory per request: chunk texts (about 1.3× the extracted text, because children overlap and are copies) plus float32 vectors (≤ ~12 MB at the limit).

### NFR-3: Reliability
- An OpenAI outage gives a clean `503` and stores nothing.
- A MongoDB or Chroma failure while storing chunks gives a clean `500` and removes the batch from all three stores (FR-4.4).
- **Known limit:** the Chroma collection is in memory. After a backend restart, `parent_chunks` still exist but no children point to them, so those documents can't be searched until re-uploaded (Open Question 4).

### NFR-4: Observability
- `INFO`: chunk plan per PDF (`parents=%d children=%d tokens=%d`), each OpenAI call (FR-5.6), parents inserted (document id, count), children added (count), batch summary.
- `WARNING`: PDF with no text to chunk, child limit exceeded (counts), `OPENAI_API_KEY` missing at startup.
- `ERROR`: OpenAI failures (type name, HTTP status), MongoDB or Chroma failures (type name), clean-up failures.

---

## 6. Acceptance Criteria

| ID | Given | When | Then |
|---|---|---|---|
| AC-1 | Valid token; embeddings faked | POST one PDF with about 1,200 tokens of text over 3 pages | `200`. `parent_chunks` is 3 (≈ 500 + 500 + 200). Every parent has `token_count ≤ 500`; every parent except the last has ≥ 250. |
| AC-2 | As AC-1 | Inspect `parent_chunks` | 3 rows with `document_id` = the response's `files[0].id`, `chunk_index` 0..2, the correct `user_id`, `page_start ≤ page_end`, and `child_count` matching Chroma. |
| AC-3 | As AC-1 | Inspect Chroma `child_chunks` | `count()` = `child_chunks` from the response. Every child has `token_count ≤ 100`; every child except the last of its parent has ≥ 50. |
| AC-4 | As AC-1 | For each child, read `metadata.parent_id` | It equals the string `_id` of an existing `parent_chunks` row, and the child text is a substring of that parent's text (**story AC 7**). |
| AC-5 | As AC-1 | Compare children inside one parent | Neighbouring children overlap by ≤ 20 tokens. No child spans two parents. |
| AC-6 | As AC-1 | Inspect the fake embedding client | It received every child text exactly once, in order. Each stored Chroma embedding equals the fake vector for that text (**story AC 4**). |
| AC-7 | As AC-1 | Inspect the parent ids collected by `ChunkingRepository.insert_many` | They equal the `_id`s MongoDB generated, in chunk order (**story AC 3**). |
| AC-8 | `.env` with `OPENAI_API_KEY` set | Start the backend and upload a PDF (manual / live test) | Embeddings are created with the key from `.env`. The key does not appear in `logs/app.log` (**story AC 5**). |
| AC-9 | `OPENAI_API_KEY` unset | Start the backend; POST a PDF; POST a CSV | Startup logs a `WARNING` and the app serves. PDF → `500`, nothing stored. CSV → `200`. |
| AC-10 | Fake client raises `EmbeddingUnavailableError` | POST a PDF | `503` with the global error shape. `documents`, `parent_chunks` and Chroma are all empty. |
| AC-11 | Fake client raises `EmbeddingError` | POST a PDF | `500`. Nothing stored. |
| AC-12 | Chroma `add` patched to raise | POST a PDF + a CSV | `500`. `documents` and `parent_chunks` contain nothing from this batch. Chroma has nothing with this `batch_id`. |
| AC-13 | `ChunkingRepository.insert_many` raises `PyMongoError` | POST a PDF | `500`. The `documents` row for the batch was removed. |
| AC-14 | `MAX_CHILD_CHUNKS_PER_REQUEST` patched to 5 | POST a PDF that gives more than 5 children | `413`. OpenAI is **not** called. Nothing stored. |
| AC-15 | Valid token | POST a scanned PDF (no text) | `200` with `parent_chunks: 0, child_chunks: 0`. A `documents` row exists. No parent or child rows. `WARNING` logged. |
| AC-16 | Valid token | POST a CSV, XLSX, XLS or TXT only | Response is exactly as in spec 06 (no chunk keys). OpenAI not called. No parent or child rows. |
| AC-17 | Valid token | POST 2 PDFs + 1 CSV | `200`. Each PDF's parents and children point to its own `document_id`. Embedding batches may span both PDFs, but every child's `parent_id` is correct. |
| AC-18 | Valid token | POST a PDF whose text is one 3,000-character word with no spaces | `200`. Every chunk is within its token limit (token-slice fallback). |
| AC-19 | Valid token | POST a PDF containing the literal text `<|endoftext|>` | `200`. Not rejected by the tokenizer. |
| AC-20 | Any request | Inspect `logs/app.log` | No chunk text, embeddings, OpenAI key or token appears. |
| AC-21 | Successful PDF upload | Inspect the response body | No chunk text, parent ids, embeddings or Chroma ids in the response (§3.1). |
| AC-22 | Frontend and backend running, real key | Upload a PDF from `/upload` | Redirect to `/chatbot`. `parent_chunks` and Chroma hold the PDF's chunks. |

---

## 7. Testing

Follow api-design.md §11. No test calls OpenAI (FR-11).

**Unit — `tests/unit/test_text_chunker.py`** (pure, no mocks):
- `count_tokens` matches `tiktoken.get_encoding("cl100k_base").encode` for ASCII, accented text, CJK and `<|endoftext|>`.
- `split_text` with short text gives one chunk; with empty or whitespace text gives `[]`.
- No chunk over `max_tokens` on several generated texts (paragraphs, long sentences, no punctuation, one huge word).
- All chunks except the last are ≥ 50 % of `max_tokens` (fill rule).
- `input[c.start:c.end] == c.text` for every chunk. Chunks are in order. Without overlap, the chunks cover all non-whitespace text exactly once.
- Overlap: neighbouring chunks share trailing/leading units of ≤ `overlap_tokens` tokens; overlap is 0 when the last unit is too long.
- Chunks end on sentence boundaries when sentences are shorter than the limit.

**Unit — `tests/unit/test_chunking_service.py`** (`ChunkingRepository`, `ChildChunkVectorRepository` and `EmbeddingClient` are `MagicMock`s or the fake):
- `plan`: parent and child counts, two-level nesting, page ranges across 3 pages and across a page break, empty text → empty plan.
- `embed`: one call for all children across plans; vectors land on the right child; wrong vector count → `500`; `EmbeddingUnavailableError` → `503`.
- `store`: parents inserted in order with all FR-6.3 fields; child ids `"{parent_id}:{i}"`; every child metadata has the right `parent_id` and no `None` values; returns the right `ChunkCounts`.
- `store` with `PyMongoError` → `500`; Chroma error → `500`. `AppException` is never wrapped twice.
- `delete_batch` calls both repositories and swallows (but logs) their errors.

**Unit — `tests/unit/test_upload_service.py`** (extend; `ChunkingService` mocked):
- PDF: `plan` → `embed` → `insert_many(documents)` → `store`, in that order. Non-PDF: `ChunkingService` not called.
- Child limit exceeded → `413`; `embed` and both inserts not called.
- Embedding failure → `503`; `insert_many` not called.
- `store` failure → `delete_batch` and `delete_by_batch_id` both called; original status returned.
- Response has `parent_chunks` and `child_chunks` for PDFs only.

**Unit — `tests/unit/test_embeddings.py`** (`openai.OpenAI` patched):
- Batching by `EMBEDDING_BATCH_SIZE`; results re-ordered by `index`; float32 output; empty input makes no call.
- Missing key → `EmbeddingError` before any call.
- Each row of the FR-5.4 table maps to the right exception. The key and the OpenAI message never appear in the raised message or logs (`caplog`).
- `OPENAI_EMBEDDINGS_MODEL` read from the env; default used when unset.

**Unit — `tests/unit/test_chunking_repository.py`**:
- `ChildChunkVectorRepository` against a real `EphemeralClient` (in memory, fast): add in slices, get by parent, delete by batch, count. `ChromaDBConnection.reset()` between tests.
- `get_collection` before `connect()` → `AppException(500)`.
- `ChunkingRepository` with a mocked collection: `insert_many` returns ids in input order.

**Unit — `tests/unit/test_upload_schemas.py`** (extend): the new optional fields, and their exclusion when `None`.

**E2E — `tests/e2e/test_chunking_api.py`** (`TestClient`, real test MongoDB, real in-memory Chroma, `FakeEmbeddingClient` patched into `ChunkingService`; clean `documents`, `parent_chunks` and Chroma per test):
- AC-1 to AC-7 and AC-9 to AC-21 (AC-8 and AC-22 are manual or live).
- Build PDFs with `pymupdf` (`page.insert_text`), as `tests/upload_samples.py` already does, with known multi-page text.

**Regression:** every existing upload, signup, login and frontend test passes unchanged. Non-PDF uploads give byte-for-byte the same response as before.

---

## 8. Out of Scope

- Retrieval: querying Chroma, loading parents, building chatbot prompts (the `/chatbot` story).
- Chunking TXT, CSV, XLS or XLSX uploads.
- A persistent vector store (`chromadb.PersistentClient`, Chroma server, MongoDB Atlas Vector Search) and rebuilding Chroma after a restart.
- Background or asynchronous processing (job queue, progress polling).
- Re-chunking or re-embedding existing documents, deleting documents and their chunks.
- Semantic or layout-aware chunking (headings, tables, columns), OCR.
- Deduplicating identical PDFs or caching embeddings across uploads.
- Per-user quotas or cost tracking for OpenAI usage.

---

## 9. Open Questions

1. **`_extract_pdf()`:** the story names `_extract_pdf()` in `upload.py`, but the code has `extract_pdf()` in `src/utils/file_extractors.py`, called from `UploadService._process_file`. This spec reuses that without renaming. If a private `UploadService._extract_pdf()` wrapper is wanted, say so; it would only add a layer.
2. **Trigger:** this spec chunks PDFs inside `POST /api/upload`, so the user gets one success response once everything is stored (story AC 8). Alternative: a separate `POST /api/chunking/{document_id}` that reads `documents.text`. That keeps uploads fast but needs a second frontend call. Recommendation: the current design.
3. **Chunk sizes and overlap:** limits are hard maxima of 500/100 tokens with ≥ 50 % fill, 0 parent overlap and 20-token child overlap. Confirm, or give a target range (e.g. 450–550) if "approximately" should allow going over.
4. **In-memory Chroma:** as the story asks, vectors are lost on every restart and orphaned parents stay in MongoDB. Options: (a) accept for now (current spec); (b) `PersistentClient(path=...)`, a one-line change in `ChromaDBConnection.connect`; (c) also save child embeddings in MongoDB and rebuild Chroma on startup. Recommendation: (a) now, (b) before any real use.
5. **`chromadb` size:** it brings in `onnxruntime` and more, even though we pass our own vectors. Acceptable for this project? The only lighter options are a different store or `chromadb-client` with a Chroma server, which is no longer in-memory.
6. **Data sent to OpenAI:** PDF text leaves the system. Is that acceptable for the documents users will upload, and should the upload page say so?
7. **Limits:** `MAX_CHILD_CHUNKS_PER_REQUEST = 2000` (≈ 200k tokens ≈ 400 dense pages per request) is chosen to fit the 60 s frontend timeout. Should it be higher, with `UPLOAD_TIMEOUT` raised to match?
8. **Embedding model:** default `text-embedding-3-small` (1536 dims, cheapest). Use `text-embedding-3-large` instead? Whatever is chosen, changing it later means re-embedding, since the chatbot must query with the same model.
