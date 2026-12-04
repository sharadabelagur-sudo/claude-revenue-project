# Test Spec 05: Document Upload Page UI

| Field | Value |
|---|---|
| Feature spec | [05-upload-page-ui.md](05-upload-page-ui.md) |
| Related test specs | [01-signup-page-test-ui.md](01-signup-page-test-ui.md), [02-login-page-test-ui.md](02-login-page-test-ui.md) (same layout, fixtures and conventions) |
| Scope | Frontend `/upload` page (NiceGUI), its file helpers, its API client, the shared HTTP helper it adds, config, and the effect on existing login/signup tests |
| Test framework | `pytest`, `pytest-asyncio`, NiceGUI `User` fixture (`nicegui.testing.user_plugin`) |
| Status | Draft |

## 1. Purpose

This document lists the tests that show the upload page meets its feature spec. Every test case traces back to a functional requirement (FR), non-functional requirement (NFR) or acceptance criterion (AC) in [05-upload-page-ui.md](05-upload-page-ui.md).

The upload page has six risks that the login and signup pages do not have, and each one needs its own tests:

1. **File validation.** Extension, size, count, duplicate and empty-file rules are enforced in Python, not only by the browser's `accept` filter (FR-3.3, FR-3.5).
2. **Base64 correctness.** Every byte has to survive encoding exactly, including binary PDF and Excel content (FR-4.1, AC-8).
3. **Progress reporting across threads.** A worker thread updates a counter and a `ui.timer` reads it. The bar must move forward, reach 100% and always stop (FR-6.4).
4. **Authentication.** The page is protected by an access guard, the token travels in the `Authorization` header, and a `401` clears the session (FR-1.4, FR-6.1, FR-7.2).
5. **Sensitive payloads.** Document contents and Base64 strings must never reach logs, the DOM or persistent storage (FR-4.4, NFR-3, AC-18).
6. **Changes to shared code.** A real `/upload` route replaces the test stub that the login and signup suites use today. A new helper is also added to `api_common.py` (§2.4, §3.6).

## 2. Test Setup

### 2.1 Units under test

These names come from NFR-5 of the feature spec. If the implementation uses different names, update this table.

| Unit | Location | Responsibility |
|---|---|---|
| `ALLOWED_TYPES`, `MAX_FILE_SIZE_BYTES`, `MAX_TOTAL_SIZE_BYTES`, `MAX_FILES` | `frontend/services/upload_files.py` | Allow-list and limits (FR-3.1, FR-3.4) |
| `validate_file(name, size, existing) -> str \| None` | `frontend/services/upload_files.py` | Returns a rejection message, or `None` if the file is accepted (FR-3.5) |
| `encode_file(name, data) -> EncodedFile` | `frontend/services/upload_files.py` | Base64-encodes the bytes and sets the content type from the extension (FR-4.1, FR-3.1) |
| `EncodedFile` | `frontend/services/upload_files.py` | Frozen dataclass whose `repr` hides `content`. `to_payload()` returns the §2.1 dict (FR-4.3) |
| `format_size(n) -> str` | `frontend/services/upload_files.py` | Formats a byte count for display (FR-4.5) |
| `ProgressBody` | `frontend/services/upload_api.py` | File-like request body with `__len__` and `read(size)` that counts bytes as they are read (FR-6.4) |
| `submit_upload(files, token, token_type, on_progress) -> UploadResult` | `frontend/services/upload_api.py` | POSTs to `config.UPLOAD_URL`. Never raises on network errors (FR-6) |
| `message_for_status(status_code) -> str` | `frontend/services/upload_api.py` | Returns the fixed §2.1 message for a status code |
| `UploadResult` | `frontend/services/upload_api.py` | Frozen dataclass with `ok`, `error`, `status_code` and a `session_expired` property |
| Authenticated POST helper (e.g. `post_body`) | `frontend/services/api_common.py` | Generic POST with headers. Logs only the action and the exception type (NFR-5) |
| `UPLOAD_PATH`, `UPLOAD_URL`, `UPLOAD_TIMEOUT` | `frontend/config.py` | Endpoint and timeout settings (FR-6.6) |
| `upload_page()`, `upload_heading()`, `file_picker()`, `file_list()`, `upload_progress()` | `frontend/pages/upload.py` | Page layout and event wiring |

Expected messages (§2.1 and FR-3.5 of the feature spec). Tests assert on the constants, not on copied text, except where the exact wording is the thing being checked.

| Constant | Text |
|---|---|
| `MSG_SESSION_EXPIRED` | `Your session has expired. Please log in again.` |
| `MSG_FORBIDDEN` | `You do not have permission to upload files.` |
| `MSG_TOO_LARGE` | `The selected files are too large to upload. Remove some files and try again.` |
| `MSG_REJECTED` | `The server could not accept these files. Please check them and try again.` |
| `MSG_GENERIC_FAILURE` | `Upload failed. Please try again.` |
| `MSG_SERVER_ERROR` (shared) | `Something went wrong. Please try again later.` |
| `MSG_CONNECTION_ERROR` (shared) | `Unable to reach the server. Please check your connection and try again.` |

### 2.2 Test layout

```
tests/
  conftest.py                      # extend: UPLOAD_URL, sample files, pick_files, upload_user, FakePost body draining
  unit/
    test_upload_files.py           # new: validate_file, encode_file, EncodedFile, format_size
    test_upload_api.py             # new: submit_upload, ProgressBody, UploadResult
    test_upload_messages.py        # new: message_for_status
    test_api_common.py             # new or extend: authenticated POST helper
    test_config.py                 # extend: UPLOAD_URL, UPLOAD_TIMEOUT
  ui/
    test_upload_page.py            # new
    test_login_page.py             # adjust: /upload stub collision (§2.4)
    test_signup_page.py            # adjust: /upload stub collision (§2.4)
  integration/
    conftest.py                    # extend: stub backend gets POST /api/upload
    test_upload_flow.py            # new
  security/
    test_upload_security.py        # new
```

### 2.3 Fixtures and mocking rules

Follow the rules in test specs 01 and 02, §2.3. The upload tests add the following.

