# Feature Spec 06: Upload API — Base64 Decoding & Content Extraction (Backend)

| Field | Value |
|---|---|
| Feature | Receive Base64-encoded files, decode them one at a time, extract their content (PDF text, CSV/XLS/XLSX data) and store it for later processing |
| Endpoint | `POST /api/upload` |
| Stack | FastAPI (`src/`), MongoDB (pymongo), PyMuPDF, openpyxl, xlrd, stdlib `csv`/`base64` |
| Rules | [.claude/rules/api-design.md](../rules/api-design.md), [CLAUDE.md](../../CLAUDE.md) |
| Consumer | Upload page: [05-upload-page-ui.md](05-upload-page-ui.md), client in [frontend/services/upload_api.py](../../frontend/services/upload_api.py) |
| Related | [04-login-api.md](04-login-api.md) (issues the JWT this endpoint checks) |
| Status | Draft |

---

## 1. User Story

> As a **logged-in user**, I want **the files I upload to be decoded and their contents extracted**, so that **the content is ready for further processing (the `/chatbot` page)**.

**Description (from the story):** Build `POST /api/upload`. It accepts a list of Base64-encoded files and processes them one at a time. Each Base64 string is decoded to binary. PDF text is extracted with PyMuPDF. CSV, XLS and XLSX data is extracted with a suitable parser.

### 1.1 Acceptance Criteria as Written

1. Create a POST `/api/upload` endpoint.
2. Accept a list of Base64-encoded files in the request body.
3. Process one file at a time from the list.
4. Convert each Base64 string into binary format.
5. Extract text from PDF files using PyMuPDF.
6. Extract data from CSV, XLS and XLSX files.
7. Return an appropriate success or error response for the upload request.

### 1.2 Analysis of the Story

| Story element | Implication | Decision |
|---|---|---|
| "a list of Base64-encoded files" | A bare list of strings has no file name or type, so the server can't tell a PDF from a CSV. The upload page already sends objects with `filename`, `content_type`, `size` and `content`. | Accept the request body the frontend already sends (§3.1). The file type comes from the **file name extension** and is then checked against the file's first bytes (magic bytes). |
| "Process one file at a time" | Files are handled **one after another**, not in parallel. Only one decoded binary is held in memory at a time. | FR-4.2: decode, then check, then extract, then release the binary, then move to the next file. |
| "Convert Base64 into binary" | The frontend sends standard, padded Base64 with no `data:` prefix and no line breaks. | Decode strictly (`validate=True`). The decoded length must equal `size` (FR-5). |
| "PDF … PyMuPDF" | The package is `pymupdf` (import `pymupdf`; the old name is `fitz`). | Text is extracted page by page with `page.get_text("text")` (FR-6.1). |
| "CSV, XLS, XLSX … appropriate parser" | `.xlsx` is OOXML (zip) and `.xls` is the older BIFF format; they need different libraries. | CSV uses stdlib `csv`, XLSX uses `openpyxl`, XLS uses `xlrd` 2.x. pandas is not added (see Open Question 3). |
| **CSV vs. TXT mismatch** | The story lists PDF, CSV, XLS and XLSX. The upload page (spec 05) allows TXT, PDF, XLS and XLSX and **rejects CSV**. | The backend accepts **all five** (`.pdf .csv .xls .xlsx .txt`). TXT costs almost nothing to support and the page already sends it. FR-9 adds `.csv` to the frontend allow-list. See Open Question 1. |
| "for further processing" | The `/chatbot` page needs the extracted content after the redirect. A 25 MB response body is not the right way to hand it over. | Extracted content is **stored in MongoDB** (`documents` collection) per user. The response returns ids and summaries, not the content (§3.2). See Open Question 2. |
| "appropriate success or error response" | The frontend picks its message **only from the status code** (spec 05 §2.1). | Status codes follow that mapping: `200`, `400`, `401`, `413`, `415`, `422`, `500` (§3.3). |
| Not in the story: authentication | The upload page sends `Authorization: Bearer <token>` and handles `401`. Stored documents need an owner. | The endpoint **requires a valid JWT** (FR-3). It is the first protected endpoint, so it adds a shared dependency. |
| Not in the story: partial failure | If file 3 of 5 is corrupt, what happens? The frontend redirects on any `2xx`, so a partial success would silently lose files. | **All or nothing:** if any file fails, nothing is stored and the request returns an error (FR-4.4). |

---

## 2. Current State & Dependencies

