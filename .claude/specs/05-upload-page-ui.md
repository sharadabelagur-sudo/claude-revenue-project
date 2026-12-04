# Feature Spec 05: Document Upload Page UI

| Field | Value |
|---|---|
| Feature | Document upload page (frontend) |
| Route | `/upload` |
| Stack | NiceGUI frontend (`frontend/`), FastAPI backend (`src/`) |
| Design rules | [.claude/rules/ui-design.md](../rules/ui-design.md) |
| Related specs | [02-login-page-ui.md](02-login-page-ui.md) (redirects here after login; owns the session token), [04-login-api.md](04-login-api.md) (token storage) |
| Status | Draft |

## 1. User Story

> As a **logged-in user**, I want to **select one or more TXT, PDF or Excel files and upload them** on a clean, responsive page, so that I can **chat about their contents on the `/chatbot` page**.

The page lets the user pick one or more `.txt`, `.pdf`, `.xls` or `.xlsx` files. Each accepted file is converted to Base64 straight away and kept in a list. When the user clicks **Upload**, the list is sent to the backend upload endpoint in one `POST`. A progress bar shows how the upload is going. When the upload succeeds, the user is redirected to `/chatbot`. When it fails, an error message is shown and the user stays on the page.

### 1.1 Interpretation of the Acceptance Criteria

| Story text | Interpretation in this spec |
|---|---|
| "POST/ upload endpoint" | `POST {API_URL}/api/upload`, following the `/api/<feature>` prefix rule in [api-design.md](../rules/api-design.md) §3 and the existing `/api/signup` and `/api/login`. See Open Question 1. |
| "display the upload button while the upload is in progress" | Read as **disable** the Upload button while the upload is in progress (typo). The button stays visible, disabled and in a loading state (FR-6.3). |
| "Each selected file is converted to Base64 and stored in a list" | Conversion happens **when the file is selected**, not when Upload is clicked. The list lives in page-local state only (FR-4.4). |
| "Only TXT, PDF, XLS and XLSX files are accepted" | Enforced twice: the browser file picker filter (convenience) **and** a server-side extension check in Python (authoritative), because the picker filter can be bypassed. |

## 2. Context & Dependencies

| Dependency | Status | Notes |
|---|---|---|
| `frontend/main.py` | Exists | Add `from frontend.pages.upload import upload_page` so `/upload` is registered. |
| `frontend/config.py` | Exists | Add `UPLOAD_PATH = '/api/upload'`, `UPLOAD_URL = build_url(API_URL, UPLOAD_PATH)` and `UPLOAD_TIMEOUT` (FR-6.6). |
| `frontend/components/layout.py` | Exists | Reuse `standard_layout()` (with drawer: this is a post-login page). |
| `frontend/services/api_common.py` | Exists | Reuse `is_success`, `safe_json`, `MSG_SERVER_ERROR`, `MSG_CONNECTION_ERROR`. `post_json` cannot be reused as is (it logs `payload['username']` and sends no auth header); see NFR-5. |
| `frontend/services/session.py` | Exists | Read `access_token` / `token_type` from `app.storage.user`; reuse `clear_auth_session()` on `401`. |
| `/login` page | Exists | Already redirects to `/upload` on success (`SUCCESS_ROUTE`). Unauthenticated users are sent back here (FR-1.4). |
| Backend `POST /api/upload` | **Not implemented yet** | This spec covers only the UI. The contract in §2.1 is assumed and must match the future backend spec. |
| `/chatbot` page | **Not implemented yet** | Redirect target only. |

### 2.1 Assumed API Contract

**Request**
```
POST {API_URL}/api/upload
Content-Type: application/json
Authorization: Bearer <access_token>

{
  "files": [
    {
      "filename": "report.pdf",
      "content_type": "application/pdf",
      "size": 48213,
      "content": "<base64 string, standard alphabet, padded, no data: prefix, no line breaks>"
    }
  ]
}
```

- `size` is the size of the **original** file in bytes (before Base64), so the backend can verify the decoded length.
- `content_type` comes from the extension mapping in §3 FR-3.1, not from the browser, which is unreliable for `.xls`/`.xlsx`.
- Files appear in the order the user selected them.

**Success response (assumed):**
```json
{ "success": true, "message": "3 files uploaded", "files": [ { "id": "<id>", "filename": "report.pdf" } ] }
```
The page only relies on the status code. The body is not required to have any particular shape.

