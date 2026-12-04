# `POST /api/upload` — API Spec

Implementation reference for the upload endpoint. The feature spec it implements is
[.claude/specs/06-upload-api-file-conversion.md](../../.claude/specs/06-upload-api-file-conversion.md).
This file describes the endpoint **as built**, including where the build differs from the feature spec (§8).

| | |
|---|---|
| Router | [upload.py](upload.py) (`upload_router`, tag `Upload`) |
| Guards | [dependencies.py](dependencies.py): `get_current_user_id`, `limit_request_size`, `SizeLimitedRoute` |
| Schemas | [src/schemas/upload.py](../schemas/upload.py) |
| Service | [src/services/upload.py](../services/upload.py) (`UploadService`, all limits and messages) |
| Extraction | [src/utils/file_extractors.py](../utils/file_extractors.py) (pure functions) |
| Repository | [src/repository/upload.py](../repository/upload.py) (collection `documents`) |
| Client | [frontend/services/upload_api.py](../../frontend/services/upload_api.py) |

---

## 1. Request

```http
POST /api/upload
Content-Type: application/json
Content-Length: <required>
Authorization: Bearer <access_token from /api/signup or /api/login>

{
  "files": [
    {
      "filename": "report.pdf",
      "content_type": "application/pdf",
      "size": 48213,
      "content": "<standard Base64, padded, no data: prefix, no whitespace>"
    }
  ]
}
```

| Field | Rules | On failure |
|---|---|---|
| `files` | 1 to 10 items | 422 |
| `filename` | Trimmed; 1 to 255 chars; no `/`, `\` or control characters | 422 |
| | Extension (lower-cased) is one of `.pdf .csv .xls .xlsx .txt` | 415 |
| | Unique within the request (case-sensitive) | 400 |
| `content_type` | Optional, at most 100 chars. Logged if it doesn't match the extension; **never** used to pick a parser | 422 if too long |
| `size` | Original byte count, 1 to 10,485,760 (10 MB) | 422 |
| | Must equal the decoded length of `content` | 400 |
| `content` | 1 to 13,981,016 chars (Base64 of 10 MB); strict Base64 | 422 / 400 |
| Body | No extra fields at either level | 422 |
| Batch | Sum of `size` at most 26,214,400 (25 MB) | 413 |
| `Content-Length` | Required; at most 35,018,072 bytes (Base64 of 25 MB + 64 KB) | 411 / 413 |

## 2. Processing order

1. **Size guard**: `Content-Length` is checked **before the body is read** (411 or 413).
2. **Auth**: the Bearer token must be valid and carry a non-empty `sub` (401). The user is not looked up in `users`.
3. **Schema validation** (422).
4. **Batch checks**, before any decoding: extension (415), then duplicate names (400), then total size (413).
5. **Per file, one at a time, in request order**: strict Base64 decode, then size check, then magic bytes, then extraction, then SHA-256. The decoded bytes are released before the next file.
6. **All or nothing**: the first failure ends the request and nothing is stored.
7. **Store**: one `insert_many` with a shared `batch_id`. If the insert fails, any partial insert is deleted by `batch_id`.

## 3. File type checks and extraction

| Type | Magic bytes | Parser | Result |
|---|---|---|---|
| PDF | `%PDF-` in first 1024 bytes | PyMuPDF, `page.get_text("text")` | `pages[]` in order; `text` = pages joined by a blank line, or `""` if no page has text |
| XLSX | `PK\x03\x04` | openpyxl `read_only=True, data_only=True` | Every worksheet (hidden included, chart sheets skipped); **cached** formula values |
| XLS | OLE2 `D0 CF 11 E0 A1 B1 1A E1` | xlrd 2.x | Dates → ISO strings, error cells → `null`, booleans → `bool`, whole numbers → `int` |
| CSV | none; no NUL bytes, decodes as `utf-8-sig` or `cp1252` | stdlib `csv`; delimiter sniffed from `, ; \t \|` | One sheet named after the file stem; values stay strings; ragged rows kept |
| TXT | same text rule as CSV | — | Decoded text, line endings normalised to `\n` |

**Tabular rules (CSV, XLS, XLSX):** the first non-empty row is the header. Blank headers become `column_<n>` and duplicates get `_2`, `_3`. Trailing empty rows are dropped, and for XLS/XLSX trailing empty columns too. `rows` counts data rows only.

**Plain-text form (`text`)** for tabular files: `## <sheet>`, then the header and each row joined with tabs, with a blank line between sheets. `characters` is `len(text)`.

**Extraction limits** (each one gives a 413):

| Limit | Value |
|---|---|
| PDF pages | 500 |
| Cells per file (CSV/XLS/XLSX), counted while streaming | 1,000,000 |
| Extracted characters per file | 5,000,000 |
| XLSX total uncompressed size (zip-bomb guard) | 200 MB |

## 4. Success — `200 OK`

```json
{
  "success": true,
  "message": "3 files uploaded",
  "files": [
    { "id": "665f…", "filename": "report.pdf", "file_type": "pdf",  "size": 48213, "pages": 4, "characters": 9120 },
    { "id": "665f…", "filename": "sales.xlsx", "file_type": "xlsx", "size": 20511, "sheets": 2, "rows": 310, "characters": 15022 },
    { "id": "665f…", "filename": "leads.csv",  "file_type": "csv",  "size": 3120,  "rows": 54, "characters": 3088 }
  ]
}
```