| Item | Status | Action |
|---|---|---|
| `src/main.py` | Has the global `AppException` handler (with `headers` support) and the signup/login routers | Register `upload_router`. |
| `src/utils/auth.py` | `decode_access_token(token)` exists (raises `jose.JWTError`) | Reuse it. No change. |
| `src/utils/exception.py` | `AppException(message, status_code, headers)` | Reuse it. No change. |
| `src/db/mongo_connection.py` | Collections index lists `users` | Add `documents` to the index comment (api-design.md §9). |
| `frontend/services/upload_api.py` | Built. Sends the §3.1 body with a Bearer token, 60 s timeout, and maps status codes to fixed messages. | No change. The contract in §3 matches it. |
| `frontend/services/upload_files.py` | Built. Allows `.txt .pdf .xls .xlsx`; limits 10 MB per file, 25 MB total, 10 files. | Add `.csv` (FR-9). The limits are mirrored on the backend (FR-2.3). |
| `pyproject.toml` | No PDF or spreadsheet libraries | `uv add pymupdf openpyxl xlrd` (FR-10). |
| `/chatbot` page | Not built | It will read from `documents`. Out of scope. |

---

## 3. API Contract

### 3.1 Request

```
POST /api/upload
Content-Type: application/json
Authorization: Bearer <access_token>

{
  "files": [
    {
      "filename": "report.pdf",
      "content_type": "application/pdf",
      "size": 48213,
      "content": "<base64: standard alphabet, padded, no data: prefix, no line breaks>"
    }
  ]
}
```