**Constants and sample data (`conftest.py`)**
- `UPLOAD_URL = f'{TEST_API_URL}/api/upload'`.
- `DOC_SENTINEL = 'CONFIDENTIAL-DOC-SENTINEL-7f3a'`. This text is placed in every sample file. Security tests scan for it, and also for the Base64 of each sample file.
- Sample files, each returned as `(name, bytes)`:

  | Fixture | Content |
  |---|---|
  | `txt_file` | `notes.txt`: UTF-8 text containing `DOC_SENTINEL` and a non-ASCII line (`café – 用户`) |
  | `pdf_file` | `report.pdf`: a minimal valid PDF (`%PDF-1.4` … `%%EOF`) whose text stream contains `DOC_SENTINEL` and some raw `\x00`–`\xff` bytes |
  | `xls_file` | `legacy.xls`: an OLE2 header (`D0 CF 11 E0 A1 B1 1A E1`) followed by padding and `DOC_SENTINEL` |
  | `xlsx_file` | `sheet.xlsx`: a ZIP built in memory with `zipfile`, containing `[Content_Types].xml` and a sheet that holds `DOC_SENTINEL` |
  | `make_blob(size)` | Deterministic bytes of any size, from `random.Random(seed).randbytes(size)` |

  Content is never checked against the format. The fixtures only need realistic binary bytes so the encoding round-trip tests mean something.

**Simulated file selection**
- `pick_files(user, *files)` is a helper that finds the element marked `file-picker` and calls its upload handler once per file, in order, the same way the browser would after a multi-file dialog. It must use the upload event API of the installed NiceGUI version (feature spec NFR-5). Check this once during implementation, record the exact call here, and keep it inside this helper only. If the User simulation cannot drive `ui.upload`, the helper may call the page's `on_upload` callback directly with an object of the same shape.
- `reject_files(user, *names)` fires the picker's `rejected` event, as Quasar does when `max_file_size` or `max_files` is exceeded on the client.

**Patched `requests.post`**
- **`FakePost` drains `data=`.** When `data` is a file-like `ProgressBody`, the fake reads it to the end in 8 KiB chunks before returning, as `http.client` does. Without this, the progress callback never runs. Add a `chunk_delay` option (default `0`) so that UI tests can watch the bar move.
- **`FakePost` records the decoded body.** It stores `json.loads(<drained bytes>)` on the call record, so tests can assert on `files[...]` without decoding the body themselves.
- **Response helper:** `upload_ok()` returns `make_response(200, {"success": True, "files": [...]}, url=UPLOAD_URL)`.

**Page fixtures**
- **`upload_user` fixture:**
  1. Seeds `app.storage.user` with `access_token=TOKEN`, `token_type='bearer'` and `username='alice'`.
  2. Registers stub pages `/chatbot` (renders `Chatbot stub`) and `/login` (renders `Login stub`), but only if those routes are not already registered.
  3. Sets `fake_post.default = upload_ok()`.
  4. Opens `/upload`.
- **`anon_upload_user` fixture:** the same as `upload_user`, but with no token in storage.

**Sentinels**
- Reuse `TOKEN` and `PASSWORD`. Every security test scans logs, notifications, the DOM and storage for `TOKEN`, `DOC_SENTINEL` and the Base64 of each sample file.

### 2.4 Changes to existing fixtures

Once `frontend/main.py` registers the real `/upload` page, `signup_user` and `login_user` can no longer define their own `@ui.page('/upload')` stub. The stub would replace the real page or clash with it. Do the following before the upload page is merged:

| ID | Change | Expected |
|---|---|---|
| FIX-01 | Remove the `/upload` stub from `signup_user` and `login_user` | The suites run against the real page |
| FIX-02 | Replace `Upload stub` assertions in the login and signup UI tests with the real heading `Upload documents` | Tests still prove the redirect worked |
| FIX-03 | Signup redirects to `/upload`. If signup does not store a token, the access guard (FR-1.4) sends the user on to `/login`. Assert where the user actually lands and record it | The behaviour is explicit, and the cross-spec question is raised (Open Question 1) |
| FIX-04 | Run all of `tests/ui` and `tests/security` after FIX-01..03 | All tests pass |

### 2.5 Commands

```sh
uv run pytest                                  # full suite
uv run pytest tests/unit -k upload             # upload unit tests
uv run pytest tests/ui/test_upload_page.py     # upload UI tests
uv run pytest tests/integration -k upload      # integration (starts the local stub server)
uv run pytest tests/security/test_upload_security.py -v
uv run pytest --cov=frontend --cov-report=term-missing
```

## 3. Unit Tests

### 3.1 File validation: `validate_file` (FR-3.1, FR-3.4, FR-3.5)

Each case is a pure function call. `existing` is a list of `EncodedFile` objects already selected.

| ID | Scenario | Input | Expected |
|---|---|---|---|
| UT-VAL-01 | Each allowed extension | `a.txt`, `a.pdf`, `a.xls`, `a.xlsx` with 1 KB, empty `existing` | `None` |
| UT-VAL-02 | Upper and mixed case | `REPORT.PDF`, `Sheet.XlSx`, `NOTES.Txt` | `None` (AC-6) |
| UT-VAL-03 | Unsupported extension | `notes.docx`, `img.png`, `data.csv`, `run.exe`, `page.html` | The unsupported-type message, containing the file name (AC-4) |
| UT-VAL-04 | No extension | `README` | Unsupported-type message |
| UT-VAL-05 | Only the last extension counts | `data.pdf.exe` | Rejected |
| UT-VAL-06 | Only the last extension counts | `archive.tar.txt` | `None` |
| UT-VAL-07 | Dotfile with no extension | `.pdf` (the whole name) | Rejected. A name that is only an extension is not a valid file. Record the chosen behaviour (Open Question 2) |
| UT-VAL-08 | Trailing dot or space | `report.pdf.`, `report.pdf ` | Rejected. They do not end in an allowed extension |
| UT-VAL-09 | Empty file | `a.txt`, size 0 | `"a.txt" is empty.` |
| UT-VAL-10 | Exactly at the per-file limit | size = `MAX_FILE_SIZE_BYTES` | `None` |
| UT-VAL-11 | One byte over the per-file limit | size = `MAX_FILE_SIZE_BYTES + 1` | `"<name>" is larger than 10 MB.` |
| UT-VAL-12 | Total limit reached exactly | `existing` totals `MAX_TOTAL_SIZE_BYTES - 100`, new size 100 | `None` |
| UT-VAL-13 | Total limit exceeded | `existing` totals `MAX_TOTAL_SIZE_BYTES - 100`, new size 101 | `"<name>" would exceed the 25 MB total upload limit.` |
| UT-VAL-14 | Count limit | `existing` has `MAX_FILES` entries | `You can upload at most 10 files at a time.` |
| UT-VAL-15 | Count limit boundary | `existing` has `MAX_FILES - 1` entries | `None` |
| UT-VAL-16 | Duplicate name | `existing` contains `a.pdf`, new file `a.pdf` | `"a.pdf" is already selected.` |
| UT-VAL-17 | Duplicate name that differs only in case | `existing` has `a.pdf`, new file `A.PDF` | Record the chosen behaviour (Open Question 3). The default is to treat them as different files |
| UT-VAL-18 | Precedence when several rules fail | `bad.exe`, size 0 | Exactly **one** message is returned: the type error comes first. Order: type → empty → per-file size → duplicate → count → total |
| UT-VAL-19 | Long name in messages | A 300-character name ending `.docx` | The message contains the name cut to 80 characters with `…`, and never the full 300 characters (FR-3.6) |
| UT-VAL-20 | Messages use the constants | Any rejection | The limit values shown in the text come from the constants, not from hard-coded `10`/`25` (change a constant with `monkeypatch` and check the message) |
| UT-VAL-21 | The allow-list is the only source | Static check: `.txt`, `.pdf`, `.xls`, `.xlsx` appear as a list only in `upload_files.py`. The page's `accept` prop is built from `ALLOWED_TYPES` | No second copy of the list |