**Error response:** the global `AppException` handler shape `{"success": false, "error": "...", "message": "..."}` ([api-design.md](../rules/api-design.md) §7).

**Responses**

| Status | Meaning | Frontend behaviour | Message shown |
|---|---|---|---|
| `2xx` | Uploaded | Clear the file list, redirect to `/chatbot`. | — |
| `401` | Token missing, expired or invalid | Clear the auth session, notify, redirect to `/login`. | "Your session has expired. Please log in again." |
| `403` | Not allowed to upload | Stay on `/upload`, keep the files. | "You do not have permission to upload files." |
| `413` | Payload too large | Stay on `/upload`, keep the files. | "The selected files are too large to upload. Remove some files and try again." |
| `400` / `415` / `422` | Files rejected by the server | Stay on `/upload`, keep the files. | "The server could not accept these files. Please check them and try again." |
| Other `4xx` | Unexpected client error | Stay on `/upload`, keep the files. | "Upload failed. Please try again." |
| `5xx` | Server error | Stay on `/upload`, keep the files. | "Something went wrong. Please try again later." (`MSG_SERVER_ERROR`) |
| Network error / timeout | Backend unreachable | Stay on `/upload`, keep the files. | "Unable to reach the server. Please check your connection and try again." (`MSG_CONNECTION_ERROR`) |

As on the login page, **only fixed messages are shown**. The server's `error`/`message` text is never displayed, because it may echo file names or internal details. The status code alone decides the message.

## 3. Functional Requirements

### FR-1: Route, Registration & Access
- **FR-1.1** The page is registered with `@ui.page('/upload', title=PAGE_TITLE)` in `frontend/pages/upload.py`.
- **FR-1.2** `frontend/main.py` imports the page module so the route gets registered.
- **FR-1.3** The browser tab title is `Upload Documents | Decision Intelligence`.
- **FR-1.4** **Access guard:** when the page loads and `app.storage.user` has no `access_token`, the user is redirected to `/login` with `ui.navigate.to('/login')` and the upload UI is not built. This is needed because the upload request must carry the token (§2.1).

### FR-2: Layout
- **FR-2.1** The page uses `standard_layout()` (header + left drawer), because it is a post-login page.
- **FR-2.2** Content sits in one card, centered horizontally, styled `bg-white shadow-sm border border-slate-200 rounded-lg p-6 w-full max-w-2xl gap-4`, with the `flat` prop.
- **FR-2.3** Card content, top to bottom:
  1. Heading **"Upload documents"** and muted subtitle **"Add TXT, PDF or Excel files to start a conversation."**
  2. File drop zone / picker (FR-3)
  3. Accepted-types hint: **"Accepted: .txt, .pdf, .xls, .xlsx · up to 10 MB per file, 25 MB total, 10 files"** (values come from the constants in FR-3.4)
  4. Selection error area (FR-3.6)
  5. Selected-file list (FR-4.5)
  6. Progress bar (FR-6.4), hidden until an upload starts
  7. Upload error area (FR-7)
  8. Action row: **Clear all** (secondary) and **Upload** (primary), right-aligned on desktop, full width and stacked on mobile.
- **FR-2.4** The page background is `bg-slate-50` (set by `standard_layout`).

### FR-3: File Selection & Validation
- **FR-3.1** Allowed types, defined once as a module constant in `frontend/services/upload_files.py`:

  | Extension | `content_type` sent |
  |---|---|
  | `.txt` | `text/plain` |
  | `.pdf` | `application/pdf` |
  | `.xls` | `application/vnd.ms-excel` |
  | `.xlsx` | `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet` |

  Extension matching is **case-insensitive** (`REPORT.PDF` is accepted). Only the last extension counts (`data.pdf.exe` is rejected; `archive.tar.txt` is accepted as `.txt`).
- **FR-3.2** The picker uses `ui.upload` with:
  - `multiple=True`, so several files can be chosen in **one** dialog,
  - `auto_upload=True`, so each file reaches the Python handler as soon as it is chosen (this is the NiceGUI-internal transfer to the page server, **not** the backend upload),
  - prop `accept=.txt,.pdf,.xls,.xlsx`, so the OS dialog filters to these types,
  - `max_file_size` and `max_files` set from the FR-3.4 limits, with an `on_rejected` handler (FR-3.6),
  - Quasar's built-in file list and upload button hidden (`hide-upload-btn` prop and the page's own list from FR-4.5), so the user sees one consistent list.
  - Drag-and-drop onto the picker works (Quasar default) and goes through the same handler.
