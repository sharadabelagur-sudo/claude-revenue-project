# Feature Spec 08: CSV / XLS / XLSX Row Chunking, Embeddings & Vector Storage (Backend)

| Field | Value |
|---|---|
| Feature | Turn every data row of an uploaded CSV, XLS or XLSX file into a readable `Column: value` line, group every 10 rows into one chunk, embed each chunk with OpenAI and store it in an in-memory ChromaDB collection. |
| Endpoint | `POST /api/upload` (existing; this spec extends its CSV/XLS/XLSX path and its response) |
| Stack | FastAPI (`src/`), MongoDB (pymongo), `openpyxl` / `xlrd` / `csv` (already used), `tiktoken`, `openai`, `chromadb` (all already installed by spec 07) |
| Rules | [.claude/rules/api-design.md](../rules/api-design.md), [CLAUDE.md](../../CLAUDE.md) |
| Builds on | [06-upload-api-file-conversion.md](06-upload-api-file-conversion.md) (`extract_csv/xls/xlsx`, `SheetData`), [07-pdf-chunking.md](07-pdf-chunking.md) (`ChunkingService`, `EmbeddingClient`, `ChromaDBConnection`) |
| Consumer | The future `/chatbot` retrieval story (search row chunks next to PDF child chunks) |
| Status | Draft (2026-11-25). **Tabular vector path superseded by [spec 09](09-kg-pipeline.md)** (2026-11-27): CSV/XLS/XLSX now go to the knowledge graph only; `row_chunker.py` is kept for the KG windows. |

---

## 1. User Story

> As a **logged-in user**, I want **the spreadsheets and CSV files I upload to be split into searchable chunks with embeddings**, so that **the chatbot can find the rows that answer my question**.

**Description (from the story):** Build a processing pipeline for CSV and XLSX files. Convert each row into a human-readable key-value representation using the column headers. Group every 10 rows into one chunk (instead of token-based chunking). Generate an embedding for each chunk with the OpenAI Embedding model (API key from `.env`) and store the chunks with their embeddings in an in-memory ChromaDB collection.

### 1.1 Acceptance Criteria as Written

1. Support processing of CSV, XLS and XLSX files.
2. Convert each row into a readable key-value format using the column names.
3. Group every 10 rows into a single chunk.
4. Generate embeddings for each chunk using the OpenAI Embedding model.
5. Load the OpenAI API key from the `.env` file.
6. Store each chunk and its embedding in an in-memory ChromaDB collection.
7. Return a success response after all chunks have been processed and stored.

### 1.2 Analysis of the Story