### 3.2 Encoding: `encode_file` and `EncodedFile` (FR-4.1, FR-4.3, AC-8)

| ID | Scenario | Input | Expected |
|---|---|---|---|
| UT-ENC-01 | Text round-trip | `txt_file` | `base64.b64decode(result.content, validate=True) == original bytes` |
| UT-ENC-02 | Binary round-trip | `pdf_file`, `xls_file`, `xlsx_file` | Byte-for-byte equal after decoding |
| UT-ENC-03 | All byte values | `bytes(range(256)) * 4` | Round-trip is equal |
| UT-ENC-04 | Large blob | `make_blob(1 MiB)`, `make_blob(MAX_FILE_SIZE_BYTES)` | Round-trip is equal. `len(content) == 4 * ceil(n / 3)` |
| UT-ENC-05 | Padding lengths | Sizes 1, 2, 3 (`n % 3` = 1, 2, 0) | Padding is `==`, `=` and none. Every result decodes |
| UT-ENC-06 | Format rules | Any file | `content` is ASCII only, matches `^[A-Za-z0-9+/]*={0,2}$`, has no `\n`, and does not start with `data:` |
| UT-ENC-07 | `size` is the original size | 1000 bytes | `result.size == 1000`, not the Base64 length |
| UT-ENC-08 | Content type per extension | Each allowed extension, including upper case | Matches the FR-3.1 table exactly. For example, `.XLSX` gives `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet` |
| UT-ENC-09 | Browser content type ignored | Encode `a.xls` while the simulated browser reports `application/octet-stream` | `content_type == 'application/vnd.ms-excel'` |
| UT-ENC-10 | File name preserved | `Q3 report (final) – v2.pdf` | `filename` is unchanged: spaces, brackets and non-ASCII are kept |
| UT-ENC-11 | Payload shape | `to_payload()` | Returns exactly the keys `{filename, content_type, size, content}` with types `str, str, int, str` |
| UT-ENC-12 | Frozen | Assign `result.content = 'x'` | Raises `FrozenInstanceError` |
| UT-ENC-13 | `repr` hides content | `repr()`, `str()` and an f-string of a `txt_file` result | None of them contain the Base64 content or `DOC_SENTINEL` |
| UT-ENC-14 | Input not changed | Encode a `bytearray` | The input is unchanged afterwards |

### 3.3 Size formatting: `format_size` (FR-4.5)

| ID | Input | Expected |
|---|---|---|
| UT-FMT-01 | `0` | `0 B` |
| UT-FMT-02 | `1023` | `1023 B` |
| UT-FMT-03 | `1024` | `1.0 KB` |
| UT-FMT-04 | `49_357` | `48.2 KB` |
| UT-FMT-05 | `10 * 1024 * 1024` | `10.0 MB` |
| UT-FMT-06 | `4_299_161` | `4.1 MB` (the totals example in FR-4.5) |
| UT-FMT-07 | `1024 ** 3` | `1.0 GB` (no crash above the limits) |

### 3.4 API client: `submit_upload` and `ProgressBody` (FR-6, §2.1)

`requests.post` is faked in every case (§2.3). `files` is a list of `EncodedFile`.

| ID | Scenario | Mock behaviour | Expected |
|---|---|---|---|
| UT-UAPI-01 | URL | 200 | Called **once** with `UPLOAD_URL` (== `config.UPLOAD_URL`) |
| UT-UAPI-02 | Method and body type | 200 | Body is passed as `data=<ProgressBody>`. No `json=`, `params=`, `files=` or `auth=` |
| UT-UAPI-03 | Headers | 200 | `Content-Type: application/json` and `Authorization: Bearer TEST.JWT.t0k3n-SENTINEL` |
| UT-UAPI-04 | Token type capitalised | `token_type='bearer'` and `'BEARER'` | The header always starts `Bearer ` |
| UT-UAPI-05 | Missing token type | `token_type=None` | Header is `Bearer <token>` |
| UT-UAPI-06 | Body shape | 200, three files | The decoded body is `{"files": [<to_payload()> × 3]}` in the order given, with no extra top-level keys (AC-10) |
| UT-UAPI-07 | Body is valid UTF-8 JSON | A non-ASCII file name | The body decodes with `json.loads`. The name is intact |
| UT-UAPI-08 | Timeout | 200 | `timeout=config.UPLOAD_TIMEOUT`, **not** `REQUEST_TIMEOUT` (FR-6.6) |
| UT-UAPI-09 | Success, 200 | JSON body | `ok=True`, `error=None`, `status_code=200` |
| UT-UAPI-10 | Success, 201 / 204 | Empty body | `ok=True`. JSON is not parsed when the body is empty |
| UT-UAPI-11 | Success, non-JSON body | 200, `text="OK"` | `ok=True`, no exception |
| UT-UAPI-12 | 401 | 401 | `ok=False`, `session_expired=True`, `error=MSG_SESSION_EXPIRED` |
| UT-UAPI-13 | 403 | 403 | `error=MSG_FORBIDDEN`, `session_expired=False` |
| UT-UAPI-14 | 413 | 413 | `error=MSG_TOO_LARGE` |
| UT-UAPI-15 | 400 / 415 / 422 | Each | `error=MSG_REJECTED` |
| UT-UAPI-16 | 429 / 409 | Each | `error=MSG_GENERIC_FAILURE` |
| UT-UAPI-17 | 500 / 502 / 503 | Each, HTML body | `error=MSG_SERVER_ERROR` |
| UT-UAPI-18 | Server message ignored | 400 `{"error": "File x.pdf is corrupt", "message": "..."}` | `error=MSG_REJECTED`. The server text is not in the result (AC-16) |
| UT-UAPI-19 | Connection refused | Raises `requests.ConnectionError` | `ok=False`, `error=MSG_CONNECTION_ERROR`, not re-raised |
| UT-UAPI-20 | Timeout | Raises `requests.Timeout` | `error=MSG_CONNECTION_ERROR` |
| UT-UAPI-21 | Other request error | Raises `requests.RequestException` | `error=MSG_CONNECTION_ERROR` |
| UT-UAPI-22 | Progress callback | 200, `FakePost` drains in 8 KiB chunks, body about 100 KB | `on_progress` is called with `(sent, total)`. `sent` never goes down, `total == len(body)` every time, and the last call has `sent == total` |
| UT-UAPI-23 | No callback | `on_progress=None` | No error |
| UT-UAPI-24 | Callback raises | `on_progress` raises `RuntimeError` | The upload still finishes and the result is still correct. The error is logged once by type name (a broken progress update must not break the upload) |
| UT-UAPI-25 | `UploadResult` | Construct one | Frozen. `session_expired` is `True` only when `status_code == 401` and `ok` is false |