- **FR-3.3** **Authoritative check:** the `on_upload` handler checks every file's extension against FR-3.1 in Python, regardless of the `accept` filter (which a user can bypass with "All files" or drag-and-drop).
- **FR-3.4** Limits, as module constants (see Open Question 3):
  - `MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024` (10 MB) per file
  - `MAX_TOTAL_SIZE_BYTES = 25 * 1024 * 1024` (25 MB) for the whole selection, measured on the original bytes
  - `MAX_FILES = 10`
  - Empty files (0 bytes) are rejected.
- **FR-3.5** A file is **rejected** (not added to the list) when:

  | Reason | Message (per file) |
  |---|---|
  | Unsupported extension | `"<name>" is not a supported file type. Only TXT, PDF, XLS and XLSX files are allowed.` |
  | Empty file | `"<name>" is empty.` |
  | Over the per-file limit | `"<name>" is larger than 10 MB.` |
  | Total limit would be exceeded | `"<name>" would exceed the 25 MB total upload limit.` |
  | File count limit reached | `You can upload at most 10 files at a time.` |
  | Same name already in the list | `"<name>" is already selected.` |

  Valid files from the same selection are still added; only the offending ones are rejected.
- **FR-3.6** Rejections are shown **inline** in the selection error area, below the picker:
  - A plain `ui.label` per message (never `ui.html`, because file names are user-controlled), `text-red-600 text-sm`, inside a container with `role=alert aria-live=polite`.
  - Messages from one selection are grouped; a new selection replaces the previous messages.
  - File names in messages are truncated to 80 characters with `…`.
  - Rejected files never enter the list and never reach the backend.

### FR-4: Base64 Conversion & File List
- **FR-4.1** For each accepted file, the handler reads its bytes and encodes them with `base64.b64encode(data).decode('ascii')` (standard alphabet, padded, no line breaks, no `data:` prefix).
- **FR-4.2** Encoding runs off the event loop (`await run.cpu_bound(...)` or `run.io_bound(...)`) for files over 1 MB, so large files do not freeze the UI.
- **FR-4.3** Each list entry is an `EncodedFile` frozen dataclass: `filename: str`, `content_type: str`, `size: int`, `content: str` (Base64, `repr=False` so it never appears in logs or tracebacks). `to_payload()` returns the dict from §2.1.
- **FR-4.4** The list (`list[EncodedFile]`) lives in **page-local state** created inside the page function (one per browser tab). It is **never** written to `app.storage.user`, `app.storage.general` or browser storage: those persist to disk or cookies and would hold whole documents.
- **FR-4.5** The selected-file list shows one row per file:
  - a file-type icon (`description` for TXT, `picture_as_pdf` for PDF, `table_chart` for Excel),
  - the file name (truncated with `truncate`, full name in a tooltip),
  - the human-readable original size (e.g. `48.2 KB`),
  - a **Remove** icon button (`aria-label="Remove <name>"`).

  Under the list: **"3 files · 4.1 MB"** (muted). When the list is empty: muted text **"No files selected yet."**
- **FR-4.6** **Remove** deletes that entry and updates the totals, button state and NiceGUI's internal picker state (`upload.reset()` if needed so the same file can be picked again).
- **FR-4.7** **Clear all** empties the list, clears selection and upload errors, and resets the picker. It is disabled when the list is empty.

### FR-5: Upload Button State
- **FR-5.1** The **Upload** button is **disabled** while the list is empty, and **enabled** as soon as it holds at least one valid file. Its state is re-evaluated after every add, remove and clear.
- **FR-5.2** The label is **"Upload"** with no count, or **"Upload 3 files"** when files are selected (singular "Upload 1 file").
- **FR-5.3** Style: primary action `bg-blue-600 text-white hover:bg-blue-700`, `color=None`, props `unelevated no-caps`, icon `cloud_upload`.