- `message` is `"1 file uploaded"` or `"N files uploaded"`. `files` is in request order.
- Fields that don't apply are left out: `pages` only for PDF, `sheets` only for XLS/XLSX, `rows` only for CSV/XLS/XLSX.
- The response never contains Base64, extracted content, `user_id` or `batch_id`.

## 5. Errors

Every error except 422 has the global shape `{"success": false, "error": "<msg>", "message": "<msg>"}`.

| Status | When | Message |
|---|---|---|
| 400 | Bad Base64, size mismatch, magic-byte mismatch, corrupt/unreadable file, password-protected PDF, text not UTF-8/cp1252 or containing NUL, malformed CSV, duplicate name | `"<name>" could not be processed: <reason>.` |
| 401 | No/invalid/expired/forged token, non-Bearer scheme, no `sub`. Has the header `WWW-Authenticate: Bearer` | `Authentication required.` |
| 411 | No (or non-numeric) `Content-Length`, e.g. a chunked body | `Content-Length header is required.` |
| 413 | `Content-Length` too large, total size over 25 MB, an extraction limit, document too large for MongoDB | `The uploaded files are too large to process.` |
| 415 | Unsupported or missing extension | `"<name>" is not a supported file type. Allowed: PDF, CSV, XLS, XLSX, TXT.` |
| 422 | Schema validation | FastAPI default `{"detail": [...]}` |
| 500 | MongoDB failure, or an unexpected parser exception | `Something went wrong. Please try again later.` |

`<reason>` is one of: `invalid Base64 content`, `file is empty`, `decoded size does not match the declared size`, `content does not match the .<ext> file type`, `the PDF is corrupt or unreadable`, `the PDF is password-protected`, `the spreadsheet is corrupt or unreadable`, `the file is not valid text`, `the CSV is malformed`, `duplicate file name`.

File names in messages are cut to 80 characters with `…`. Messages never contain file content, Base64 or library error text.

## 6. Stored document (`documents` collection)

```python
{
  "_id": ObjectId,                 # returned as files[].id
  "user_id": "<JWT sub>",          # always from the token, never from the body
  "batch_id": "<ObjectId str>",    # shared by all files of one request
  "filename": "report.pdf",
  "file_type": "pdf",              # pdf | csv | xls | xlsx | txt
  "content_type": "application/pdf",  # as sent, informational
  "size": 48213,
  "sha256": "<hex of the decoded bytes>",
  "text": "<plain-text form>",
  "pages": ["..."],                # PDF only
  "sheets": [{"name": "...", "columns": ["..."], "rows": [[...]]}],  # CSV/XLS/XLSX only
  "page_count": 4 | None, "sheet_count": 2 | None, "row_count": 310 | None,
  "characters": 9120,
  "created_at": datetime (UTC, millisecond precision),
}
```

The original binary and the Base64 string are **not** stored. Indexes: `{user_id: 1, created_at: -1}` (`user_created`) and `{batch_id: 1}` (`batch_id`), created at startup.

## 7. Security and logging

- The token, Base64, decoded bytes and extracted text are never logged. Logs carry counts, sizes, types, ids, file names (INFO) and exception **type names** only.
- Nothing is written to disk. Parsers work on bytes in memory. openpyxl doesn't run macros, and `data_only=True` never evaluates formulas.
- All blocking work (decoding, parsing, pymongo) runs in the threadpool.

## 8. Differences from the feature spec

| Feature spec | As built | Why |
|---|---|---|
| FR-2.2/2.3: size guard as `dependencies=[Depends(limit_request_size)]`, "runs before the body is parsed" | Guard runs from `SizeLimitedRoute` (a custom `APIRoute`) | FastAPI 0.162 reads and parses the JSON body **before** it solves dependencies (`fastapi/routing.py`), so a `Depends` guard runs too late to protect memory. The route class checks the header before the body is read. `limit_request_size` is still a plain function and is unit-tested directly. |
| FR-4.5: `DocumentTooLarge` handled as a `PyMongoError` case | Caught on its own, before `PyMongoError` | `pymongo.errors.DocumentTooLarge` derives from `bson.errors.InvalidDocument`, not `PyMongoError`. |
| FR-6.1: `text = "\n\n".join(pages)` | `""` when no page has text | Otherwise a 2-page scan reports `characters: 2` instead of `0` (AC-18). |
| FR-6.4: Sniffer failure → `,` | Sniffer failure → most common delimiter in the header line, then `,` | The Sniffer gives up on ragged files, which split tab- or `;`-delimited files wrongly. |
| FR-6.7 | Extra limit: XLSX total uncompressed size ≤ 200 MB | openpyxl loads shared strings fully; this bounds a zip bomb before parsing. |
| Constants | `MAX_BASE64_LENGTH`, `MSG_LENGTH_REQUIRED` added in `src/services/upload.py`; schemas import the limits from there | One place for every limit. The service imports the schemas for type hints only, to avoid a circular import. |
| §3.3 411 cause | A non-numeric `Content-Length` is also a 411 | Treated like a missing header. |