**`ProgressBody` on its own**

| ID | Scenario | Expected |
|---|---|---|
| UT-PB-01 | `len(body)` | Equals the byte length of the serialized JSON |
| UT-PB-02 | Read in chunks of 1, 7, 8192 and 1 MiB | The joined chunks equal the original bytes exactly |
| UT-PB-03 | `read()` with no size and `read(-1)` | Returns the rest of the body |
| UT-PB-04 | Read after the end | Returns `b''` and does not change the counter |
| UT-PB-05 | Counter | After every read, `sent` equals the total bytes returned so far |
| UT-PB-06 | Empty body (0 bytes) | `len == 0`. The first `read` returns `b''`. Progress is reported as complete, with no division by zero |
| UT-PB-07 | `requests` sets the header | Prepare a real `requests.Request('POST', url, data=ProgressBody(...)).prepare()` | `Content-Length` equals `len(body)` and there is no `Transfer-Encoding: chunked` |

### 3.5 Status mapping: `message_for_status` (§2.1)

Parameterize one test over this table. Every result must be one of the constants and never empty.

| ID | Status | Expected |
|---|---|---|
| UT-MSG-01 | 401 | `MSG_SESSION_EXPIRED` |
| UT-MSG-02 | 403 | `MSG_FORBIDDEN` |
| UT-MSG-03 | 413 | `MSG_TOO_LARGE` |
| UT-MSG-04 | 400, 415, 422 | `MSG_REJECTED` |
| UT-MSG-05 | 404, 405, 409, 418, 429 | `MSG_GENERIC_FAILURE` |
| UT-MSG-06 | 500, 502, 503, 504, 599 | `MSG_SERVER_ERROR` |
| UT-MSG-07 | 302 (a redirect that was not followed) | `MSG_GENERIC_FAILURE` |

### 3.6 Shared helper and configuration (NFR-5, FR-6.6)

| ID | Scenario | Expected |
|---|---|---|
| UT-COM-01 | The authenticated POST helper sends the given headers, body and timeout | Matches what `requests.post` receives |
| UT-COM-02 | The helper on a `RequestException` | Returns `None`. Logs at `WARNING` with the action name and the exception **type** only |
| UT-COM-03 | The helper never logs headers or the body | `caplog` has no `Authorization`, `TOKEN` or body bytes |
| UT-COM-04 | `post_json` is unchanged | `test_signup_api.py` and `test_login_api.py` pass without edits |
| UT-CFG-01 | `API_URL=http://host:8000` | `UPLOAD_URL == 'http://host:8000/api/upload'` |
| UT-CFG-02 | `API_URL=http://host:8000/` | No double slash |
| UT-CFG-03 | `API_URL=http://host:8000/base` | `.../base/api/upload` |
| UT-CFG-04 | `UPLOAD_TIMEOUT` not set | `60.0` |
| UT-CFG-05 | `UPLOAD_TIMEOUT=120` | `120.0` |
| UT-CFG-06 | `UPLOAD_TIMEOUT=abc`, `0` or `-5` | Raises `ConfigError` with a message that names `UPLOAD_TIMEOUT` |
| UT-CFG-07 | `UPLOAD_TIMEOUT` is independent of `REQUEST_TIMEOUT` | Changing one does not change the other |

## 4. UI Tests (NiceGUI `User` fixture)

Unless stated otherwise, every test uses `upload_user`, with `fake_post` patched and files picked through `pick_files`.

### 4.1 Access and rendering

| ID | Traces to | Steps | Expected |
|---|---|---|---|
| UI-U01 | AC-1, FR-2.3 | Open `/upload` | You see `Upload documents`, the subtitle, the picker, the accepted-types hint, `No files selected yet.` and a **disabled** `Upload` button |
| UI-U02 | FR-1.3 | Open `/upload` | The page title is `Upload Documents \| Decision Intelligence` |
| UI-U03 | AC-2, FR-1.4 | `anon_upload_user` opens `/upload` | You see `Login stub`. No element marked `upload-card` exists. No request is sent |
| UI-U04 | FR-1.4 | `app.storage.user['access_token'] = ''` | Redirected to `/login` (an empty token counts as missing) |
| UI-U05 | §5 | Open `/upload` | Each marker (`upload-card`, `file-picker`, `selection-errors`, `file-list`, `file-totals`, `upload-progress`, `upload-error`, `clear-all`, `upload-submit`) matches exactly one element |
| UI-U06 | FR-2.1 | Open `/upload` | The header shows `Decision Intelligence`, and a left drawer is present |
| UI-U07 | FR-3.2 | Inspect the picker | It is `multiple`, has `auto-upload`, has `accept=.txt,.pdf,.xls,.xlsx`, has `hide-upload-btn`, and `max-file-size`/`max-files` match the constants |
| UI-U08 | FR-2.3 | Open `/upload` | The hint text shows the limits taken from the constants (patch a constant and check the hint changes) |
| UI-U09 | FR-6.4, FR-7.3 | Open `/upload` | The progress bar and the upload error are hidden. The selection-error area is empty |
| UI-U10 | §5 | Inspect classes | The card has `max-w-2xl` and `flat`. Upload has `bg-blue-600`. Clear all has `bg-gray-100`. Both buttons have `w-full sm:w-auto` and `unelevated no-caps` |

### 4.2 Selecting files and button state