### FR-6: Upload Submission & Progress
- **FR-6.1** Clicking **Upload** sends `POST {config.UPLOAD_URL}` with the JSON body from §2.1 and the header `Authorization: <token_type> <access_token>` (`token_type` capitalised to `Bearer`), read from `app.storage.user`.
- **FR-6.2** **Double-submit guard:** the click handler returns immediately if an upload is already running (a state flag checked in the handler, not only the button's disabled state).
- **FR-6.3** While the upload runs:
  - the Upload button stays visible but is **disabled**, shows the Quasar `loading` state and the label **"Uploading…"**,
  - the picker, every Remove button and **Clear all** are disabled, so the list cannot change mid-upload,
  - the upload error area is cleared.
- **FR-6.4** **Progress bar:** a `ui.linear_progress` (`show_value=False`, `size=8px`, `color=blue-6`, `rounded`) with a muted label next to it (e.g. **"Uploading… 42%"**).
  - It is **determinate**, driven by request bytes sent: the JSON body is serialized to bytes once and wrapped in a small file-like `ProgressBody` (`__len__` + `read(size)`) passed as `data=` to `requests.post`. `requests` sets `Content-Length` from `__len__`, and each `read` adds to a counter.
  - The counter is written from the `io_bound` worker thread to a plain shared value; a `ui.timer(0.1, ...)` on the page reads it and updates the bar. The worker thread never touches UI elements.
  - After the last byte is sent, the bar shows **100%** with the label **"Processing…"** until the response arrives (the server may still be decoding/storing the files).
  - The bar is hidden on failure and the timer is cancelled in every outcome (success, failure, exception).
- **FR-6.5** The request runs inside `await run.io_bound(submit_upload, ...)` so the event loop is never blocked. `requests` stays the HTTP client (project convention).
- **FR-6.6** Timeout: `config.UPLOAD_TIMEOUT`, read from the `UPLOAD_TIMEOUT` env var, default **60 s**. The general `REQUEST_TIMEOUT` (10 s) is too short for a 25 MB body (about 33 MB after Base64).

### FR-7: Success & Error Handling
- **FR-7.1** On any `2xx` response:
  - the bar shows 100%,
  - the in-memory list is cleared (releases the Base64 data),
  - the user is redirected with `ui.navigate.to('/chatbot')`,
  - the page stays in its busy state until navigation, so nothing can be resubmitted.

  No success toast; the redirect is the feedback.
- **FR-7.2** On `401`: call `clear_auth_session()`, show `ui.notify("Your session has expired. Please log in again.", type='warning')`, and redirect to `/login`.
- **FR-7.3** On any other non-`2xx` response, network failure or timeout:
  - the user stays on `/upload`,
  - the message from §2.1 appears **inline** in the upload error area above the action row (plain `ui.label`, `text-red-600 text-sm`, `role=alert aria-live=polite`), hidden when there is no error,
  - the file list is **kept**, so the user can retry without re-selecting,
  - the progress bar is hidden and every control is re-enabled; the Upload button returns to its FR-5 state.
- **FR-7.4** The upload error clears when the user changes the selection (add, remove, clear) or starts a new upload.
- **FR-7.5** An unexpected exception in the upload path is caught in the page handler, logged by **type name only**, and shown as "Upload failed. Please try again." Raw exception text, stack traces, response bodies and internal URLs are never shown.

## 4. Non-Functional Requirements

### NFR-1: Responsiveness
- Works from 360 px to desktop with no horizontal scroll.
- The card is full width minus padding on small screens and capped at `max-w-2xl` on larger ones.
- Long file names truncate instead of widening the row.
- The action row stacks vertically with full-width buttons below `sm` (`flex-col sm:flex-row`); Upload comes first on mobile.

### NFR-2: Performance
- The page renders in under 1 s locally.
- A 10 MB file is encoded and appears in the list within 2 s locally, without freezing other UI (FR-4.2).
- The busy state appears within 100 ms of clicking Upload.
- Progress updates at least every 100 ms during the send.
- Memory: only one Base64 copy per file is kept. The serialized request body is built once per upload attempt and released when the request finishes.

### NFR-3: Security
- **File contents and Base64 strings are never logged**, printed or shown, at any level (including `DEBUG`).
- **The access token is never logged**, never put in a URL and never rendered. It is sent only in the `Authorization` header.
- Logged per upload: file count, total original size, extensions, status code (`INFO` on success, `WARNING` on failure). File names may be logged at `INFO` (user-chosen names, no contents).
- File names are rendered only through escaping elements (`ui.label`, tooltip text). `ui.html` and `ui.markdown` are never used for anything user-controlled.
- The extension allow-list is enforced in Python (FR-3.3), not only by the browser's `accept` filter. **The backend must still validate type and size itself**; this UI check is a usability measure, not a security boundary.
- Files are never written to disk by the frontend; they stay in memory for the life of the page.
- Production must point `API_URL` at HTTPS (documented, not enforced by the UI).

### NFR-4: Accessibility
- The picker, Remove buttons, Clear all and Upload are reachable and operable by keyboard (Tab / Enter / Space).
- Every icon-only button has an `aria-label`.
- Selection and upload errors are announced (`role=alert`, `aria-live=polite`).
- The progress bar exposes `role=progressbar` with `aria-valuenow` (Quasar does this), and the percentage is also shown as text.
- Colour is never the only signal: errors are text, file types have icons **and** names.
- Contrast meets WCAG AA (the `ui-design.md` palette does).

### NFR-5: Maintainability
- **Modular components** — split into small functions:

  | Function | Location | Responsibility |
  |---|---|---|
  | `upload_page()` | `pages/upload.py` | Route handler: access guard, layout, composes the card. |
  | `upload_heading()` | `pages/upload.py` | Heading and subtitle. |
  | `file_picker(on_file, on_rejected)` | `pages/upload.py` | Configured `ui.upload`. |
  | `file_list(state)` | `pages/upload.py` | `@ui.refreshable` list of selected files with Remove buttons. |
  | `upload_progress()` | `pages/upload.py` | Progress bar + label, show/hide/set helpers. |
  | `validate_file(name, size, existing) -> str \| None` | `services/upload_files.py` | Pure: returns a rejection message or `None`. |
  | `encode_file(name, data) -> EncodedFile` | `services/upload_files.py` | Pure: Base64 + content-type mapping. |
  | `format_size(n) -> str` | `services/upload_files.py` | Pure: human-readable sizes. |
  | `submit_upload(files, token, token_type, on_progress) -> UploadResult` | `services/upload_api.py` | Pure API client, no UI code. Never raises on network errors. |
  | `message_for_status(status_code) -> str` | `services/upload_api.py` | Maps a status to the fixed §2.1 message. |

- `UploadResult` is a frozen dataclass: `ok: bool`, `error: str | None`, `status_code: int | None`, with a `session_expired` property (`status_code == 401`).
- User-facing strings are module-level constants (`MSG_SESSION_EXPIRED`, `MSG_FORBIDDEN`, `MSG_TOO_LARGE`, `MSG_REJECTED`, `MSG_GENERIC_FAILURE`; reuse `MSG_SERVER_ERROR` / `MSG_CONNECTION_ERROR` from `api_common`) so tests can assert on them.
- **No duplication:** if a generic authenticated POST helper is needed, add it to `api_common.py` (e.g. `post_body(url, body, *, headers, timeout, action)`), logging only the action and exception type. Do not change the behaviour of `post_json`, and existing signup/login tests must still pass.
- Config values (URL, timeout) live only in `frontend/config.py`; limits and allowed types live only in `services/upload_files.py`.
- All imports use the `frontend.` prefix.
- **NiceGUI version:** the project pins `nicegui>=4.0.0`. Use the upload event API of the installed version (since 3.0: `e.file.name`, `await e.file.read()`; older: `e.name`, `e.content.read()`). Check it before implementing and keep the access in one place in `file_picker`'s handler.

## 5. Design Rules

All rules in [`.claude/rules/ui-design.md`](../rules/ui-design.md) apply. The page must look consistent with `/login` and `/signup`.

| Element | Classes / Rule |
|---|---|
| Page background | `bg-slate-50` (from `standard_layout`) |
| Card | `bg-white shadow-sm border border-slate-200 rounded-lg p-6 w-full max-w-2xl gap-4`, prop `flat` |
| Heading | `text-slate-900 font-semibold text-xl` |
| Subtitle, hint, totals, empty state | `text-slate-500 text-sm` |
| Picker / drop zone | `w-full`, props `flat bordered hide-upload-btn`; dashed border `border-2 border-dashed border-slate-300 rounded-lg` |
| File row | `w-full flex items-center gap-3 py-2 border-b border-slate-100 last:border-b-0` |
| File name | `text-slate-700 text-base truncate flex-1 min-w-0` |
| File size | `text-slate-500 text-sm shrink-0` |
| Remove button | `flat round dense` props, icon `close`, `text-slate-500 hover:text-red-600` |
| Upload button | `bg-blue-600 text-white hover:bg-blue-700`, `color=None`, props `unelevated no-caps`, `w-full sm:w-auto` |
| Clear all button | `bg-gray-100 text-gray-800 hover:bg-gray-200`, `color=None`, props `unelevated no-caps`, `w-full sm:w-auto` |
| Progress bar | `w-full`, `ui.linear_progress(show_value=False)`, props `rounded color=blue-6 size=8px` |
| Errors | `text-red-600 text-sm` |
| Spacing | `gap-4` between card sections; `gap-1` inside the heading block |

- Tailwind utilities through `.classes()` only; no custom CSS blocks, no inline `style=`.
- `color=None` on every `ui.button` so Quasar's default colour does not override Tailwind.
- No heavy shadows, extra borders or decorative images.

**Test markers** (`.mark(...)`): `upload-card`, `file-picker`, `selection-errors`, `file-list`, `file-row`, `file-remove`, `file-totals`, `upload-progress`, `upload-error`, `clear-all`, `upload-submit`.

## 6. Acceptance Criteria

| ID | Given | When | Then |
|---|---|---|---|
| AC-1 | The user is logged in | They open `/upload` | A centered card shows the heading, the file picker, the accepted-types hint, "No files selected yet." and a **disabled** Upload button. |
| AC-2 | The user is **not** logged in | They open `/upload` | They are redirected to `/login`. |
| AC-3 | The page is open | The user selects three valid files in one dialog | All three appear in the list with name, icon and size; the button reads **"Upload 3 files"** and is enabled. |
| AC-4 | The page is open | The user selects `notes.docx` | It is not added; the message `"notes.docx" is not a supported file type…` appears. |
| AC-5 | The page is open | The user selects `a.pdf` and `b.png` together | `a.pdf` is added, `b.png` is rejected with a message. |
| AC-6 | The page is open | The user drops `REPORT.XLSX` | It is accepted (case-insensitive). |
| AC-7 | The page is open | The user selects a file over 10 MB, an empty file, or an 11th file | It is rejected with the matching FR-3.5 message. |
| AC-8 | A file is selected | It is converted | The stored entry's `content` decodes back (`base64.b64decode`) to the exact original bytes, and `size` equals the original byte length. |
| AC-9 | One file is listed | The user clicks Remove on it | The list is empty and **Upload** is disabled again. |
| AC-10 | Files are listed | The user clicks **Upload** | One `POST` goes to `{API_URL}/api/upload` with the Bearer token and JSON `{"files": [...]}` holding every listed file in order. |
| AC-11 | An upload is in progress | — | The progress bar is visible and advances; Upload is disabled with a loading state and "Uploading…"; picker, Remove and Clear all are disabled. |
| AC-12 | An upload is in progress | The user clicks Upload again | No second request is sent. |
| AC-13 | The backend returns `2xx` | — | The user is redirected to `/chatbot`. |
| AC-14 | The backend returns `5xx`, `413`, `400`/`422`, or is unreachable | — | The matching §2.1 message appears inline; the user stays on `/upload`; the files are still listed; Upload is enabled again; the bar is hidden. |
| AC-15 | The backend returns `401` | — | The auth session is cleared, a "session expired" notification appears and the user is redirected to `/login`. |
| AC-16 | The server error body has a custom message | Upload fails | The custom message is **not** shown. |
| AC-17 | An upload error is shown | The user adds or removes a file | The error clears. |
| AC-18 | Any outcome | — | Base64 content, file contents and the access token never appear in logs, notifications or the page. |
| AC-19 | Viewports from 360 px to desktop | The page loads with 10 long-named files | Everything is usable, names truncate, no horizontal scroll. |

## 7. Out of Scope

- Implementing the backend `POST /api/upload` endpoint (decoding, storage, parsing, virus scanning). Needs its own backend spec.
- Implementing the `/chatbot` page.
- Server-side content inspection in the frontend (magic-byte checks, password-protected PDFs, corrupt files). The backend owns this.
- Chunked/resumable uploads, `multipart/form-data`, or uploading files one request per file.
- Cancelling an upload in progress.
- Per-file progress bars (one bar for the whole request).
- File previews.
- Listing, renaming or deleting previously uploaded documents.
- Other formats (`.csv`, `.docx`, images, etc.).
- Token refresh; only expiry handling via `401` (FR-7.2).
- Navigation links in the header/drawer.

## 8. Testing Guidance

Follow the existing layout (`tests/unit`, `tests/ui`, `tests/security`) and reuse `tests/conftest.py` fixtures.

- **Unit — `tests/unit/test_upload_files.py`:**
  - `validate_file`: each allowed extension (lower/upper/mixed case); unsupported (`.docx`, `.png`, no extension, `data.pdf.exe`); empty; exactly at and just over the per-file limit; total limit; file-count limit; duplicate name.
  - `encode_file`: round-trip to the original bytes for text, binary (PDF header bytes) and a 1 MB random blob; correct `content_type` per extension; `content` absent from `repr()`.
  - `format_size`: `0 B`, `1023 B`, `1.0 KB`, `10.0 MB`.
- **Unit — `tests/unit/test_upload_api.py`** (mock `requests.post`):
  - Uses `config.UPLOAD_URL`, `config.UPLOAD_TIMEOUT`, `Authorization: Bearer <token>`, and a body matching §2.1.
  - `ProgressBody` reports monotonically increasing progress ending at the total length, and `len()` equals the body length.
  - `2xx` (JSON, empty and non-JSON body) → `ok`.
  - `401` → `session_expired`; `403`, `413`, `400`, `415`, `422`, `429`, `500` → the matching fixed message.
  - `requests.ConnectionError`, `requests.Timeout` → `MSG_CONNECTION_ERROR`, no exception raised.
- **Unit — `tests/unit/test_config.py`:** `UPLOAD_URL` built correctly with a trailing slash in `API_URL`; `UPLOAD_TIMEOUT` default and override; invalid values raise `ConfigError`.
- **UI — `tests/ui/test_upload_page.py`** (NiceGUI `User` fixture, `submit_upload` patched):
  - Redirect to `/login` with no token.
  - Button disabled with no files; enabled after a valid file; disabled after removing it.
  - Rejection messages for an unsupported type, mixed valid/invalid selection.
  - Busy state during upload; double click sends one request.
  - Redirect to `/chatbot` on success.
  - Inline errors with files kept for `500`, `413` and network errors; session cleared and redirect to `/login` on `401`.
  - Error clears after the selection changes.
- **Security — `tests/security/test_upload_security.py`:**
  - Base64 content, raw file bytes and the token never appear in `caplog` for any outcome.
  - A file named `<script>alert(1)</script>.pdf` renders as text, not markup.
  - A server error body echoing file contents is not shown.
  - The token is sent only in the header, never in the URL or body.
  - Nothing is written to `app.storage.user` except the existing auth keys.
- **Regression:** all existing signup and login tests pass after any `api_common.py` change.
- **Manual check:** log in, select one file of each type plus a `.docx`, confirm the rejection, remove a file, upload, watch the progress bar with a large PDF, confirm the redirect to `/chatbot`. Then stop the backend and confirm the connection error with the files still listed.

## 9. Open Questions

1. **Endpoint path:** the story says `POST /upload`; this spec assumes `POST /api/upload` to match the `/api/<feature>` rule. Confirm with the backend spec.
2. **Payload shape:** is `{"files": [{filename, content_type, size, content}]}` acceptable to the backend, or does it expect a bare JSON array of Base64 strings? A bare list loses the file names and types the backend needs to parse files, so this spec recommends the object form.
3. **Limits:** are 10 MB per file, 25 MB total and 10 files right? Base64 adds about 33%, so the backend must accept request bodies of roughly 34 MB, and any reverse proxy must allow that too.
4. **Authentication:** does the upload endpoint require the JWT? This spec assumes yes (header + `/login` guard). If not, FR-1.4 and FR-7.2 can be dropped.
5. **Duplicate names:** reject duplicates (current spec) or allow them / replace the earlier one?
6. **After success:** should `/chatbot` receive the uploaded document IDs (e.g. via `app.storage.user` or a query parameter), or does it look them up itself?
7. **Token source:** spec 04 also writes the token to `sessionStorage`; this page reads it from `app.storage.user` because the request is made by Python on the server. Confirm that `app.storage.user` stays the source of truth.