| Field | Type | Rules |
|---|---|---|
| `files` | array | 1 to 10 items (`MAX_FILES`). |
| `files[].filename` | string | Trimmed. 1 to 255 characters. Must not contain `/`, `\` or control characters. Must have an extension (checked in the service, §3.3). |
| `files[].content_type` | string | Optional. 0 to 100 characters. **Informational only:** it is never used to choose the parser. A mismatch with the extension is logged at `WARNING`, not rejected. |
| `files[].size` | integer | Original size in bytes. `1` to `MAX_FILE_SIZE_BYTES` (10 MB). |
| `files[].content` | string | 1 to `ceil(MAX_FILE_SIZE_BYTES / 3) * 4` characters (13,981,016). That is the Base64 length of a 10 MB file. |

- Extra fields are rejected (`extra="forbid"`) at both levels.
- The file name is used for display, logging and type detection only. It is **never** used as a path on disk; nothing is written to disk.

### 3.2 Success Response — `200 OK`

```json
{
  "success": true,
  "message": "3 files uploaded",
  "files": [
    { "id": "665f…", "filename": "report.pdf",  "file_type": "pdf",  "size": 48213,  "pages": 4,    "characters": 9120 },
    { "id": "665f…", "filename": "sales.xlsx",  "file_type": "xlsx", "size": 20511,  "sheets": 2,   "rows": 310, "characters": 15022 },
    { "id": "665f…", "filename": "leads.csv",   "file_type": "csv",  "size": 3120,   "rows": 54,    "characters": 3088 }
  ]
}
```

| Field | Notes |
|---|---|
| `message` | `"1 file uploaded"` or `"N files uploaded"`. |
| `files` | Same order as the request. |
| `files[].id` | String form of the stored document's `_id`. |
| `files[].file_type` | `pdf`, `csv`, `xls`, `xlsx` or `txt`, taken from the extension. |
| `pages` | PDF only. |
| `sheets` | XLS/XLSX only. |
| `rows` | CSV/XLS/XLSX: data rows, not counting header rows. |
| `characters` | Length of the extracted plain-text form (FR-6.6). `0` means no text was found (e.g. a scanned PDF). |

- The response **never** contains the Base64 content, the extracted content, `_id`, `user_id` or internal fields.
- The frontend reads only the status code. The body exists for API clients and for the `/chatbot` story.

### 3.3 Error Responses

All service errors use the global shape `{ "success": false, "error": "<msg>", "message": "<msg>" }`.

| Status | Cause | Source | Message |
|---|---|---|---|
| `401` | Missing `Authorization` header, not `Bearer`, bad signature, expired token, or no `sub` claim | Auth dependency → `AppException` (with `WWW-Authenticate: Bearer`) | `"Authentication required."` |
| `400` | Base64 is invalid; decoded length is not `size`; the content does not match the extension (magic bytes); the file is corrupt or can't be parsed; the PDF is password-protected; CSV/TXT text is not valid UTF-8 or cp1252 or contains NUL bytes; duplicate file name in one request | Service → `AppException` | `"\"<filename>\" could not be processed: <reason>."` (reasons in FR-5 and FR-6) |
| `413` | `Content-Length` over `MAX_REQUEST_BYTES`; total decoded size over 25 MB; extraction over its limits (FR-6.7); stored document too large for MongoDB | Size guard / service → `AppException` | `"The uploaded files are too large to process."` |
| `411` | Request has no `Content-Length` (chunked body) | Size guard → `AppException` | `"Content-Length header is required."` |
| `415` | Extension is not one of `.pdf .csv .xls .xlsx .txt`, or there is no extension | Service → `AppException` | `"\"<filename>\" is not a supported file type. Allowed: PDF, CSV, XLS, XLSX, TXT."` |
| `422` | Body fails schema validation (missing field, empty list, more than 10 files, `size` out of range, extra field, wrong type) | FastAPI / Pydantic | FastAPI default `{ "detail": [...] }` |
| `500` | Database failure, or an unexpected parser crash | Service → `AppException` | `"Something went wrong. Please try again later."` |

- File names in messages are shortened to 80 characters with `…`. Messages never contain file content, Base64, parser tracebacks or library error text.
- The frontend never shows these messages (spec 05 §2.1). They are for logs and API clients.

---

## 4. Functional Requirements

### FR-1: Files & Naming (api-design.md §2)

| Layer | File | Name |
|---|---|---|
| Schemas | `src/schemas/upload.py` | `UploadFileRequest`, `UploadRequest`, `UploadedFileResponse`, `UploadResponse` |
| Repository | `src/repository/upload.py` | `UploadRepository` (collection `documents`) |
| Service | `src/services/upload.py` | `UploadService` |
| Router | `src/api/upload.py` | `upload_router` |
| Extraction | `src/utils/file_extractors.py` | Pure functions, no DB and no HTTP (FR-6) |
| Auth dependency | `src/api/dependencies.py` | `get_current_user_id`, `limit_request_size` (FR-3, FR-2.3) |

### FR-2: Router (`src/api/upload.py`)
- **FR-2.1** `upload_router = APIRouter(prefix="/api/upload", tags=["Upload"])`. Route path `""` so the URL is exactly `/api/upload` with no 307 redirect (same as login FR-2.2).
- **FR-2.2** `@upload_router.post("", response_model=UploadResponse, status_code=200, dependencies=[Depends(limit_request_size)])` on
  `async def upload(payload: UploadRequest, user_id: str = Depends(get_current_user_id))`.
  It returns `await run_in_threadpool(_service.upload_files, payload, user_id)`, because decoding, parsing and pymongo all block. No try/except and no business logic. `_service = UploadService()` is created at module level.
- **FR-2.3** **Request size guard** `limit_request_size(request: Request)` in `src/api/dependencies.py`. It runs before the body is parsed:
  - No `Content-Length` → `AppException("Content-Length header is required.", 411)`.
  - `Content-Length` > `MAX_REQUEST_BYTES` → `AppException(MSG_TOO_LARGE, 413)`.
  - `MAX_REQUEST_BYTES = ceil(MAX_TOTAL_SIZE_BYTES / 3) * 4 + 64 * 1024` (Base64 of 25 MB plus room for JSON and names, about 33.4 MB). It is defined next to the other limits in `src/services/upload.py`.
  - This stops a huge body from being read into memory and parsed by Pydantic. The frontend's `requests` call always sends `Content-Length` (its `ProgressBody` has `__len__`).
- **FR-2.4** `src/main.py` registers the router with `app.include_router(upload_router)`.

### FR-3: Authentication (`src/api/dependencies.py`)
- **FR-3.1** `get_current_user_id(credentials = Depends(HTTPBearer(auto_error=False))) -> str`:
  - Credentials missing or scheme not `bearer` → `AppException(MSG_AUTH_REQUIRED, 401, headers={"WWW-Authenticate": "Bearer"})`.
  - Calls `AuthUtils.decode_access_token(token)`. A `JWTError` (bad signature, expired, malformed) → the same 401.
  - Claims without a non-empty string `sub` → the same 401.
  - Returns `sub` (the user id).
- **FR-3.2** `auto_error=False` is required. FastAPI's own `HTTPBearer` error is a 403 with `{"detail": ...}`, which breaks the global error shape and the frontend's `401` handling.
- **FR-3.3** The dependency does not query the `users` collection (the token is the proof). Checking that the user still exists is out of scope (§8).
- **FR-3.4** The token is never logged. Log `logger.warning("Upload rejected: invalid token: %s", type(e).__name__)` only.
- **FR-3.5** This dependency is generic. Future protected endpoints reuse it.

### FR-4: Service (`src/services/upload.py`)

`UploadService.upload_files(payload: UploadRequest, user_id: str) -> dict`:

- **FR-4.1** **Batch checks before any decoding:**
  1. Every file name has an allowed extension (lower-cased last extension, same rule as the frontend's `extension_of`). The first failure → `415`.
  2. No two files share a name (case-sensitive, same rule as the frontend) → `400`.
  3. `sum(f.size)` ≤ `MAX_TOTAL_SIZE_BYTES` (25 MB) → otherwise `413`.
- **FR-4.2** **Sequential processing (story AC 3):** loop `for item in payload.files:` in order. For each file:
  1. Decode Base64 (FR-5) into `data: bytes`.
  2. Check magic bytes against the extension (FR-5.4).
  3. Extract with the extractor for the extension (FR-6), which returns an `ExtractionResult`.
  4. Compute `sha256` of `data`, then `del data` before the next file, so only one decoded binary is in memory at a time.
  5. Log `logger.info("Processed file %d/%d: type=%s size=%d characters=%d", ...)`. Log the name only at `INFO`, never the content.
- **FR-4.3** Extraction runs in the same worker thread as the loop. No thread pool or `asyncio.gather` over files.
- **FR-4.4** **All or nothing:** if any file fails in FR-4.2, raise its `AppException` straight away. Nothing has been stored yet, so nothing needs to be undone.
- **FR-4.5** After every file succeeds, build one document per file (FR-7.3) with a shared `batch_id` (a new `ObjectId` string) and call `self._repo.insert_many(documents)`.
  - `PyMongoError` → `logger.error` (type name only), then a best-effort `self._repo.delete_by_batch_id(batch_id)` to remove any partial insert, then `AppException(MSG_SERVER_ERROR, 500)`.
  - `pymongo.errors.DocumentTooLarge` → the same clean-up, then `AppException(MSG_TOO_LARGE, 413)`.
- **FR-4.6** Return `{"success": True, "message": ..., "files": [...]}` in request order (§3.2).
- **FR-4.7** **Error wrapping:** extractors raise `ExtractionError(reason)` (a plain `ValueError` subclass inside `file_extractors.py`, not a new HTTP exception type) for expected problems. The service turns it into `AppException(f'"{name}" could not be processed: {reason}.', 400)`. Any **other** exception from a parser is logged with its type name and becomes `AppException(MSG_SERVER_ERROR, 500)`. The service never catches and re-wraps an `AppException` (api-design.md §7).
- **FR-4.8** The service is synchronous and creates `self._repo = UploadRepository()` in `__init__`.
- **FR-4.9** Constants at module level: `MAX_FILES = 10`, `MAX_FILE_SIZE_BYTES = 10 MB`, `MAX_TOTAL_SIZE_BYTES = 25 MB`, `MAX_REQUEST_BYTES` (FR-2.3), `ALLOWED_EXTENSIONS = {".pdf", ".csv", ".xls", ".xlsx", ".txt"}`, `MSG_TOO_LARGE`, `MSG_AUTH_REQUIRED`. `MSG_SERVER_ERROR` is imported from where signup/login keep it, not defined again. The limits must match `frontend/services/upload_files.py` (a test checks this, §7).

### FR-5: Base64 → Binary (story AC 4)
- **FR-5.1** `decode_base64(content: str) -> bytes` uses `base64.b64decode(content, validate=True)`. `binascii.Error` or `ValueError` → `ExtractionError("invalid Base64 content")`.
- **FR-5.2** A `data:...;base64,` prefix, whitespace or the URL-safe alphabet are **rejected** (strict contract, §3.1).
- **FR-5.3** `len(data) != item.size` → `ExtractionError("decoded size does not match the declared size")`. `len(data) == 0` → `ExtractionError("file is empty")`.
- **FR-5.4** **Magic-byte check** (the extension alone is not trusted):

  | Extension | Required start of the decoded bytes |
  |---|---|
  | `.pdf` | `%PDF-` within the first 1024 bytes |
  | `.xlsx` | `PK\x03\x04` (zip) |
  | `.xls` | `D0 CF 11 E0 A1 B1 1A E1` (OLE2) |
  | `.csv`, `.txt` | No signature. Must contain no NUL byte and must decode as text (FR-6.4). |

  A mismatch → `ExtractionError("content does not match the .<ext> file type")`.

### FR-6: Content Extraction (`src/utils/file_extractors.py`, story AC 5 and AC 6)

Each extractor is a pure function `extract_<type>(data: bytes) -> ExtractionResult`. `ExtractionResult` is a frozen dataclass with `file_type`, `text: str`, `pages: list[str] | None`, `sheets: list[SheetData] | None`, `page_count`, `sheet_count`, `row_count`. `SheetData` has `name: str`, `columns: list[str]`, `rows: list[list[CellValue]]`, where `CellValue = str | int | float | bool | None`. A dispatcher `extract(extension, data)` picks the extractor.

- **FR-6.1** **PDF (PyMuPDF):**
  - `with pymupdf.open(stream=data, filetype="pdf") as doc:`. A `pymupdf.FileDataError` or `RuntimeError` on open → `ExtractionError("the PDF is corrupt or unreadable")`.
  - `doc.needs_pass` → `ExtractionError("the PDF is password-protected")`.
  - `doc.page_count > MAX_PDF_PAGES` (500) → `413` (FR-6.7).
  - `pages = [page.get_text("text") for page in doc]`, in page order. `text = "\n\n".join(pages)`.
  - A PDF with no extractable text (e.g. scanned) is **accepted** with `characters = 0`, and the service logs a `WARNING`. OCR is out of scope (§8, Open Question 4).
- **FR-6.2** **XLSX (openpyxl):**
  - `openpyxl.load_workbook(BytesIO(data), read_only=True, data_only=True)`. `data_only=True` returns the **cached values** of formulas, not the formulas. `InvalidFileException`, `zipfile.BadZipFile`, `KeyError` → `ExtractionError("the spreadsheet is corrupt or unreadable")`.
  - Every worksheet in workbook order, hidden ones included. Chart sheets are skipped.
  - In each sheet, the first non-empty row becomes `columns`. Empty or `None` headers become `column_<n>`; duplicates get `_2`, `_3`. Trailing fully empty rows and columns are dropped.
  - The workbook is closed in `finally` (read-only mode keeps the zip open).
- **FR-6.3** **XLS (xlrd 2.x):**
  - `xlrd.open_workbook(file_contents=data, on_demand=True)`. `xlrd.XLRDError` or `CompoundDocError` → `ExtractionError("the spreadsheet is corrupt or unreadable")`. Call `release_resources()` in `finally`.
  - Same header and empty-row rules as XLSX. Date cells (`XL_CELL_DATE`) become ISO strings with `xlrd.xldate_as_datetime(value, book.datemode)`. Error cells become `None`. Booleans become `bool`.
- **FR-6.4** **CSV (stdlib `csv`):**
  - Decode the text: try `utf-8-sig` (removes the Excel BOM) first, then `cp1252`. If neither works → `ExtractionError("the file is not valid text")`. A NUL byte → the same error.
  - Detect the delimiter with `csv.Sniffer().sniff(sample, delimiters=",;\t|")` on the first 64 KB. If detection fails, use `,`.
  - Parse with `csv.reader(io.StringIO(text), dialect)`. `csv.Error` (e.g. a field over `csv.field_size_limit`) → `ExtractionError("the CSV is malformed")`.
  - First row → `columns` (same rules as FR-6.2). Values stay **strings**; no type guessing. Rows with a different number of fields from the header are kept as they are.
  - Result: one `SheetData` named after the file stem; `sheet_count = 1`.
- **FR-6.5** **TXT:** same text decoding as FR-6.4. `text` is the decoded string with line endings normalised to `\n`.
- **FR-6.6** **Plain-text form (`text`) for tabular files:** for each sheet, `"## <sheet name>\n"`, then the header and each row joined with `\t`, rows joined with `\n`. `None` becomes an empty string. This one representation is what `characters` counts and what the chatbot story will read.
- **FR-6.7** **Extraction limits** (they guard against zip bombs and very large outputs). Going over any of them → `ExtractionLimitError`, which the service maps to `413`:
  - `MAX_PDF_PAGES = 500`
  - `MAX_CELLS = 1_000_000` per file (XLS, XLSX, CSV), counted while iterating so the loop stops early instead of loading everything first.
  - `MAX_EXTRACTED_CHARS = 5_000_000` per file (keeps each MongoDB document well under the 16 MB limit).
- **FR-6.8** Extractors never write to disk, never log content, and never put library error text in `ExtractionError` messages.

### FR-7: Repository (`src/repository/upload.py`)
- **FR-7.1** `_collection` is a `@property` returning `MongoDBConnection.get_collection("documents")`.
- **FR-7.2** Methods, each with `logger.info` on entry (counts and ids only, never content):
  - `insert_many(documents: list[dict]) -> list[str]` uses `insert_many(documents, ordered=True)` and returns the ids as strings.
  - `delete_by_batch_id(batch_id: str) -> int` uses `delete_many({"batch_id": batch_id})`.
  - `ensure_indexes()` creates an index on `{"user_id": 1, "created_at": -1}` (for the chatbot's "my documents" query) and one on `{"batch_id": 1}`. It is called from the `lifespan` in `src/main.py` next to `SignupRepository().ensure_indexes()`, with the same `PyMongoError` handling.
- **FR-7.3** Document shape in `documents`:

  ```python
  {
    "user_id": "<sub from JWT>",
    "batch_id": "<ObjectId str>",
    "filename": "report.pdf",
    "file_type": "pdf",
    "content_type": "application/pdf",   # as sent, informational
    "size": 48213,
    "sha256": "<hex>",
    "text": "<plain-text form, FR-6.6>",
    "pages": ["<page 1 text>", ...],     # PDF only
    "sheets": [{"name": ..., "columns": [...], "rows": [[...], ...]}],   # CSV/XLS/XLSX only
    "page_count": 4, "sheet_count": None, "row_count": None, "characters": 9120,
    "created_at": datetime.now(UTC),
  }
  ```
  The **original binary is not stored** (Open Question 2).
- **FR-7.4** Add `documents - uploaded files and their extracted content (upload)` to the collections index comment in `src/db/mongo_connection.py`.

### FR-8: Schemas (`src/schemas/upload.py`)
- **FR-8.1** `UploadFileRequest`: `filename` (strip validator, `min_length=1`, `max_length=255`, plus a `@field_validator` that rejects `/`, `\` and control characters), `content_type: str = Field(default="", max_length=100)`, `size: int = Field(ge=1, le=MAX_FILE_SIZE_BYTES)`, `content: str = Field(min_length=1, max_length=MAX_BASE64_LENGTH)`. `model_config = ConfigDict(extra="forbid")`.
- **FR-8.2** `UploadRequest`: `files: list[UploadFileRequest] = Field(min_length=1, max_length=MAX_FILES)`, with `extra="forbid"`.
- **FR-8.3** `UploadedFileResponse`: `id`, `filename`, `file_type`, `size`, `characters`, and optional `pages`, `sheets`, `rows` (`int | None = None`). The router uses `response_model_exclude_none=True` so PDF entries have no `rows` and so on.
- **FR-8.4** `UploadResponse`: `success: bool`, `message: str`, `files: list[UploadedFileResponse]`.
- **FR-8.5** `UploadFileRequest.__repr__` must not include `content`. Use `Field(repr=False)` so Base64 never appears in tracebacks or validation logs.

### FR-9: Frontend Alignment (story requires CSV)
- **FR-9.1** In `frontend/services/upload_files.py`, add `'.csv': 'text/csv'` to `ALLOWED_TYPES` and `'.csv': 'table_chart'` to `FILE_ICONS`.
- **FR-9.2** Update the user-facing text that lists types: `unsupported_type_message` becomes "Only TXT, PDF, CSV, XLS and XLSX files are allowed." Update the subtitle in `frontend/pages/upload.py` if it lists types.
- **FR-9.3** Update the existing frontend tests that assert the old list (`tests/unit/test_upload_files.py`, `tests/ui/test_upload_page.py`).
- **FR-9.4** No other frontend change. The request body, header and status-code mapping already match §3.

### FR-10: Dependencies
- **FR-10.1** `uv add pymupdf openpyxl xlrd`. Pin to current releases with `>=` as the project already does. Check that wheels exist for the project's Python (`pyproject.toml` says `>=3.14`, `CLAUDE.md` says 3.12; PyMuPDF ships `abi3` wheels).
- **FR-10.2** PyMuPDF is **AGPL-3.0** (or commercial). Record this in the README (Open Question 5).

---

## 5. Non-Functional Requirements

### NFR-1: Security
- **Authentication is required** (FR-3). Documents are always stored with the `user_id` from the token, never from the request body.
- **Untrusted input:** the file type is checked by extension **and** magic bytes. Parsers run on bytes in memory only; nothing is written to disk or executed. openpyxl does not run macros. `data_only=True` reads cached values and never evaluates formulas.
- **Resource limits:** request size guard (FR-2.3), Pydantic limits (FR-8), total decoded size (FR-4.1), and per-file extraction limits (FR-6.7) bound memory and CPU, including for zip bombs (XLSX) and very large PDFs.
- **Logging:** Base64, decoded bytes, extracted text and the token are **never** logged at any level. Log only counts, sizes, types, ids, status codes and exception type names. File names may be logged at `INFO`.
- **Error text:** messages never include library exception text, which could echo file content or internal paths.
- **CSV injection** (`=cmd|...` cells) is harmless here because nothing is exported back to a spreadsheet. If a future story exports data, it must escape it.

### NFR-2: Performance
- A 10 MB PDF of about 200 pages, or a 10 MB XLSX, is processed in under 5 s locally. The full 25 MB, 10-file request completes within the frontend's 60 s `UPLOAD_TIMEOUT`.
- All blocking work runs in the threadpool (FR-2.2). The event loop is never blocked.
- Peak memory per request is about the request body (≤ 33.4 MB) plus one decoded file (≤ 10 MB) plus the extracted results (bounded by FR-6.7).

### NFR-3: Reliability
- A corrupt file gives a clean `400`, never a `500` and never a traceback in the response.
- A parser bug or an unexpected exception gives a `500` with the generic message; the type name is logged.
- MongoDB being down gives a clean `500`. A failed insert leaves no documents from that batch (FR-4.5).

### NFR-4: Observability
- `INFO`: request received (file count, total size, extensions, user id), each file processed (FR-4.2), batch stored (batch id, count).
- `WARNING`: rejected upload (status and reason, no content), PDF without text, `content_type` that doesn't match the extension, invalid token (type name).
- `ERROR`: DB failure or an unexpected parser exception (type name only).

---

## 6. Acceptance Criteria

| ID | Given | When | Then |
|---|---|---|---|
| AC-1 | Valid token | POST one valid PDF (2 pages with known text) | `200`. `files[0]` has `file_type: "pdf"`, `pages: 2`, `characters > 0`. A `documents` record exists with this `user_id`, the page texts in order, and no Base64. |
| AC-2 | Valid token | POST a CSV with a header and 3 rows | `200`, `rows: 3`. The stored `sheets[0].columns` equals the header; values are strings. |
| AC-3 | Valid token | POST a 2-sheet XLSX with a formula cell and a date cell | `200`, `sheets: 2`. The formula cell stores its cached value; the date is an ISO string. |
| AC-4 | Valid token | POST a `.xls` file | `200`, with rows extracted. |
| AC-5 | Valid token | POST a CSV saved by Excel (UTF-8 BOM, `;` delimiter) | `200`. The first column name has no BOM and columns are split on `;`. |
| AC-6 | Valid token | POST PDF + CSV + XLSX + XLS + TXT together | `200`. Five entries in request order. Logs show them processed one after another (1/5 … 5/5). |
| AC-7 | — | POST without `Authorization`, with an expired token, or with a forged token | `401`, `WWW-Authenticate: Bearer`, global error shape. Nothing is stored. |
| AC-8 | Valid token | `content` is not valid Base64, or has a `data:` prefix | `400`. Nothing is stored. |
| AC-9 | Valid token | `size` does not match the decoded length | `400`. |
| AC-10 | Valid token | `notes.docx`, `image.png` or `README` (no extension) | `415`. |
| AC-11 | Valid token | A PNG renamed to `fake.pdf` | `400` (magic bytes). |
| AC-12 | Valid token | A password-protected PDF, or a truncated/corrupt XLSX | `400`, with a reason. No traceback in the body. |
| AC-13 | Valid token | Three files where the second is corrupt | `400`. **No** documents from the request are stored. |
| AC-14 | Valid token | `files: []`, 11 files, `size: 0`, or an extra field | `422`. |
| AC-15 | Valid token | `Content-Length` above `MAX_REQUEST_BYTES` | `413` before the body is parsed. |
| AC-16 | Valid token | Files whose declared sizes add up to more than 25 MB | `413`. |
| AC-17 | Valid token | An XLSX that expands to more than 1,000,000 cells | `413`, and memory stays bounded. |
| AC-18 | Valid token | A scanned PDF with no text layer | `200`, `characters: 0`, and a `WARNING` is logged. |
| AC-19 | Valid token | Two files with the same name | `400`. |
| AC-20 | MongoDB is down | POST a valid request | `500`, generic message. |
| AC-21 | Any request | Inspect `logs/app.log` | No Base64, file content, extracted text or token appears. |
| AC-22 | — | POST to `/api/upload` | No 307 redirect. |
| AC-23 | Frontend and backend running, logged in | Upload a PDF and a CSV from `/upload` | The user is redirected to `/chatbot`, and both documents are in `documents`. |

---

## 7. Testing

Follow api-design.md §11.

**Unit — `tests/unit/test_file_extractors.py`** (no DB). Build fixtures in the test where possible:
- PDF: create with `pymupdf.open()` + `page.insert_text(...)` + `doc.tobytes()`. Also an encrypted one (`tobytes(encryption=..., user_pw=...)`), one with no text, and truncated bytes.
- XLSX: build with `openpyxl.Workbook()` into `BytesIO`: two sheets, a formula with a cached value, a date, an empty header, duplicate headers, trailing empty rows.
- XLS: xlrd cannot write files, so check in a small fixture `tests/fixtures/sample.xls` (a few rows, one date cell).
- CSV/TXT: UTF-8, UTF-8 BOM, cp1252 (`café`), `;` and tab delimiters, ragged rows, NUL byte rejected.
- Limits: page, cell and character limits raise `ExtractionLimitError` (patch the constants to small values).
- Magic-byte mismatch for each type.

**Unit — `tests/unit/test_upload_service.py`** (`UploadRepository` is a `MagicMock`):
- Happy path for each type. Files are processed in order. `insert_many` is called once with `user_id`, a shared `batch_id`, and no Base64.
- Base64 invalid, size mismatch, empty → 400. Unsupported extension → 415. Duplicate name → 400. Total size → 413.
- A corrupt second file → 400 and `insert_many` is **not** called.
- An unexpected exception from an extractor (patched to raise `RuntimeError`) → 500.
- `PyMongoError` on insert → 500 and `delete_by_batch_id` is called. `DocumentTooLarge` → 413.
- Limits match `frontend/services/upload_files.py` (`MAX_FILES`, `MAX_FILE_SIZE_BYTES`, `MAX_TOTAL_SIZE_BYTES`).

**Unit — `tests/unit/test_upload_schemas.py`**: list size, `size` range, `content` max length, file name stripping and forbidden characters, `extra="forbid"`, `content` not in `repr()`.

**Unit — `tests/unit/test_api_dependencies.py`**: `get_current_user_id` with a missing, non-Bearer, expired, forged and `sub`-less token → 401 with the header; a valid token → `sub`. `limit_request_size` with no header → 411, over the limit → 413, under → passes.

**E2E — `tests/e2e/test_upload_api.py`** (`TestClient`, real test database, token from `POST /api/signup`; clean `documents` per test):
- AC-1 to AC-22 except AC-17 (covered by unit tests).
- The error body has both `error` and `message`.
- The stored document never contains `content` or Base64.

**Frontend — update for FR-9**: `.csv` accepted, and the new type list text appears in messages.

**Regression**: all existing signup, login and upload-page tests pass.

---

## 8. Out of Scope

- OCR for scanned PDFs or images inside PDFs.
- Storing the original file binary (GridFS or object storage).
- Chunking, embeddings or indexing of extracted text for the chatbot. That is the chatbot story.
- The `/chatbot` page, and listing or deleting stored documents.
- Other formats (`.docx`, `.pptx`, images, `.ods`, `.xlsm`/`.xlsb`).
- Virus or malware scanning.
- Checking that the token's user still exists, token revocation, rate limiting.
- `multipart/form-data` uploads, streaming, chunked or resumable uploads.
- Partial success (per-file status with some files stored).

---

## 9. Open Questions

1. **File types:** the story lists PDF, CSV, XLS and XLSX; the built upload page allows TXT, PDF, XLS and XLSX. This spec accepts all five on the backend and adds CSV to the frontend (FR-9). Should TXT be dropped instead? Recommendation: keep it, since it costs almost nothing.
2. **Storage:** this spec stores the extracted content (not the original binary) in `documents`, so the chatbot can use it. Alternatives: (a) return the extracted content in the response and store nothing, which makes responses very large and leaves the chatbot nothing to read; (b) also store the binary in GridFS. Recommendation: the current design.
3. **Parser choice:** stdlib `csv` + `openpyxl` + `xlrd` keeps dependencies small and memory bounded. pandas (`read_csv`/`read_excel`) is simpler to write but adds a large dependency and loads whole sheets into memory. Confirm there is no plan that needs pandas DataFrames.
4. **Scanned PDFs:** accept with `characters: 0` (current spec), or reject with `400` so the user knows the chatbot can't use the file? The frontend can't show the reason either way.
5. **PyMuPDF licence:** AGPL-3.0. Fine for a course or internal project; a commercial or closed deployment needs a licence or a different library (e.g. `pypdf`, MIT, with weaker extraction).
6. **All or nothing vs. partial success:** this spec rejects the whole batch if one file fails, because the frontend redirects on any `2xx`. Partial success would need a frontend change to show which files failed.
7. **Python version:** `pyproject.toml` requires `>=3.14`, `CLAUDE.md` says 3.12. Confirm the target so the library versions can be pinned correctly.