| ID | Traces to | Steps | Expected |
|---|---|---|---|
| UI-U11 | AC-3 | `pick_files(txt, pdf, xlsx)` | Three `file-row` elements in selection order. The button reads `Upload 3 files` and is enabled |
| UI-U12 | FR-5.2 | Pick one file | The button reads `Upload 1 file` |
| UI-U13 | FR-4.5 | Pick `pdf_file` | The row shows `report.pdf`, its size from `format_size`, and the `picture_as_pdf` icon. The TXT, XLS and XLSX rows show `description`, `table_chart` and `table_chart` |
| UI-U14 | FR-4.5 | Pick two files | The totals read `2 files · <total>` |
| UI-U15 | AC-4 | Pick `notes.docx` | No row is added. The `selection-errors` area shows the unsupported-type message. The button stays disabled |
| UI-U16 | AC-5 | Pick `a.pdf` and `b.png` in one selection | `a.pdf` is listed. One error mentions `b.png`. The button is enabled |
| UI-U17 | AC-6 | Pick `REPORT.XLSX` | Accepted and listed |
| UI-U18 | AC-7 | Pick an empty file, then a file of `MAX_FILE_SIZE_BYTES + 1` bytes | Each is rejected with its FR-3.5 message |
| UI-U19 | AC-7 | Pick 10 files, then an 11th | The 11th is rejected with the count message. 10 rows remain |
| UI-U20 | FR-3.5 | Pick `a.pdf`, then `a.pdf` again | One row only, plus the duplicate message |
| UI-U21 | FR-3.6 | One selection with three invalid files | Three error labels are shown, grouped together |
| UI-U22 | FR-3.6 | An invalid selection, then a new valid selection | The earlier selection errors are cleared |
| UI-U23 | FR-3.6 | Fire `reject_files(user, 'huge.pdf')` (client-side rejection) | A matching rejection message appears. The list is unchanged |
| UI-U24 | AC-9, FR-4.6 | Pick one file, then click its `file-remove` | The list shows `No files selected yet.`. The button is disabled. The totals are gone |
| UI-U25 | FR-4.6 | Pick `a.pdf`, remove it, pick `a.pdf` again | Accepted. No duplicate error, because the picker was reset |
| UI-U26 | FR-4.6 | Pick three files and remove the middle one | The other two stay, in their original order |
| UI-U27 | FR-4.7 | Pick files, then click `clear-all` | The list is empty, the selection errors are cleared, and the button is disabled |
| UI-U28 | FR-4.7 | Open with no files | `clear-all` is disabled |
| UI-U29 | FR-4.5 | Remove button | Has `aria-label="Remove report.pdf"` |
| UI-U30 | FR-4.2 | Pick a 5 MB file while a `ui.timer` counter runs on the page | The counter keeps ticking during encoding, so the event loop is not blocked. The file appears in the list |

### 4.3 Upload, busy state and progress

| ID | Traces to | Steps | Expected |
|---|---|---|---|
| UI-U31 | AC-10 | Pick txt, pdf and xlsx, then click Upload | `fake_post.calls` has one entry: `UPLOAD_URL`, the Bearer header, and a decoded body `{"files": [...]}` in selection order. Every `content` decodes to the original bytes |
| UI-U32 | AC-11, FR-6.3 | `fake_post.hold()`, click Upload, `await fake_post.wait_started()` | Upload is visible but disabled, has the `loading` prop and the text `Uploading…`. The picker, every Remove button and Clear all are disabled. `upload-progress` is visible |
| UI-U33 | AC-12, FR-6.2 | While held, click Upload 3 more times, then release | `len(fake_post.calls) == 1` |
| UI-U34 | FR-6.2 | While held, call `element(user, 'upload-submit').enable()` and click | Still one call. The guard is in the handler, not only in the button state |
| UI-U35 | FR-6.4 | `chunk_delay=0.02` and a body of about 200 KB | Sampled every 50 ms, the bar's value goes from 0 to 1 and never goes down. The label shows `Uploading… N%` with N increasing |
| UI-U36 | FR-6.4 | After the body is fully drained but before the response arrives (hold after draining) | Bar value is `1.0`. The label reads `Processing…` |
| UI-U37 | FR-6.4 | Run each outcome: success, 500, ConnectionError, an unexpected exception | Afterwards the progress timer is inactive (`timer.active is False`, or the timer is deleted). No timer callbacks run after the outcome |
| UI-U38 | FR-6.4 | A worker thread reports progress | No UI element is changed from the worker thread. Check by wrapping `on_progress` and asserting it only writes the shared value |

### 4.4 Success

| ID | Traces to | Steps | Expected |
|---|---|---|---|
| UI-U39 | AC-13, FR-7.1 | Respond 200 | You see `Chatbot stub` |
| UI-U40 | FR-7.1 | Respond 201 with an empty body, then 204 | Redirected to `/chatbot` in each case |
| UI-U41 | FR-7.1 | Hold a 200, release it, and inspect just before navigation | The button is still disabled and the bar shows 100% |
| UI-U42 | FR-7.1 | After success | The page's file list is empty. Check through a test hook or by inspecting the state object |
| UI-U43 | FR-7.1 | After success | No `ui.notify` was shown |

### 4.5 Errors

| ID | Traces to | Steps | Expected |
|---|---|---|---|
| UI-U44 | AC-14, FR-7.3 | Respond 500 | `MSG_SERVER_ERROR` shows in `upload-error`. You stay on `/upload`. All rows are still there. Upload is enabled and labelled `Upload N files`. The bar is hidden. The picker, Remove buttons and Clear all are enabled |
| UI-U45 | AC-14 | Respond 413 | `MSG_TOO_LARGE`, files kept |
| UI-U46 | AC-14 | Respond 400, 415 and 422 (parameterized) | `MSG_REJECTED` |
| UI-U47 | §2.1 | Respond 403 | `MSG_FORBIDDEN`. The session is **not** cleared |
| UI-U48 | §2.1 | Respond 429 | `MSG_GENERIC_FAILURE` |
| UI-U49 | AC-14 | Raise `ConnectionError`, then raise `Timeout` | `MSG_CONNECTION_ERROR`, files kept |
| UI-U50 | AC-15, FR-7.2 | Respond 401 | `app.storage.user` has no `access_token`, `token_type` or `username`. A notification with `MSG_SESSION_EXPIRED` was shown. You see `Login stub` |
| UI-U51 | AC-16 | Respond 400 `{"error": "Virus found in report.pdf", "message": "..."}` | Only `MSG_REJECTED` is visible. `Virus found` is not on the page |
| UI-U52 | FR-7.5 | Patch `submit_upload` on the page module to raise `RuntimeError('boom')` | `MSG_GENERIC_FAILURE` is shown. `boom` is not visible. The form is usable again and the timer is stopped |
| UI-U53 | AC-17, FR-7.4 | After a 500, pick another file | The upload error is hidden |
| UI-U54 | FR-7.4 | After a 500, remove a file; and separately, click Clear all | The error is hidden in both cases |
| UI-U55 | FR-7.4 | After a 500, click Upload again with a held response | The old error is hidden while the new attempt is in flight |
| UI-U56 | FR-7.3 | Trigger any error | `upload-error` is inside `upload-card`, above the action row. It has class `text-red-600` and the props `role=alert` and `aria-live=polite` |
| UI-U57 | — | Respond 500, then retry and respond 200 | Two calls with the same body. The second attempt redirects. No error is left over |