| Story element | What the code does today | Decision |
|---|---|---|
| "the extracted text for CSV or XLSX files in `upload.py`" | `UploadService._process_file` ([src/services/upload.py:153](../../src/services/upload.py#L153)) calls `extract()` → `extract_csv` / `extract_xls` / `extract_xlsx` in [src/utils/file_extractors.py](../../src/utils/file_extractors.py). Each returns an `ExtractionResult` with **two** forms of the data: `text` (a `## <sheet>` line, then tab-separated lines, spec 06 FR-6.6) and `sheets: list[SheetData(name, columns, rows)]`. `_build_sheet` has already picked the header row (first non-empty row), made column names unique (`column_<n>` for blanks, `name_2` for duplicates), dropped leading/trailing empty rows, and (for XLS/XLSX) trimmed empty trailing columns. Cell values are `str \| int \| float \| bool \| None`; dates are already ISO strings. | **Build chunks from `ExtractionResult.sheets`, not from `text`.** The sheets already pair each value with its column, so no re-parsing of tab-separated text (which breaks on values containing tabs). No second parse of the file, no change to the extractors. |
| "utilise the `ChunkingService` class" | `ChunkingService` ([src/services/chunking.py](../../src/services/chunking.py)) has `plan` → `check_limit` → `embed` → `store` → `delete_batch`, all PDF-specific (`DocumentChunkPlan` of parents and children). `UploadService` calls it from `_plan_chunks` and `_store_chunks`, but only when `file_type == "pdf"`. | **Extend `ChunkingService`** with a table path (`plan_table`, `store_table`) and make `check_limit`, `embed` and `delete_batch` handle both kinds. The upload pipeline order, the "embed before any write" rule and the all-or-nothing clean-up from spec 07 FR-4 are reused unchanged. |
| "Support CSV, XLS and XLSX" | All three are already extracted to the same `SheetData` shape. | One code path for all three (`file_type in {"csv", "xls", "xlsx"}`). TXT is **not** chunked (§8). |
| "readable key-value format using the column names" | — | One line per row: `Row 3: Name: Alice Smith \| Region: EMEA \| Amount: 1200`. Empty cells are left out (FR-3). |
| "Group every 10 rows into a single chunk (instead of token-based chunking)" | — | `ROWS_PER_CHUNK = 10`. Chunks never span two sheets; the last chunk of a sheet holds the remaining 1–10 rows. Fully empty rows are skipped and do not count. There is **no parent/child split** and no overlap. |
| Not in the story: the model's input limit | `text-embedding-3-*` accepts at most **8,191 tokens per input** and **300,000 tokens per request**. Ten rows of a wide sheet (or one cell holding a long note) can exceed 8,191 tokens. Today's `EmbeddingClient` batches by count only (256 inputs), which is safe for 100-token PDF children but not for row chunks of up to ~8k tokens. | A 10-row group over `MAX_ROW_CHUNK_TOKENS` (8,000) is split into smaller row groups so every chunk fits (FR-3.6). A **single** row over the limit rejects the upload with `413`. `EmbeddingClient.embed` gains a per-call token budget (FR-5). |
| Not in the story: cost & time | A 10 MB CSV can hold 100k+ rows → 10k+ chunks. The frontend waits 60 s (`UPLOAD_TIMEOUT`). | Per-request limits: `MAX_ROW_CHUNKS_PER_REQUEST = 1000` (10,000 rows) and `MAX_EMBEDDING_TOKENS_PER_REQUEST = 250,000` across PDFs and tables together. Above either → `413`, before OpenAI is called (FR-4.2). See Open Question 3. |
| "in-memory ChromaDB collection" | Spec 07 stores PDF children in the `child_chunks` collection. Every row there has a `parent_id` pointing at MongoDB `parent_chunks` (spec 07 AC-4). | Row chunks are self-contained (the chunk *is* the context), so they go into their **own** Chroma collection `row_chunks` with no `parent_id`. No new MongoDB collection: the full rows are already stored in `documents.sheets` (spec 06 FR-7.3). See Open Question 1. |
| "Return a success response after all chunks are processed and stored" | Spec 07 returns `parent_chunks` / `child_chunks` per PDF. | Same all-or-nothing rule. The response gains `row_chunks` per CSV/XLS/XLSX file (§3.1). |
| Side effect: a missing `OPENAI_API_KEY` | Today CSV/XLS/XLSX uploads succeed without a key (spec 07 AC-9). | They now **need** the key (unless the file has no data rows). The startup warning text and spec 07 AC-9 / AC-16 change (§2, FR-9). |

---

## 2. Current State & Dependencies

| Item | Status | Action |
|---|---|---|
| `src/utils/file_extractors.py` | `SheetData(name, columns, rows)` per sheet; CSV has one sheet named after the file stem. Limits: 1,000,000 cells, 5,000,000 characters per file. | **No change.** |
| `src/utils/row_chunker.py` | Does not exist | **New.** Pure row formatting and grouping (FR-3). |
| `src/services/chunking.py` | PDF only | Add `plan_table`, `store_table`, the table dataclasses and constants; generalise `check_limit`, `embed`, `delete_batch` (FR-4). |
| `src/repository/chunking.py` | `ChunkingRepository` (Mongo `parent_chunks`), `ChildChunkVectorRepository` (Chroma `child_chunks`) | Add `RowChunkVectorRepository` (Chroma `row_chunks`) (FR-6). |
| `src/utils/embeddings.py` | `embed(texts, batch_size)` batches by count only | Add optional token-aware batching (FR-5). |
| `src/services/upload.py` | `_plan_chunks` / `_store_chunks` / `_summary` handle PDFs only | Also handle `csv`, `xls`, `xlsx` (FR-4.6). |
| `src/schemas/upload.py` | `UploadedFileResponse` has `parent_chunks`, `child_chunks` | Add `row_chunks` (FR-7). |
| `src/db/chroma_connection.py` | Index comment lists `child_chunks` | Add `row_chunks` to the comment (api-design.md §9). |
| `src/main.py` | Warns `"OPENAI_API_KEY is not set: PDF uploads will fail"` | Change the text (FR-9). |
| `tests/chunking_fakes.py` | `FakeEmbeddingClient.embed(texts, batch_size=256)` | Accept the new keyword arguments (FR-10.1). |
| `tests/e2e/test_upload_api.py` | Posts CSV/XLS/XLSX files with the real `EmbeddingClient`; `tests/conftest.py` blocks `openai.OpenAI` | **Will fail** once tabular files are embedded. Must patch `FakeEmbeddingClient` and connect Chroma (FR-10.2). |
| `tests/e2e/test_chunking_api.py` | `test_non_pdf_uploads_unchanged`, `test_missing_key_fails_pdf_but_not_csv` assert CSVs are **not** chunked | Update to the new behaviour (FR-10.3). |
| `pyproject.toml`, `.env` | `openai`, `tiktoken`, `chromadb`, `OPENAI_API_KEY`, `OPENAI_EMBEDDINGS_MODEL` already present | **No change.** |
| Frontend | Maps status codes only | **No change.** `413` and `5xx` are already handled. |

---

## 3. API Contract Changes

The request body (spec 06 §3.1) is **unchanged**.

### 3.1 Success Response — `200 OK`

Same as spec 07 §3.1. CSV, XLS and XLSX entries get one more field:

```json
{
  "success": true,
  "message": "3 files uploaded",
  "files": [
    { "id": "665f…", "filename": "report.pdf", "file_type": "pdf", "size": 48213, "pages": 4,
      "characters": 9120, "parent_chunks": 5, "child_chunks": 27 },
    { "id": "665f…", "filename": "leads.csv", "file_type": "csv", "size": 3120, "rows": 54,
      "characters": 3088, "row_chunks": 6 },
    { "id": "665f…", "filename": "q3.xlsx", "file_type": "xlsx", "size": 20480, "sheets": 2, "rows": 35,
      "characters": 4410, "row_chunks": 5 }
  ]
}
```

| Field | Notes |
|---|---|
| `row_chunks` | CSV, XLS and XLSX only. Number of row chunks embedded and stored in Chroma for this file. `0` when the file has no non-empty data rows (header only, or only empty sheets). |

- `rows` (spec 06) is unchanged: it still counts every data row, including fully empty inner rows that are not chunked.
- The response **never** contains chunk text, embeddings or Chroma ids. The `message` text does not change.
- PDF and TXT entries do not have `row_chunks` (`response_model_exclude_none=True`).

### 3.2 Error Responses (additions to spec 07 §3.2)

| Status | Cause | Message |
|---|---|---|
| `413` | One data row on its own formats to more than `MAX_ROW_CHUNK_TOKENS` tokens | `"The uploaded files are too large to process."` (`MSG_TOO_LARGE`) |
| `413` | The tables in one request produce more than `MAX_ROW_CHUNKS_PER_REQUEST` row chunks | same |
| `413` | All embedding inputs of the request (PDF children + row chunks) exceed `MAX_EMBEDDING_TOKENS_PER_REQUEST` tokens | same |
| `503` / `500` | OpenAI, Chroma, tokenizer or key problems while processing a CSV/XLS/XLSX | Exactly as spec 07 §3.2 (`MSG_EMBEDDING_UNAVAILABLE`, `MSG_SERVER_ERROR`) |

- **Every error is all-or-nothing:** after any error, nothing from the request is left in `documents`, `parent_chunks`, Chroma `child_chunks` or Chroma `row_chunks`.
- Messages never contain row text, cell values, column names, OpenAI error text or the API key.

---

## 4. Functional Requirements

### FR-1: Files & Naming (api-design.md §2)

| Layer | File | Name | Role |
|---|---|---|---|
| Service | `src/services/chunking.py` | `ChunkingService` (extended) | Plans row chunks, embeds them with the PDF children, stores them, cleans up |
| Repository (Chroma) | `src/repository/chunking.py` | `RowChunkVectorRepository` (new) | Collection `row_chunks` |
| Row formatting | `src/utils/row_chunker.py` (new) | `format_row`, `group_rows`, `RowGroup` | Pure functions: no I/O, no logging of values |
| Embeddings | `src/utils/embeddings.py` | `EmbeddingClient.embed` (extended) | Token-aware batching |
| Schemas | `src/schemas/upload.py` | `UploadedFileResponse` (extended) | No new endpoint, so no router and no `src/schemas/chunking.py` |

- `ChromaDBConnection` is used **only** inside repository classes (api-design.md §12).
- `ChunkingService` never imports `openai` or `chromadb` directly.

### FR-2: Configuration (`src/services/chunking.py`, module level)

| Constant | Value | Notes |
|---|---|---|
| `ROWS_PER_CHUNK` | `10` | Story AC 3 |
| `MAX_ROW_CHUNK_TOKENS` | `8000` | Under the 8,191-token input limit of `text-embedding-3-*`, with room for tokenizer differences |
| `MAX_ROW_CHUNKS_PER_REQUEST` | `1000` | 10,000 rows per request |
| `MAX_EMBEDDING_TOKENS_PER_REQUEST` | `250_000` | Across PDF children and row chunks. PDFs at their own limit (2000 × 100 = 200k) stay under it, so PDF behaviour does not change |
| `EMBEDDING_BATCH_MAX_TOKENS` | `250_000` | Per OpenAI call (the API allows 300k) |
| `ROW_CHUNKS_COLLECTION` | `"row_chunks"` | Chroma (defined in `src/repository/chunking.py`, re-exported like `CHILD_CHUNKS_COLLECTION`) |

Read at call time, so tests can patch them (same pattern as spec 07 FR-2). `EMBEDDING_BATCH_SIZE`, `CHROMA_ADD_BATCH_SIZE` and `MAX_CHILD_CHUNKS_PER_REQUEST` are reused unchanged.

### FR-3: Row Formatting & Grouping (`src/utils/row_chunker.py`, story AC 2 and AC 3)

```python
CellValue = str | int | float | bool | None   # import from src.utils.file_extractors

def format_value(value: CellValue) -> str                       # "" for empty
def format_row(columns: list[str], row: list[CellValue], row_number: int) -> str | None
def chunk_header(filename: str, file_type: str, sheet_name: str, row_start: int, row_end: int) -> str

@dataclass(frozen=True)
class RowGroup:
    lines: list[str]      # formatted rows, in order
    row_start: int        # 1-based data-row number of the first row in the group
    row_end: int          # 1-based data-row number of the last row in the group
    row_count: int        # == len(lines)

def group_rows(columns: list[str], rows: list[list[CellValue]], rows_per_chunk: int) -> list[RowGroup]
```

- **FR-3.1 Values** (`format_value`):
  - `None` and whitespace-only strings → `""` (the cell is left out of the row).
  - `bool` → `"true"` / `"false"` (checked before `int`, since `bool` is an `int`).
  - `float` with an integral value → no decimal part (`120.0` → `"120"`). Other floats → `repr`-style `str(value)`.
  - Everything else → `str(value)`.
  - Then strip, and replace every run of whitespace (including `\n`, `\r`, `\t`) with one space, so a multi-line cell stays on its row's line.
- **FR-3.2 Row line** (`format_row`): `Row {row_number}: {col}: {value} | {col}: {value} | …`
  - Pairs in column order; a pair whose value is `""` is left out.
  - Column names get the same whitespace collapse as values. They are already unique and non-blank (`_column_names`).
  - **Ragged CSV rows** (spec 06 keeps them): a value beyond the last column gets the key `column_<n>` (1-based position). Missing trailing values are simply absent.
  - A row where every value is empty → `None` (skipped).
  - `row_number` is the 1-based index in `SheetData.rows`, i.e. the *n*-th data row after the header. It is **not** the spreadsheet row number (Open Question 4).
- **FR-3.3 Chunk header** (`chunk_header`), the first line of every chunk so the embedding knows where the rows came from:
  - CSV: `File: leads.csv | Rows 1-10` (the CSV's sheet name is just the file stem, so it is left out).
  - XLS/XLSX: `File: q3.xlsx | Sheet: Pipeline | Rows 1-10`.
- **FR-3.4 Grouping** (`group_rows`): walk the rows in order, skip `None` lines, and close a group when it holds `rows_per_chunk` lines. The last group of a sheet holds the remaining 1–`rows_per_chunk` lines. A sheet with no columns or no non-empty rows → `[]`. Because empty rows are skipped, `row_end - row_start + 1` can be larger than `row_count`.
- **FR-3.5 Chunk text** = `chunk_header(...) + "\n" + "\n".join(group.lines)`. Example:

  ```
  File: leads.csv | Rows 1-10
  Row 1: Name: Alice Smith | Email: alice@example.com | Region: EMEA | Amount: 1200
  Row 2: Name: Bob Jones | Region: APAC | Amount: 80
  …
  Row 10: Name: Chen Wei | Email: chen@example.com | Amount: 455.5
  ```
- **FR-3.6 Token limit** (applied in `ChunkingService.plan_table`, which has the tokenizer): count each chunk with `count_tokens` from `src/utils/text_chunker.py` (`cl100k_base`, spec 07 FR-3.1). If a chunk is over `MAX_ROW_CHUNK_TOKENS`, re-pack **that group's** rows greedily into smaller groups (same header format, recomputed row range) so each stays within the limit. If a single row with its header is still over the limit, raise `ExtractionLimitError("a row is too large to process")` → `413` (FR-4.2). Groups that fit are never changed, so in the normal case every chunk has exactly 10 rows.
- **FR-3.7** No function in this module logs, writes to disk or calls the network. It never raises on any `CellValue`.

### FR-4: `ChunkingService` & Upload Pipeline (`src/services/chunking.py`, `src/services/upload.py`)

New internal dataclasses in `src/services/chunking.py` (not API schemas):

```python
@dataclass
class RowChunkPlan:
    text: str
    token_count: int
    sheet_name: str
    sheet_index: int          # 0-based position in ExtractionResult.sheets
    row_start: int
    row_end: int
    row_count: int
    embedding: numpy.ndarray | None = None

@dataclass
class TableChunkPlan:
    chunks: list[RowChunkPlan] = field(default_factory=list)

    @property
    def token_count(self) -> int: ...

@dataclass(frozen=True)
class ChunkCounts:            # extended: one type for both kinds
    parents: int = 0
    children: int = 0
    rows: int = 0
```

New and changed public methods (all synchronous):

```python
def plan_table(self, sheets: list[SheetData], *, filename: str, file_type: str) -> TableChunkPlan   # new
def check_limit(self, plans: list[DocumentChunkPlan | TableChunkPlan]) -> None                      # both kinds
def embed(self, plans: list[DocumentChunkPlan | TableChunkPlan]) -> None                            # both kinds
def store_table(self, plan: TableChunkPlan, *, document_id: str, user_id: str, batch_id: str,
                filename: str, file_type: str, created_at: datetime) -> ChunkCounts                 # new
def delete_batch(self, batch_id: str) -> None                                                       # + row_chunks
```

`ChunkingService.__init__` also creates `self._row_vectors = RowChunkVectorRepository()`.

- **FR-4.1 `plan_table`** (pure apart from the tokenizer): for each sheet in order, `group_rows(sheet.columns, sheet.rows, ROWS_PER_CHUNK)`, build the chunk text (FR-3.5), count tokens and apply FR-3.6. Chunk order is sheet order, then row order. A tokenizer failure → `AppException(MSG_SERVER_ERROR, 500)` (same as `plan`). `ExtractionLimitError` from FR-3.6 → `AppException(MSG_TOO_LARGE, 413)` with a `WARNING` (no values logged). Log `INFO "Table chunk plan: sheets=%d chunks=%d tokens=%d"`.
- **FR-4.2 `check_limit`** (runs before OpenAI and before any write). In this order, each → `WARNING` with counts only and `AppException(MSG_TOO_LARGE, 413)`:
  1. PDF children over `MAX_CHILD_CHUNKS_PER_REQUEST` (unchanged).
  2. Row chunks over `MAX_ROW_CHUNKS_PER_REQUEST`.
  3. `sum(child.chunk.token_count) + sum(row.token_count)` over `MAX_EMBEDDING_TOKENS_PER_REQUEST`.
- **FR-4.3 `embed`**: collect the embedding targets of **all** plans in request order (PDF children, then row chunks, file by file) and call `self._embedder.embed(texts, batch_size=EMBEDDING_BATCH_SIZE, token_counts=..., max_batch_tokens=EMBEDDING_BATCH_MAX_TOKENS)` **once**. Error mapping and the vector-count check are unchanged from spec 07 FR-4.3. Each vector is written back to its `ChildPlan.embedding` or `RowChunkPlan.embedding`.
- **FR-4.4 `store_table`**: empty plan → `ChunkCounts()` without touching Chroma. Any chunk without an embedding → `500` (same guard as `store`). Build ids and metadata (FR-6.3, FR-6.4) and call `self._row_vectors.add(..., batch_size=CHROMA_ADD_BATCH_SIZE)`. Chroma errors → `AppException(MSG_SERVER_ERROR, 500)`; an `AppException` from the repository is re-raised unchanged. Returns `ChunkCounts(rows=len(ids))`. Log `INFO "Row chunks stored: document_id=%s chunks=%d"`.
- **FR-4.5 `delete_batch`**: also `self._row_vectors.delete_by_batch_id(batch_id)`, in its own `try` (best effort, logged, never raises), like the existing two deletes.
- **FR-4.6 `UploadService` changes** (pipeline order of spec 07 FR-4 is kept):
  1. *Batch checks, decode and extract every file (spec 06).*
  2. **Plan** (`_plan_chunks`): PDFs as today; for `file_type in TABULAR_TYPES = {"csv", "xls", "xlsx"}`, `self._chunking.plan_table(result.sheets, filename=item.filename, file_type=result.file_type)`. A table with no non-empty rows gets an empty plan and a `WARNING "Table has no rows to chunk: name=%s"`. TXT gets no plan.
  3. **Limit check**, 4. **Embed** — one call each for all plans (unchanged calls, now with both kinds).
  5. *Insert `documents`.*
  6. **Store chunks** (`_store_chunks`): in request order, `store` for a `DocumentChunkPlan`, `store_table` for a `TableChunkPlan`. On `AppException` → `_cleanup(batch_id)` and re-raise the same object (unchanged).
  7. **Response** (`_summary`): `row_chunks = counts.rows` for tabular files (`0` when empty); `None` otherwise. PDF fields unchanged. The `Upload stored` log line gains `row_chunks=%d`.
- **FR-4.7 Error wrapping (api-design.md §7):** only low-level exceptions are converted to `AppException`; an `AppException` is never caught and wrapped again.
- **FR-4.8** `documents` is unchanged: no chunk data is added; `sheets` and `text` stay exactly as spec 06 stores them. A file's row chunks are found with Chroma `where={"document_id": ...}`.

### FR-5: Token-Aware Embedding Batches (`src/utils/embeddings.py`)

```python
def embed(self, texts: list[str], batch_size: int = DEFAULT_BATCH_SIZE, *,
          token_counts: list[int] | None = None, max_batch_tokens: int | None = None) -> list[numpy.ndarray]
```

- **FR-5.1** When both `token_counts` and `max_batch_tokens` are given, a batch is closed before adding a text that would push its token total over `max_batch_tokens`, or when it reaches `batch_size` texts. A single text is always sent, even if alone. Without them, behaviour is exactly as today.
- **FR-5.2** `len(token_counts) != len(texts)` → `EmbeddingError("unexpected embedding input")` before any call.
- **FR-5.3** Everything else (lazy client, key from env, error mapping, float32, order by `index`, logging without texts) is unchanged from spec 07 FR-5. The key from `.env` (story AC 5) is the same `OPENAI_API_KEY`.

### FR-6: Row Chunks in ChromaDB (`RowChunkVectorRepository`, story AC 6)

- **FR-6.1** `_collection` is a `@property` returning `ChromaDBConnection.get_collection(ROW_CHUNKS_COLLECTION)` (cosine, `embedding_function=None`, as spec 07 FR-7.1).
- **FR-6.2** Methods, each with `logger.info` on entry (counts and ids only):
  - `add(ids, embeddings, documents, metadatas, batch_size) -> int` — slices of `batch_size`.
  - `delete_by_batch_id(batch_id) -> None` — `delete(where={"batch_id": batch_id})`.
  - `get_by_document_id(document_id) -> dict` — `get(where={"document_id": document_id}, include=["documents", "metadatas", "embeddings"])`. For tests and the chatbot story.
  - `count() -> int`.

  `add`, `delete_by_batch_id` and `count` are identical to `ChildChunkVectorRepository`; move them into a private base class `_ChromaVectorRepository` with a `collection_name` class attribute, and keep `get_by_parent_id` on the child repository only.
- **FR-6.3 Ids:** `f"{document_id}:{chunk_index}"` (0-based across the whole file). Unique, because `document_id` is a unique ObjectId; stable across runs.
- **FR-6.4 Metadata** (every value `str` or `int`; none `None`):

  | Key | Value |
  |---|---|
  | `document_id` | `documents._id` as a string |
  | `user_id` | The owner, for `where={"user_id": ...}` in retrieval |
  | `batch_id` | For all-or-nothing clean-up |
  | `filename` | For citations |
  | `file_type` | `"csv"`, `"xls"` or `"xlsx"` |
  | `sheet_name` | `SheetData.name` |
  | `sheet_index` | `int`, 0-based |
  | `chunk_index` | `int`, 0-based across the file |
  | `row_start`, `row_end` | `int`, 1-based data-row numbers (FR-3.2) |
  | `row_count` | `int`, rows in this chunk (1–10) |
  | `token_count` | `int` |
  | `embedding_model` | e.g. `"text-embedding-3-small"` (the chatbot must query with the same model) |

- **FR-6.5** `documents=[chunk.text …]`: the full chunk text is stored, so a search hit can be shown without a MongoDB lookup. `embeddings` are the float32 vectors.
- **FR-6.6** Add `row_chunks - 10-row chunks of uploaded CSV/XLS/XLSX files with OpenAI embeddings (chunking)` to the index comment in `src/db/chroma_connection.py`.

### FR-7: Schema (`src/schemas/upload.py`)

- **FR-7.1** `UploadedFileResponse` gets `row_chunks: int | None = None`, commented as CSV/XLS/XLSX only (spec 08 §3.1).
- **FR-7.2** `_summary` sets it for tabular files (including `0`) and leaves it `None` otherwise.

### FR-8: Logging (api-design.md §8, NFR-1)

- `INFO`: table plan per file (sheets, chunks, tokens), each embedding call (existing), row chunks stored (document id, count), batch summary.
- `WARNING`: table with no rows to chunk, row too large, row-chunk or token limit exceeded (counts only).
- `ERROR`: Chroma failures and clean-up failures (type name only).
- Never logged: cell values, column names, chunk text, embeddings, the key.

### FR-9: Startup (`src/main.py`)

- **FR-9.1** Change the missing-key warning to `"OPENAI_API_KEY is not set: PDF, CSV, XLS and XLSX uploads will fail"`. The app still starts; signup, login and TXT uploads keep working.
- **FR-9.2** No other startup change: Chroma is already connected and the tokenizer already warmed (spec 07 FR-9). `row_chunks` is created lazily by `get_collection`.
- **FR-9.3** Update `CLAUDE.md`: the `OPENAI_API_KEY` comment becomes "required for PDF, CSV, XLS and XLSX uploads (embeddings)", and the `ChromaDBConnection` invariant mentions that row chunks are lost on restart too.

### FR-10: Test Isolation & Existing Tests

- **FR-10.1** `tests/chunking_fakes.FakeEmbeddingClient.embed` accepts `token_counts=None, max_batch_tokens=None` and records them, so tests can assert the budget was passed.
- **FR-10.2** `tests/e2e/test_upload_api.py` (and any other test that posts CSV/XLS/XLSX through the real stack) patches `FakeEmbeddingClient` into `upload_api._service._chunking._embedder` and connects/resets `ChromaDBConnection` per test, as `tests/e2e/test_chunking_api.py` does. Prefer one shared fixture in `tests/e2e/conftest.py`.
- **FR-10.3** Update `tests/e2e/test_chunking_api.py`:
  - `test_non_pdf_uploads_unchanged` → TXT only is unchanged; CSV/XLS/XLSX are covered by the new tests.
  - `test_missing_key_fails_pdf_but_not_csv` → PDF and a CSV with data both `500`; TXT and a header-only CSV `200`.
  - `test_two_pdfs_and_a_csv` → also asserts the CSV's `row_chunks`.
- **FR-10.4** `tests/unit/test_upload_service.py` fixture also sets `svc._chunking._row_vectors = MagicMock()`.
- **FR-10.5** No test calls OpenAI (spec 07 FR-11).

---

## 5. Non-Functional Requirements

### NFR-1: Security & Privacy
- Cell values, column names and chunk text are never logged, never returned in the response and never put in error messages.
- Every row chunk carries `user_id`. The chatbot story **must** filter Chroma with `where={"user_id": ...}`.
- Spreadsheet content is now sent to OpenAI as well as PDF text. The README note from spec 07 Open Question 6 must cover CSV/XLS/XLSX too.
- Formula injection is not a risk here: values are embedded and stored as plain text, never written back to a spreadsheet.

### NFR-2: Performance
- Planning 10,000 rows (the request limit) takes under 1 s locally: one string build and one `count_tokens` per chunk.
- At the limits (250k tokens) embedding takes 1–3 OpenAI calls, typically 5–20 s, inside the 60 s frontend timeout.
- Extra peak memory: chunk texts (about the size of the tabular text) plus one float32 vector per chunk (≤ 1000 × 6 KB ≈ 6 MB).

### NFR-3: Reliability
- An OpenAI outage gives `503` and stores nothing; a Chroma or MongoDB failure gives `500` and removes the batch from all stores (spec 07 FR-4.4, extended by FR-4.5).
- **Known limit:** `row_chunks` is in memory. After a restart the `documents` rows remain but are not searchable until re-uploaded (same as spec 07 NFR-3).

---

## 6. Acceptance Criteria

| ID | Given | When | Then |
|---|---|---|---|
| AC-1 | Valid token; embeddings faked | POST a CSV with a header and 25 data rows | `200`, `row_chunks: 3`. Chroma `row_chunks` has 3 rows for this `document_id` with `row_count` 10, 10, 5 and row ranges 1-10, 11-20, 21-25 (**story AC 3**). |
| AC-2 | As AC-1 | Read the stored chunk texts | Each starts with `File: <name> \| Rows a-b`, then one `Row n: Col: value \| …` line per row, using the CSV's header names (**story AC 2**). |
| AC-3 | Valid token | POST an XLSX with two sheets of 12 and 3 rows | `row_chunks: 3` (10 + 2 from sheet 1, 3 from sheet 2). No chunk mixes sheets. Headers include `Sheet: <name>`; `sheet_index` is 0, 0, 1. |
| AC-4 | Valid token | POST an XLS with 10 rows | `row_chunks: 1`. Same text format as XLSX (**story AC 1**). |
| AC-5 | Row with empty cells, a multi-line cell, a `True` cell and `120.0` | Read its line | Empty cells are absent; the multi-line value is on one line; `true` and `120` appear. |
| AC-6 | Ragged CSV row with more values than columns | Read its line | The extra value has the key `column_<n>`. |
| AC-7 | CSV with empty rows between data rows | Upload | Empty rows are not in any chunk and do not count toward the 10; `rows` in the response is unchanged from spec 06. |
| AC-8 | Fake embedding client | Inspect it after AC-1 | Called once, with every chunk text exactly once in order; each stored embedding equals `fake_vector(text)` (**story AC 4**). |
| AC-9 | As AC-1 | Inspect Chroma metadata | Every key of FR-6.4 is present, none is `None`, `user_id` is the caller, `embedding_model` is the configured model (**story AC 6**). |
| AC-10 | `.env` with a real `OPENAI_API_KEY` | Start the backend and upload a CSV (manual / live test) | Embeddings are created with the key from `.env`; the key is not in `logs/app.log` (**story AC 5**). |
| AC-11 | `OPENAI_API_KEY` unset | POST a CSV with data; POST a header-only CSV; POST a TXT | `500` and nothing stored; `200` with `row_chunks: 0`; `200`. Startup logged the FR-9.1 warning. |
| AC-12 | Fake raises `EmbeddingUnavailableError` | POST a CSV | `503`; `documents` and `row_chunks` empty. |
| AC-13 | `RowChunkVectorRepository.add` patched to raise | POST a PDF + a CSV | `500`; nothing from the batch in `documents`, `parent_chunks`, `child_chunks` or `row_chunks`. |
| AC-14 | `MAX_ROW_CHUNKS_PER_REQUEST` patched to 2 | POST a CSV with 25 rows | `413`; OpenAI not called; nothing stored. |
| AC-15 | `MAX_EMBEDDING_TOKENS_PER_REQUEST` patched low | POST a PDF + a CSV whose sum is over it | `413`; OpenAI not called. |
| AC-16 | `MAX_ROW_CHUNK_TOKENS` patched so 10 rows don't fit but 4 do | POST a CSV with 10 rows | `200`; the rows are split into groups that each fit; every row appears in exactly one chunk. |
| AC-17 | A single row over `MAX_ROW_CHUNK_TOKENS` | POST the CSV | `413`; nothing stored; the cell value is not in the log or response. |
| AC-18 | Valid token | POST 1 PDF + 1 CSV + 1 XLSX + 1 TXT | `200`. PDF has `parent_chunks`/`child_chunks`, CSV and XLSX have `row_chunks`, TXT has none. One embedding call holds PDF children and row chunks. Each row chunk's `document_id` is its own file's id. |
| AC-19 | Fake records `max_batch_tokens` | Any tabular upload | `embed` was called with `token_counts` and `max_batch_tokens=EMBEDDING_BATCH_MAX_TOKENS`. |
| AC-20 | Any request | Inspect `logs/app.log` and the response | No cell value, column name, chunk text, embedding or key appears. |
| AC-21 | Existing suites | Run `pytest` | All signup, login, upload, PDF-chunking and frontend tests pass after the FR-10 updates. |
| AC-22 | Frontend and backend running, real key | Upload an XLSX from `/upload` | Redirect to `/chatbot`; Chroma `row_chunks` holds the file's chunks. |

---

## 7. Testing

Follow api-design.md §11. No test calls OpenAI.

**Unit — `tests/unit/test_row_chunker.py`** (new, pure):
- `format_value` for `None`, blank, `True/False`, `120.0`, `0.5`, ints, ISO date strings, whitespace collapse.
- `format_row`: column order, empty cells skipped, all-empty → `None`, ragged extra values → `column_<n>`, short rows.
- `group_rows`: 0, 1, 10, 11, 25 rows; empty rows skipped; correct `row_start` / `row_end` / `row_count`; no columns → `[]`.
- `chunk_header` for CSV (no sheet) and XLSX (with sheet).

**Unit — `tests/unit/test_chunking_service.py`** (extend; repositories mocked, `FakeEmbeddingClient`):
- `plan_table`: chunks per sheet, order, token counts equal `count_tokens(text)`, oversized-group re-pack (FR-3.6), single oversized row → `413`.
- `check_limit`: each of the three limits → `413`; PDF-only plans behave as before.
- `embed`: mixed PDF + table plans in one call, vectors land on the right objects, `token_counts` / `max_batch_tokens` passed.
- `store_table`: ids `"{document_id}:{i}"`, every FR-6.4 key present and not `None`, returns `ChunkCounts(rows=n)`; Chroma error → `500`; empty plan doesn't call Chroma; unembedded chunk → `500`.
- `delete_batch`: all three deletes attempted even when one raises.

**Unit — `tests/unit/test_embeddings.py`** (extend): token-aware batching splits at the budget and at `batch_size`; a single over-budget text is still sent alone; mismatched `token_counts` → `EmbeddingError`; old call style unchanged.

**Unit — `tests/unit/test_upload_service.py`** (extend): CSV/XLS/XLSX call `plan_table` and `store_table`; TXT calls neither; order plan → check → embed → insert documents → store; `store_table` failure runs clean-up and returns the original status; `row_chunks` only on tabular entries.

**Unit — `tests/unit/test_chunking_repository.py`** (extend): `RowChunkVectorRepository` against a real `EphemeralClient`: add in slices, `get_by_document_id`, `delete_by_batch_id`, `count`; collections `child_chunks` and `row_chunks` are independent.

**Unit — `tests/unit/test_upload_schemas.py`** (extend): `row_chunks` optional and excluded when `None`.

**E2E — `tests/e2e/test_row_chunking_api.py`** (new; `TestClient`, real test MongoDB, real in-memory Chroma, `FakeEmbeddingClient`): AC-1 to AC-9 and AC-11 to AC-20. Build files with `tests/upload_samples.py` helpers (`csv_bytes`, `xlsx_bytes`, `xls_bytes`), extended to take row data.

**Regression:** FR-10 updates; then every existing test passes. TXT uploads give byte-for-byte the same response as before; PDF responses are unchanged.

---

## 8. Out of Scope

- Retrieval: querying `row_chunks`, merging results with `child_chunks`, chatbot prompts.
- Chunking TXT uploads.
- Storing row chunks in MongoDB, a persistent vector store, rebuilding Chroma after a restart.
- Structured querying of tables (filters, sums, SQL over the sheets) — embeddings only.
- Type inference, header detection beyond spec 06's "first non-empty row", merged cells, multi-row headers.
- Changing extraction, the `documents` shape or any spec 06 limit.

---

## 9. Open Questions

1. **One Chroma collection or two?** This spec uses a separate `row_chunks` collection, because PDF children always have a `parent_id` and row chunks don't. The alternative is one shared collection with a `chunk_type` metadata key, so the chatbot runs a single query. Both use the same model and cosine distance, so results from two collections can be merged by distance. Recommendation: two collections.
2. **Row line format:** `Row n: Col: value | Col: value` keeps a 10-row chunk compact. One `Col: value` per line is easier to read but roughly doubles the tokens. Should empty cells be left out (this spec) or shown as `Col: (empty)`?
3. **Limits:** 1,000 row chunks (10,000 rows) and 250k embedding tokens per request are set to fit the 60 s frontend timeout. Larger files return `413`. Should the limits and `UPLOAD_TIMEOUT` go up, or should large files be truncated to the first N rows with a warning instead of rejected?
4. **Row numbers:** `Row n` is the *n*-th data row after the header, not the row number a user sees in Excel (header row and skipped leading rows aren't counted). Getting the real sheet row number needs `_build_sheet` to keep the original offset. Worth changing spec 06's `SheetData` for that?
5. **Oversized rows:** a single row over ~8,000 tokens rejects the whole upload. Alternative: truncate that row's chunk to the limit and log a warning. Which is preferred?
6. **"Every 10 rows" across sheets:** this spec restarts the count at each sheet, so a workbook of many small sheets gives many small chunks. Confirm that chunks should never mix sheets.