## 5. Integration Test Scenarios

These tests run the frontend against a **real HTTP server** instead of a patched `requests.post`. They check that the URL, headers, `Content-Length`, the streamed body, the timeouts and the response handling all work over a real socket. This is the only place where the `ProgressBody` streaming is tested end to end.

### 5.1 Setup

- **Stub backend.** Extend the integration stub server from test spec 02 §5.1 with `POST /api/upload`. The stub records the method, path, query string, headers and the **raw body bytes**. It parses the body as JSON and checks the `Authorization` header against `TOKEN`.
- **Configurable behaviour.** `stub.behave(...)` controls:
  - the status and body,
  - a delay before reading the body,
  - a delay after reading the body,
  - reading the body slowly (for example 64 KB/s),
  - closing the connection part-way through,
  - a maximum body size (respond `413` above it).
- **Point the frontend at the stub.** Set `API_URL` (and `UPLOAD_TIMEOUT` where needed), then reload `frontend.config` and `upload_api`. Restore them afterwards.
- **Real backend.** When `src/` implements `POST /api/upload`, rerun INT-U01..U06 against `src.main:app` with a test MongoDB.

### 5.2 Scenarios

| ID | Scenario | Stub behaviour | Expected |
|---|---|---|---|
| INT-U01 | Happy path, API level | 200 | `submit_upload` returns `ok=True`. The stub saw `POST /api/upload`, `Content-Type: application/json`, `Authorization: Bearer TOKEN`, an empty query string, a `Content-Length` equal to the bytes received, and no chunked encoding |
| INT-U02 | Byte-exact round-trip | 200 | For every sample file (txt, pdf, xls, xlsx and a 5 MB blob), `b64decode(stub_body.files[i].content)` equals the original bytes, and `size` matches |
| INT-U03 | Happy path, UI level | 200 | With the `User` fixture and no `fake_post`: pick four files and click Upload. You reach `Chatbot stub`. The stub received four files in order |
| INT-U04 | Progress against a real socket | The stub reads slowly (256 KB/s), body about 2 MB | The UI bar takes at least 3 different values between 0 and 1 and ends at 1. `Processing…` is shown while the stub delays its response after reading |
| INT-U05 | Token rejected | 401 | Session cleared, redirected to `Login stub` |
| INT-U06 | Server-side size limit | Stub limit 1 MB, upload 2 MB → 413 | `MSG_TOO_LARGE`, files kept |
| INT-U07 | Validation error | 422 FastAPI-style `{"detail": [...]}` | `MSG_REJECTED` |
| INT-U08 | Server crash | 500, `text/plain` | `MSG_SERVER_ERROR`. A non-JSON body causes no parsing error |
| INT-U09 | Slow response beyond the timeout | `UPLOAD_TIMEOUT=1`, response delayed 2 s | `MSG_CONNECTION_ERROR` within about 2 s. The UI recovers and the timer is stopped |
| INT-U10 | Long upload within the timeout | `UPLOAD_TIMEOUT=60`, `REQUEST_TIMEOUT=1`, response takes 3 s | Succeeds. Proves the upload uses `UPLOAD_TIMEOUT`, not `REQUEST_TIMEOUT` |
| INT-U11 | Server down | Point `API_URL` at a free port | `MSG_CONNECTION_ERROR` |
| INT-U12 | Connection dropped mid-body | The stub closes the socket after 100 KB | `MSG_CONNECTION_ERROR`. The bar is hidden. No unhandled exception in the logs |
| INT-U13 | Base URL with a path prefix | `API_URL=http://127.0.0.1:<port>/base/` | The request hits `/base/api/upload` |
| INT-U14 | Unicode file names | 200 | The stub receives `café – 用户.txt` intact |
| INT-U15 | Maximum allowed payload | 10 files totalling exactly `MAX_TOTAL_SIZE_BYTES` | Succeeds. The stub receives about 34 MB. Record the time taken locally (reference for NFR-2) |
| INT-U16 | Event loop stays free | Response delayed 3 s | While the upload is in flight, a second `User` client opens `/upload` and it renders within 1 s (NFR-2) |
| INT-U17 | Redirect from the API | 307 to `/api/v2/upload` | Record the behaviour: with a 307, `requests` sends the body again, but a `ProgressBody` that has already been read is empty. Expect either a correct resend or a clean failure, never a silent empty upload (Open Question 4) |
| INT-U18 | Full flow, once the backend exists | Real `src.main:app` + test DB | Sign up, log in, reach `/upload`, upload one file of each type, reach `/chatbot`. The documents are stored in the DB with their original bytes |

### 5.3 Manual end-to-end checks (NFR-1, NFR-2, NFR-4)

| ID | Check | Expected |
|---|---|---|
| MAN-U01 | View `/upload` at 360, 768 and 1440 px with 10 files that have 120-character names | No horizontal scroll. Names are truncated with a tooltip. The action row stacks on mobile with Upload first (AC-19) |
| MAN-U02 | Use only the keyboard: Tab to the picker and open it with Enter/Space; Tab to a Remove button; Clear all; Upload | Everything can be reached and used. Focus is visible |
| MAN-U03 | Use a screen reader (NVDA or VoiceOver) to select an invalid file, then cause an upload error | Both errors are announced. The progress bar's value is announced |
| MAN-U04 | Drag and drop several files from Explorer or Finder, including a `.docx` | Valid files are added. The `.docx` is rejected with a message |
| MAN-U05 | Choose "All files" in the OS dialog and pick a `.png` | Rejected by the Python check (FR-3.3) |
| MAN-U06 | Upload a 10 MB PDF on a throttled connection (DevTools "Slow 3G" between the browser and NiceGUI, and a slow backend) | The bar moves smoothly, then shows `Processing…`. The page stays responsive |
| MAN-U07 | Run a Lighthouse accessibility audit on `/upload` | No contrast, label or ARIA failures |
| MAN-U08 | Open `/upload` in two tabs, select different files in each, and upload from one | The other tab's list is unaffected (page-local state, FR-4.4) |

## 6. Security Tests

`tests/security/test_upload_security.py`. Unless stated otherwise, `caplog` captures at `DEBUG` for the whole flow, and every flow is run for these outcomes: success, 400, 401, 413, 500, `ConnectionError`, `Timeout` and an unexpected exception.

### 6.1 Data leakage

| ID | Traces to | Test | Expected |
|---|---|---|---|
| SEC-U01 | NFR-3, AC-18 | Upload `txt_file` and `pdf_file` | No log record (message, args or `exc_text`) contains `DOC_SENTINEL`, the Base64 of either file, or any 64-character slice of that Base64 |
| SEC-U02 | NFR-3, AC-18 | Every flow | `TOKEN` is in no log record |
| SEC-U03 | AC-18 | Every flow. Collect all label, notification, tooltip and prop text in the DOM | No `DOC_SENTINEL`, Base64 content or `TOKEN` |
| SEC-U04 | FR-4.4 | After picking files, and again after each outcome | `app.storage.user` keys are a subset of `{access_token, token_type, username}`. `app.storage.general`, `app.storage.browser` and `app.storage.tab` hold no file data. No stored value contains `DOC_SENTINEL` or Base64 content |
| SEC-U05 | FR-4.4 | Static check: `grep -n "app.storage\|localStorage\|sessionStorage" frontend/pages/upload.py frontend/services/upload_*.py` | Only reads of the auth keys and `clear_auth_session()`. No writes |
| SEC-U06 | NFR-3 | Watch the file system (a `tmp_path` working directory, and NiceGUI's storage path) during a 1 MB upload | No new file contains `DOC_SENTINEL` or the Base64 content |
| SEC-U07 | NFR-3 | Successful upload log record | Level `INFO`. It contains the file count, the total size and the extensions. It contains no content and no token |
| SEC-U08 | NFR-3 | Failed upload log record | Level `WARNING`. It contains the status code. It contains no response body |
| SEC-U09 | FR-7.5 | `ConnectionError("HTTPConnectionPool(host='internal-files', port=8000)…")` | `internal-files` is in neither the UI nor the logs. Logs record only the exception type name |
| SEC-U10 | AC-16 | A 500 body containing a Python traceback, and a 400 body that echoes `DOC_SENTINEL` | Neither is shown in the UI |
| SEC-U11 | FR-4.3 | `repr()`, `str()` and an f-string of `EncodedFile`, `UploadResult` and a list of `EncodedFile` | No Base64 content or `DOC_SENTINEL` |
| SEC-U12 | NFR-3 | Force an exception inside the upload handler while files are selected, with `logger.exception` captured | The traceback's local-variable dumps (if any formatter adds them) contain no Base64 content. The handler logs only the type name |

### 6.2 Token handling and access control

| ID | Traces to | Test | Expected |
|---|---|---|---|
| SEC-U13 | FR-6.1 | Inspect the `requests.post` call | The token appears only in `headers['Authorization']`. The URL has no `?`. There is no `params=`, and the token is not in the body |
| SEC-U14 | FR-1.4 | Open `/upload` with no token | No upload UI is built and no file handler is registered. Calling the picker's upload handler directly (a tampered client) has no effect |
| SEC-U15 | FR-1.4 | Open `/upload?access_token=TOKEN` with no session token | Still redirected to `/login`. Tokens in the query string are ignored |
| SEC-U16 | FR-7.2 | 401 | All three auth keys are removed. Reopening `/upload` afterwards redirects to `/login` |
| SEC-U17 | FR-7.2 | 403 | The session is kept (only a 401 logs the user out) |
| SEC-U18 | Session isolation | User A has a token and picks files. User B opens `/upload` in a fresh client | B is redirected to `/login` and never sees A's files |
| SEC-U19 | Session isolation | A and B are both logged in with different tokens and upload at the same time | Each request carries its own user's token |
| SEC-U20 | Token change mid-session | Pick files, replace `app.storage.user['access_token']` with `TOKEN2`, then upload | The request uses `TOKEN2`. The token is read when Upload is clicked, not when the page loads |

### 6.3 Input handling and injection

| ID | Traces to | Test | Expected |
|---|---|---|---|
| SEC-U21 | NFR-3 (XSS) | Pick `<img src=x onerror=alert(1)>.pdf` and `<script>alert(1)</script>.txt` | Both names show as plain text in the rows, tooltips and messages. No `img` or `script` element is created |
| SEC-U22 | NFR-3 (XSS) | Pick `"><b>x</b>.docx` (rejected) | The rejection message shows the literal text |
| SEC-U23 | NFR-3 | Static check: `grep -n "ui.html\|ui.markdown" frontend/pages/upload.py` | No matches |
| SEC-U24 | FR-3.3 | Pick `evil.exe` through `pick_files`, skipping the `accept` filter | Rejected in Python. It is never encoded or sent |
| SEC-U25 | FR-3.3 | Pick `evil.exe` but have the simulated browser report `content_type='application/pdf'` | Rejected. The extension decides, not the browser's MIME type |
| SEC-U26 | FR-3.1 | Pick `shell.php.txt`, a polyglot (PDF header with HTML inside) | Accepted as `.txt`/`.pdf` and sent unchanged. Content inspection is the backend's job (out of scope) |
| SEC-U27 | Path traversal | Pick `../../etc/passwd.txt` and `..\\..\\win.ini.txt` | The frontend accepts the name as text and sends it unchanged. It is never used as a file system path. The backend spec must sanitise it (record this in Open Question 5) |
| SEC-U28 | Header injection | `token_type` is `"Bearer\r\nX-Evil: 1"` in storage | The request does not send an `X-Evil` header (`requests` rejects it, or the client normalises it to `Bearer`). Record the behaviour |
| SEC-U29 | FR-6.2 | Hold the request. Click Upload 5 times, and also call the click handler directly 5 times | Exactly one `post` call |
| SEC-U30 | FR-6.3 | While busy, call the Remove and Clear all handlers directly (a tampered client) | The list does not change during the upload. The body that was sent matches the list from when Upload was clicked |
| SEC-U31 | FR-6.1 | Static check: no `localhost`, `127.0.0.1` or `http://` literals in `frontend/pages/upload.py` and `frontend/services/upload_*.py` | No matches |
| SEC-U32 | Resource limits | Fire 50 picker events of `MAX_FILE_SIZE_BYTES` each, very quickly | At most `MAX_FILES` are kept. Memory stays bounded (the rejected files' bytes are released) and the page stays responsive |

## 7. Edge Cases

| ID | Scenario | Expected |
|---|---|---|
| EDGE-U01 | The file is exactly 10 MB | Accepted (UT-VAL-10) |
| EDGE-U02 | The total is exactly 25 MB | Accepted (UT-VAL-12, INT-U15) |
| EDGE-U03 | Exactly 10 files | Accepted. An 11th is rejected |
| EDGE-U04 | A selection that would take the list past 10 files | The first files up to the limit are added, in order. Every file after that gets the count message, shown once and not repeated per file. Record the chosen grouping |
| EDGE-U05 | One selection whose files together go over the total limit | Files are added in order until the next one would exceed 25 MB. That file and any later ones that also don't fit are rejected. A later, smaller file that still fits is accepted |
| EDGE-U06 | A 1-byte file | Accepted. Its Base64 is `XX==` (4 characters) |
| EDGE-U07 | A text file with a UTF-8 BOM, a UTF-16 file, and a Windows-1252 file | Sent byte-for-byte. The frontend never decodes text |
| EDGE-U08 | A file whose name has no characters before the extension (`.txt`) | See UT-VAL-07 |
| EDGE-U09 | A 255-character name | Accepted. Truncated in the UI, sent in full |
| EDGE-U10 | Names with emoji, RTL text or combining characters (`résumé.pdf` NFC vs NFD) | Displayed and sent unchanged. Duplicate detection compares names exactly. Record whether NFC and NFD forms are treated as different names |
| EDGE-U11 | Names with spaces, `#`, `%`, `&`, `+`, `;` | Displayed and sent unchanged. No URL encoding inside the JSON body |
| EDGE-U12 | Two files with the same content but different names | Both accepted (duplicates are judged by name only) |
| EDGE-U13 | The same file picked twice in one dialog selection (possible with drag-and-drop) | The first copy is added. The second gets the duplicate message |
| EDGE-U14 | Remove all files while an error from a previous upload is showing | The error clears (FR-7.4). Upload is disabled |
| EDGE-U15 | Pick files, wait for the page's session token to expire on the server, then upload | 401 → redirected to `/login` (FR-7.2). The selected files are lost. Record this as known behaviour |
| EDGE-U16 | The browser tab is closed during an upload | When the response arrives, there is no unhandled exception in the server log, or it is logged at `DEBUG` only. The timer is cleaned up with the client |
| EDGE-U17 | Back button after a successful redirect to `/chatbot` | `/upload` renders empty. Nothing is uploaded again |
| EDGE-U18 | Reload `/upload` with files selected | The list is empty after the reload (page-local state). There is no "resubmit form?" prompt |
| EDGE-U19 | Upload, the server returns 200, but navigation to `/chatbot` fails because the route doesn't exist yet | Shows NiceGUI's 404 page. Record this; it is expected until `/chatbot` is built |
| EDGE-U20 | The progress callback fires after the result has arrived (a late timer tick) | The bar does not reappear and the hidden state is kept |
| EDGE-U21 | An empty `files` list reaches `submit_upload` (for example, Clear all wins a race with Upload) | The handler returns early and no request is sent. The button can't be clicked with an empty list, so this guards a race |
| EDGE-U22 | The NiceGUI-internal transfer fails (the browser can't send the file to the page server) | Quasar's `failed` event shows a selection error. The list is unchanged |
| EDGE-U23 | 2xx with `{"success": false}` in the body | Treated as success (the page uses only the status code, §2.1). Record this as a backend contract risk |
| EDGE-U24 | A 1 MB error response body | The fixed message is shown with no rendering slowdown, because the body is never displayed |
| EDGE-U25 | Pick, upload fails, then pick more files | The error clears. The new files are added after the kept ones |
| EDGE-U26 | Very fast clicks: Upload and Clear all in the same tick | Either the upload goes ahead with the full list, or nothing is sent. Never a partial list (see SEC-U30) |
| EDGE-U27 | Windows-style extension casing and a trailing space from some file managers (`report.PDF `) | Rejected (UT-VAL-08). Record whether trimming should be added (Open Question 2) |

## 8. Open Questions

1. **Signup → upload access (FIX-03).** Spec 01 redirects to `/upload` after signup. If signup does not store a token, the new access guard sends new users to `/login`. Should signup store a token, or should it redirect to `/login`?
2. **Edge-case file names (UT-VAL-07, UT-VAL-08, EDGE-U27).** Should a name made only of an extension (`.pdf`) and names with trailing dots or spaces be rejected (the current assumption), or trimmed?
3. **Case-insensitive duplicates (UT-VAL-17).** Should `a.pdf` and `A.PDF` count as the same file? Windows treats them as one file, Linux as two.
4. **Redirects (INT-U17).** A `ProgressBody` that has been read cannot be sent again. Recommendation: use `allow_redirects=False` and treat any 3xx as `MSG_GENERIC_FAILURE`. Feed this back into the feature spec.
5. **Backend sanitisation (SEC-U26, SEC-U27).** The backend spec must check file names and contents (path traversal, magic bytes). These tests only prove that the frontend sends names unchanged and never uses them as paths.
6. **Simulating uploads (§2.3).** Confirm how the NiceGUI `User` fixture drives `ui.upload` in the installed version. If it cannot, the UI tests in §4.2 call the page's handler directly, and the browser-level behaviour is covered by MAN-U04 and MAN-U05.
7. **Progress sampling (UI-U35, INT-U04).** Timer-based assertions can be flaky on CI. Sample the shared progress value instead of timing wall-clock ticks, and allow at least 3 distinct values rather than an exact sequence.

## 9. Exit Criteria

- **Automated tests:** all UT-*, UI-U*, INT-U01..U17 and SEC-U* tests pass. INT-U18 passes once the backend exists.
- **Regression:** FIX-01..04 are done, and all existing signup and login tests pass (UT-COM-04).
- **Manual checks:** MAN-U01..08 are done and recorded.
- **Coverage:** at least 90% line coverage on `frontend/pages/upload.py`, and at least 95% on `frontend/services/upload_files.py` and `upload_api.py`. 100% branch coverage on `validate_file` and `message_for_status`.
- **Stability:** the progress tests (UI-U35..U37, INT-U04) pass 20 runs in a row (`pytest --count=20` or a loop).
- **Traceability:** every acceptance criterion has at least one passing test:

| AC | Covered by |
|---|---|
| AC-1 | UI-U01, UI-U05, UI-U09 |
| AC-2 | UI-U03, UI-U04, SEC-U14, SEC-U15 |
| AC-3 | UI-U11, UI-U12, UI-U13 |
| AC-4 | UT-VAL-03, UI-U15, MAN-U04 |
| AC-5 | UI-U16 |
| AC-6 | UT-VAL-02, UI-U17 |
| AC-7 | UT-VAL-09..15, UI-U18, UI-U19 |
| AC-8 | UT-ENC-01..07, UI-U31, INT-U02 |
| AC-9 | UI-U24 |
| AC-10 | UT-UAPI-01..08, UI-U31, INT-U01 |
| AC-11 | UI-U32, UI-U35, UI-U36, INT-U04 |
| AC-12 | UI-U33, UI-U34, SEC-U29 |
| AC-13 | UI-U39, UI-U40, INT-U03 |
| AC-14 | UT-UAPI-13..21, UI-U44..U49, INT-U06..U12 |
| AC-15 | UT-UAPI-12, UI-U50, INT-U05, SEC-U16 |
| AC-16 | UT-UAPI-18, UI-U51, SEC-U10 |
| AC-17 | UI-U53, UI-U54 |
| AC-18 | SEC-U01..U12 |
| AC-19 | MAN-U01 |
