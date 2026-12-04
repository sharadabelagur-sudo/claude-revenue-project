# Test Spec 02: Login Page UI

| Field | Value |
|---|---|
| Feature spec | [02-login-page-ui.md](02-login-page-ui.md) |
| Related test spec | [01-signup-page-test-ui.md](01-signup-page-test-ui.md) (same layout, fixtures and conventions) |
| Scope | Frontend `/login` page (NiceGUI), its API client, shared helpers touched by the refactor, and config |
| Test framework | `pytest`, `pytest-asyncio`, NiceGUI `User` fixture (`nicegui.testing.user_plugin`) |
| Status | Draft |

## 1. Purpose

This document defines the tests that prove the login page meets the feature spec. Every test case traces back to a functional requirement (FR), non-functional requirement (NFR) or acceptance criterion (AC) in [02-login-page-ui.md](02-login-page-ui.md).

The login page differs from signup in four ways that need dedicated tests:

1. **Fixed error messages.** The server's error text is never shown (§2.1, AC-12).
2. **Different field handling after an error.** Invalid credentials clear and refocus the password; server and network errors keep both fields (FR-7.3, FR-7.4).
3. **Token storage.** A returned access token is stored in `app.storage.user` and never leaks (FR-6.2, AC-16).
4. **Shared-helper refactor.** Helpers move out of `signup_api.py`, so signup needs regression tests (NFR-5).

## 2. Test Setup

### 2.1 Units under test

These names come from NFR-5 of the feature spec. If the implementation uses different names, update this table.

| Unit | Location | Responsibility |
|---|---|---|
| `is_form_valid(username, password) -> bool` | `frontend/services/validation.py` | Shared validation rules (FR-4.1). Already tested in `test_signup_validation.py`. |
| `submit_login(username, password) -> LoginResult` | `frontend/services/login_api.py` | POST to `config.LOGIN_URL` and map the outcome to a result. Never raises on network errors. |
| `message_for_status(status_code) -> str` | `frontend/services/login_api.py` | Maps a status code to the fixed message in §2.1. |
| `LoginResult` | `frontend/services/login_api.py` | Frozen dataclass: `ok`, `error`, `status_code`, `access_token`. Its `repr` hides the token. |
| `MSG_INVALID_CREDENTIALS`, `MSG_SERVER_ERROR`, `MSG_CONNECTION_ERROR`, `MSG_GENERIC_FAILURE` | `frontend/services/login_api.py` (or shared module) | User-facing strings. Tests assert on these constants, not on copied literals. |
| `LOGIN_PATH`, `LOGIN_URL` | `frontend/config.py` | Endpoint built from `API_URL`. |
| `login_page()` / `login_heading()` / `login_form()` | `frontend/pages/login.py` | UI composition and event wiring. |
| Shared module (e.g. `frontend/services/api_common.py`) | `frontend/services/` | Whatever helpers move out of `signup_api.py`. |

Expected messages (from §2.1 of the feature spec):

| Constant | Text |
|---|---|
| `MSG_INVALID_CREDENTIALS` | `Invalid username or password.` |
| `MSG_SERVER_ERROR` | `Something went wrong. Please try again later.` |
| `MSG_CONNECTION_ERROR` | `Unable to reach the server. Please check your connection and try again.` |
| `MSG_GENERIC_FAILURE` | `Login failed. Please try again.` |

### 2.2 Test layout

```
tests/
  conftest.py                    # extend: LOGIN_URL, login_user fixture, STORAGE_SECRET
  unit/
    test_login_api.py            # new
    test_login_messages.py       # new: message_for_status
    test_config.py               # extend: LOGIN_URL cases
    test_signup_api.py           # unchanged; regression for the refactor
    test_error_extraction.py     # unchanged; regression for the refactor
  ui/
    test_login_page.py           # new
  integration/
    __init__.py                  # new
    conftest.py                  # new: stub backend server fixture
    test_login_flow.py           # new
  security/
    test_login_security.py       # new
```

### 2.3 Fixtures and mocking rules

Follow the rules in test spec 01 §2.3. These additions and changes are needed:

- **Reuse `FakePost` and `fake_post`.** They already patch the `requests` module object (not a dotted path), so they work for `login_api` without changes.
- **Parameterize `make_response`.** It currently hard-codes `response.url = SIGNUP_URL`. Add a `url=` keyword (default `SIGNUP_URL`) so login tests can pass `LOGIN_URL`. Existing callers stay valid.
- **Add `LOGIN_URL`** to `conftest.py`: `LOGIN_URL = f'{TEST_API_URL}/api/login'`.
- **Add a `login_user` fixture.** It mirrors `signup_user`: it registers stub `/upload` and `/signup` pages only if they don't already exist, then opens `/login`. The `/upload` stub renders `Upload stub`. When the real `/signup` page is registered, tests assert on its heading `Create an account`.
- **Set `STORAGE_SECRET`.** `app.storage.user` needs `storage_secret`. Set `os.environ['STORAGE_SECRET'] = 'test-storage-secret'` before importing `frontend`, next to `API_URL`. During implementation, check whether the NiceGUI user plugin supplies its own storage secret; if so, record it here.
- **Use sentinel values.** Every test uses the password `S3cr3t-P@ss!` (existing `PASSWORD`) and the token `TEST.JWT.t0k3n-SENTINEL` (new `TOKEN`). Security tests scan logs, notifications and the DOM for both.
- **Use a standard success body:** `make_response(200, {'access_token': TOKEN, 'token_type': 'bearer'}, url=LOGIN_URL)`.

### 2.4 Commands

```sh
uv run pytest                              # full suite
uv run pytest tests/unit -k login          # login unit tests
uv run pytest tests/ui/test_login_page.py  # login UI tests
uv run pytest tests/integration            # integration (starts a local stub server)
uv run pytest tests/security -v            # all security tests
uv run pytest --cov=frontend --cov-report=term-missing
```

## 3. Unit Tests

### 3.1 Validation reuse (FR-4.1, AC-2, AC-3)

The rules are the same as signup, and UT-VAL-01..11 in test spec 01 already cover `is_form_valid`. Only add the case below, to guard against the login page using a separate validator.

| ID | Scenario | Expected |
|---|---|---|
| UT-LVAL-01 | Static check: `frontend/pages/login.py` imports `is_form_valid` from `frontend.services.validation` | The import is present; the page defines no validator of its own |

### 3.2 API call: `submit_login` (FR-5, FR-6, FR-7)

`requests.post` is faked in every case.

| ID | Scenario | Mock behaviour | Expected |
|---|---|---|---|
| UT-LAPI-01 | Request URL | 200 + token | `post` is called **once** with `http://test-backend:8000/api/login` (== `config.LOGIN_URL`) |
| UT-LAPI-02 | Request body | 200 + token | `json={"username": "alice", "password": PASSWORD}`; there is no `data=` or `params=` |
| UT-LAPI-03 | Username is trimmed | input `"  alice  "` | Body has `"username": "alice"` |
| UT-LAPI-04 | Password is not trimmed | input `"  pw  "` | Body has `"password": "  pw  "` |
| UT-LAPI-05 | Timeout | 200 | `timeout=config.REQUEST_TIMEOUT` |
| UT-LAPI-06 | Success with token | 200 `{"access_token": TOKEN, "token_type": "bearer"}` | `ok=True`, `access_token=TOKEN`, `error=None`, `status_code=200` |
| UT-LAPI-07 | Success, 201 | 201 + token | `ok=True` |
| UT-LAPI-08 | Success with no token | 200 `{}` | `ok=True`, `access_token=None` (FR-6.2) |
| UT-LAPI-09 | Success with a non-JSON body | 200, `text="OK"` | `ok=True`, `access_token=None`, no exception |
| UT-LAPI-10 | Success with an empty body | 204 | `ok=True`, `access_token=None`; JSON parsing is never attempted |
| UT-LAPI-11 | Success with a non-string token | 200 `{"access_token": 123}` | `ok=True`, `access_token=None`; non-string tokens are ignored |
| UT-LAPI-12 | Success with an empty-string token | 200 `{"access_token": ""}` | `ok=True`, `access_token=None` |
| UT-LAPI-13 | 401 | 401 `{"detail": "Incorrect password"}` | `ok=False`, `error=MSG_INVALID_CREDENTIALS`, `status_code=401` |
| UT-LAPI-14 | 403 | 403 | `error=MSG_INVALID_CREDENTIALS` |
| UT-LAPI-15 | 400 | 400 `{"message": "Bad"}` | `error=MSG_INVALID_CREDENTIALS`; the server text is **ignored** |
| UT-LAPI-16 | 404 (unknown user) | 404 `{"detail": "User not found"}` | `error=MSG_INVALID_CREDENTIALS` |
| UT-LAPI-17 | 422 | 422 `{"detail": [{"msg": "field required"}]}` | `error=MSG_INVALID_CREDENTIALS` |
| UT-LAPI-18 | 429 | 429 | `error=MSG_GENERIC_FAILURE` |
| UT-LAPI-19 | 500 | 500, HTML body | `error=MSG_SERVER_ERROR` |
| UT-LAPI-20 | 503 | 503 | `error=MSG_SERVER_ERROR` |
| UT-LAPI-21 | Connection refused | raises `requests.ConnectionError` | `ok=False`, `error=MSG_CONNECTION_ERROR`; not re-raised |
| UT-LAPI-22 | Timeout | raises `requests.Timeout` | `error=MSG_CONNECTION_ERROR` |
| UT-LAPI-23 | Other request exception | raises `requests.RequestException` | `error=MSG_CONNECTION_ERROR` |
| UT-LAPI-24 | Failure results carry no token | Any non-2xx, even if the body contains `access_token` | `access_token=None` |
| UT-LAPI-25 | Result object | Construct `LoginResult(ok=True, access_token=TOKEN)` | It is frozen (assignment raises `FrozenInstanceError`); `repr()` does **not** contain `TOKEN` |

### 3.3 Status mapping: `message_for_status` (§2.1)

Parameterize one test over the table below. Every result must be one of the four constants and never empty.

| ID | Status | Expected constant |
|---|---|---|
| UT-MSG-01 | 400 | `MSG_INVALID_CREDENTIALS` |
| UT-MSG-02 | 401 | `MSG_INVALID_CREDENTIALS` |
| UT-MSG-03 | 403 | `MSG_INVALID_CREDENTIALS` |
| UT-MSG-04 | 404 | `MSG_INVALID_CREDENTIALS` |
| UT-MSG-05 | 422 | `MSG_INVALID_CREDENTIALS` |
| UT-MSG-06 | 405, 409, 418, 429 | `MSG_GENERIC_FAILURE` |
| UT-MSG-07 | 500, 502, 503, 504, 599 | `MSG_SERVER_ERROR` |
| UT-MSG-08 | 302 (a final 3xx that was not followed) | `MSG_GENERIC_FAILURE` |
| UT-MSG-09 | Message text | `MSG_INVALID_CREDENTIALS == 'Invalid username or password.'` (the exact wording from the user story) |

### 3.4 Configuration (FR-5.3)

Extend `tests/unit/test_config.py`.

| ID | Scenario | Expected |
|---|---|---|
| UT-LCFG-01 | `API_URL=http://host:8000` | `LOGIN_URL == 'http://host:8000/api/login'` |
| UT-LCFG-02 | `API_URL=http://host:8000/` | `LOGIN_URL == 'http://host:8000/api/login'` (no double slash) |
| UT-LCFG-03 | `API_URL=http://host:8000/base` | `LOGIN_URL == 'http://host:8000/base/api/login'` |
| UT-LCFG-04 | `LOGIN_PATH` constant | Equals `'/api/login'` |
| UT-LCFG-05 | `API_URL` unset | `ConfigError` (existing behaviour; covers login too) |
| UT-LCFG-06 | `STORAGE_SECRET` unset when the app starts | The app fails fast with a clear error naming `STORAGE_SECRET`, or the behaviour is recorded per §8 open question 2 |

### 3.5 Refactor regression (NFR-5)

| ID | Check | Expected |
|---|---|---|
| UT-REG-01 | Run `tests/unit/test_signup_api.py`, `test_error_extraction.py` and `tests/ui/test_signup_page.py` unchanged after the refactor | All pass |
| UT-REG-02 | The public names in `signup_api` (`submit_signup`, `extract_error_message`, `SignupResult`, `MSG_*`) still import | No `ImportError` |
| UT-REG-03 | Static check: no function body is duplicated between `signup_api.py` and `login_api.py` | Shared logic lives in one module only |

## 4. UI Tests (NiceGUI `User` fixture)

Each test uses `login_user` with `fake_post` patched.

### 4.1 Rendering and layout

| ID | Traces to | Steps | Expected |
|---|---|---|---|
| UI-L01 | AC-1, FR-3.1 | Open `/login` | You see `Log in`, `Welcome back. Sign in to continue.`, the Username and Password inputs, the `Log In` button and the `Sign up` link |
| UI-L02 | FR-1.3 | Open `/login` | Page title is `Log In \| Decision Intelligence` |
| UI-L03 | FR-3.5 | Open `/login` | Each marker (`login-card`, `username`, `password`, `login-error`, `login-submit`, `signup-link`) matches exactly one element |
| UI-L04 | FR-2.1 | Open `/login` | The header shows `Decision Intelligence`; there is no left drawer |
| UI-L05 | FR-3.2 | Open `/login` | Username input has the `autofocus` and `autocomplete=username` props |
| UI-L06 | FR-3.3, AC-14 | Open `/login` | Password input is type `password` with a toggle button and has `autocomplete=current-password` |
| UI-L07 | FR-7.2 | Open `/login` | The error label exists but is hidden |
| UI-L08 | §5 design rules | Open `/login` | Card classes include `bg-white`, `shadow-sm`, `border-slate-200`, `rounded-lg`, `max-w-sm`, with the `flat` prop. Button classes include `bg-blue-600` and `w-full`, with the `unelevated` prop |

### 4.2 Validation and button state

| ID | Traces to | Steps | Expected |
|---|---|---|---|
| UI-L09 | AC-2 | Open with empty fields | `Log In` is disabled |
| UI-L10 | AC-2 | Type the username only | Disabled |
| UI-L11 | AC-2 | Type the password only | Disabled |
| UI-L12 | AC-2 | Username `"   "` with a password | Disabled |
| UI-L13 | AC-3 | Type both fields | Enabled |
| UI-L14 | FR-4.2 | Type both, then clear the password | Disabled again |

### 4.3 Submission

| ID | Traces to | Steps | Expected |
|---|---|---|---|
| UI-L15 | AC-4 | Fill the fields and click `Log In` | `fake_post.calls` has one entry: `LOGIN_URL`, `json={"username": "alice", "password": PASSWORD}` |
| UI-L16 | AC-5, FR-5.2 | Fill the fields and press Enter in **Password** | Exactly one request |
| UI-L17 | FR-5.2 | Fill the fields and press Enter in **Username** | Exactly one request |
| UI-L18 | AC-6 | Username only, then press Enter in Password | No request |
| UI-L19 | AC-6 | Password only, then press Enter in Password | No request |
| UI-L20 | AC-7, FR-5.4 | `fake_post.hold()`; click; `await fake_post.wait_started()` | Button is disabled with the `loading` prop and the text `Logging in…`; both inputs are disabled |
| UI-L21 | AC-7 | While held: click 3 times and press Enter twice; then release the gate | `len(fake_post.calls) == 1` |

### 4.4 Success

| ID | Traces to | Steps | Expected |
|---|---|---|---|
| UI-L22 | AC-8, FR-6.1 | Return 200 + token | You see `Upload stub` |
| UI-L23 | AC-8, FR-6.2 | Return 200 + token | `app.storage.user['access_token'] == TOKEN`, `['token_type'] == 'bearer'`, `['username'] == 'alice'` |
| UI-L24 | FR-6.2 | Return 200 `{}` | Redirects to `Upload stub`; `access_token` is not in `app.storage.user` |
| UI-L25 | FR-6.1 | Hold a 200 response, release it, and check the button just before navigation | The button is still disabled (busy until navigation) |
| UI-L26 | FR-6.3 | Return 200 + token | No `ui.notify` toast is shown |

### 4.5 Errors

| ID | Traces to | Steps | Expected |
|---|---|---|---|
| UI-L27 | AC-9, FR-7.3 | Return 401 | You see `Invalid username or password.`; you don't see `Upload stub`; the username is still `alice`; the password is `""`; `Log In` is disabled |
| UI-L28 | FR-7.3, NFR-4 | Return 401 | The password input receives focus (the test checks that a focus call or `run_method('focus')` was sent to the password element) |
| UI-L29 | AC-9 | Return 400, 403, 404 and 422 in turn (parameterized) | Same as UI-L27 |
| UI-L30 | AC-10, FR-7.4 | Return 500 | `Something went wrong. Please try again later.`; both values are kept; inputs are enabled; button is enabled |
| UI-L31 | AC-11 | Raise `ConnectionError` | Connection message; both values are kept; you stay on `/login` |
| UI-L32 | AC-11 | Raise `Timeout` | Connection message |
| UI-L33 | §2.1 | Return 429 | `Login failed. Please try again.` |
| UI-L34 | AC-12 | Return 401 `{"message": "User bob does not exist"}` | You see only `Invalid username or password.`; you don't see `does not exist` |
| UI-L35 | AC-13, FR-7.5 | After a 500 error, type one character in Username | The error is hidden |
| UI-L36 | AC-13 | After a 401 error, type in Password | The error is hidden; the button is enabled again |
| UI-L37 | FR-7.2 | Trigger any error | The error label is inside `login-card`, above `login-submit`, with class `text-red-600` and the `role=alert` prop |
| UI-L38 | FR-7.6 | Make `submit_login` raise `RuntimeError('boom')` (patch it on the page module) | You see `MSG_GENERIC_FAILURE`; you don't see `boom`; the form is usable again |
| UI-L39 | — | Return 500, then retry with 200 + token | Redirects; there is only one error state in between and nothing lingers |

### 4.6 Navigation

| ID | Traces to | Steps | Expected |
|---|---|---|---|
| UI-L40 | AC-17, FR-3.4 | Click `Sign up` | You see `Create an account` (the `/signup` page) |

## 5. Integration Test Scenarios

These tests run the frontend against a **real HTTP server** instead of a patched `requests.post`. They prove that the URL, headers, JSON encoding, timeouts and response parsing work together over the network.

### 5.1 Setup

- **Stub backend.** `tests/integration/conftest.py` provides a session-scoped fixture that starts a small FastAPI app with `uvicorn` in a background thread, on a free localhost port. The app exposes `POST /api/login` with configurable behaviour. It is a stand-in until the real backend endpoint exists; at that point, also run these scenarios against the real `src.main:app` (with a test MongoDB or `mongomock`).
- **Record requests.** The stub records each request's method, path, headers, query string and body.
- **Point the frontend at the stub.** Set `API_URL` to the stub's base URL and reload `frontend.config` (and the `login_api` module) so `LOGIN_URL` changes. Restore it afterwards.
- **Choose behaviour per test.** A `stub.behave(...)` setter controls each response:
  - status and body
  - an artificial delay
  - closing the connection

### 5.2 Scenarios

| ID | Scenario | Stub behaviour | Expected |
|---|---|---|---|
| INT-01 | Happy path, API level | 200 `{"access_token": TOKEN, "token_type": "bearer"}` | `submit_login` returns `ok=True` with `TOKEN`. The stub saw `POST /api/login`, `Content-Type: application/json`, an empty query string and body `{"username":"alice","password":PASSWORD}` |
| INT-02 | Happy path, UI level | Same as INT-01 | With the `User` fixture (no `fake_post`): fill the form, press Enter in Password; you land on `Upload stub`; the token is stored |
| INT-03 | Wrong password | 401 `{"detail": "Invalid credentials"}` | The UI shows `Invalid username or password.`; the password is cleared |
| INT-04 | Validation error | 422 FastAPI-style `{"detail": [...]}` | Invalid-credentials message |
| INT-05 | Server crash | 500 `Internal Server Error` (text/plain) | Server-error message; no crash parsing a non-JSON body |
| INT-06 | Slow server beyond the timeout | Delay = `REQUEST_TIMEOUT + 1` s (use `REQUEST_TIMEOUT=1` for this test) | Connection message within about `REQUEST_TIMEOUT` + 1 s; the UI recovers |
| INT-07 | Server down | Stop the stub, or point `API_URL` at an unused port | Connection message |
| INT-08 | Connection reset mid-response | The stub closes the socket without responding | Connection message; no unhandled exception in the logs |
| INT-09 | Redirect | 307 to `/api/v2/login`, which returns 200 + token | `requests` follows the redirect (re-POSTing for a 307); the final 200 counts as success. Document the actual behaviour |
| INT-10 | Base URL with a path prefix | Mount the stub under `/base`; `API_URL=http://127.0.0.1:<port>/base/` | Request hits `/base/api/login` |
| INT-11 | Unicode credentials | 200 | The stub receives `用户` / `pw🔒` intact as UTF-8 JSON |
| INT-12 | Event loop stays free | Delay 2 s | While the login is in flight, a second `User` client can open `/login` and render it within 1 s (NFR-2) |
| INT-13 | Signup then login (when the real backend exists) | Real `src.main:app` + test DB | Sign up `alice` through `/signup`, then log in through `/login`, and land on `/upload`. Then log in with the wrong password and see the invalid-credentials message |

### 5.3 Manual end-to-end checks (NFR-1, NFR-4, AC-15)

| ID | Check | Expected |
|---|---|---|
| MAN-L01 | View `/login` at 360 px, 768 px and 1440 px | Centered; no horizontal scroll; card is full width on mobile and capped on desktop |
| MAN-L02 | Use only the keyboard | Tab order: Username → Password → toggle → Log In → Sign up. Enter in Password submits |
| MAN-L03 | Trigger a 401 with NVDA or VoiceOver running | The error is announced; focus moves to the Password field |
| MAN-L04 | Run Lighthouse accessibility on `/login` | No contrast or label failures |
| MAN-L05 | Use Chrome's password manager: save credentials after a signup, then visit `/login` | The browser offers to fill them in (`current-password`); after autofill, `Log In` becomes enabled (see EDGE-L10) |
| MAN-L06 | Click the toggle repeatedly (AC-14) | The password switches between masked and visible; it is masked again after a reload |

## 6. Security Tests

`tests/security/test_login_security.py`. Unless stated otherwise, `caplog` captures at `DEBUG` across the whole flow.

| ID | Traces to | Test | Expected |
|---|---|---|---|
| SEC-L01 | NFR-3, AC-16 | Run success, 401, 422, 500, ConnectionError and Timeout flows | `PASSWORD` appears in **no** log record (message, args or `exc_text`) |
| SEC-L02 | NFR-3, AC-16 | Success flow | `TOKEN` appears in **no** log record |
| SEC-L03 | AC-16 | Every flow: collect every visible label/notification text in the DOM | Neither `PASSWORD` nor `TOKEN` appears |
| SEC-L04 | AC-12, §2.1 | 401 body `{"message": "Wrong password S3cr3t-P@ss! for alice"}` | The UI shows only `MSG_INVALID_CREDENTIALS` |
| SEC-L05 | NFR-3 (enumeration) | Compare the UI for 401 `{"detail":"User not found"}` with 401 `{"detail":"Wrong password"}`, and for 404 with 401 | The visible text and field state are **identical** in each pair |
| SEC-L06 | NFR-3 | Inspect the `requests.post` call | Credentials are only in `json=`; the URL has no `?`; there is no `params=`, `data=` or `auth=` |
| SEC-L07 | FR-6.2 | After a successful login, inspect the `/upload` URL and the browser-side payload | `TOKEN` is absent from the URL, query string and any element props or attributes sent to the client |
| SEC-L08 | NFR-3 | Static check: `grep -rn "localStorage\|sessionStorage\|app.storage.browser" frontend/pages/login.py frontend/services/login_api.py` | No matches; the token is stored only in `app.storage.user` |
| SEC-L09 | NFR-5 | `LoginResult(ok=True, access_token=TOKEN)`: run `repr()`, `str()` and an f-string on it | `TOKEN` is absent from all three |
| SEC-L10 | NFR-3 | Failed-login log record | Level `WARNING`; contains the status code and the trimmed username; contains no request body |
| SEC-L11 | NFR-3 | Successful-login log record | Level `INFO`; contains the username; contains no token |
| SEC-L12 | FR-7.6 | `ConnectionError("HTTPConnectionPool(host='internal-db', port=8000)…")` | Neither the UI nor the logs contain `internal-db`; the log records only the exception type name |
| SEC-L13 | FR-7.6 | 500 body with a Python traceback | No traceback text in the UI |
| SEC-L14 | XSS | Username `<img src=x onerror=alert(1)>`, then a 401 | Rendered as plain text in the input; no `img` element is created; the error label is `ui.label`, not `ui.html` |
| SEC-L15 | XSS | Static check: `grep -n "ui.html\|ui.markdown" frontend/pages/login.py` | No matches |
| SEC-L16 | FR-5.4 | Hold the request; click 5 times and press Enter 5 times | Exactly one `post` call (double submission is blocked in the handler) |
| SEC-L17 | FR-5.4 | Re-enable the button through `element(...).enable()` while busy (simulating a tampered client), then trigger click | Still only one request: the handler guard is not just the button's disabled state |
| SEC-L18 | FR-5.3 | Static check: grep for `localhost`, `127.0.0.1` or `http://` in `frontend/pages/login.py` and `frontend/services/login_api.py` | No matches |
| SEC-L19 | FR-6.2 | Static check: `storage_secret` in `frontend/main.py` comes from env or config | Not a string literal |
| SEC-L20 | NFR-3 | Open `/login` | The password input is type `password` by default, with no `value` pre-filled from the server |
| SEC-L21 | Session isolation | Two simulated users: A logs in successfully, B opens `/login` in a fresh client | B's `app.storage.user` has no `access_token` |
| SEC-L22 | Failure leaves no token | A logs in successfully, logs out by clearing storage, then a later login attempt fails with 401 | No token is stored after the failed attempt |

## 7. Edge Cases

| ID | Scenario | Expected |
|---|---|---|
| EDGE-L01 | Username with leading and trailing spaces | Trimmed before sending (UT-LAPI-03); the input keeps the user's text unchanged |
| EDGE-L02 | Password with leading and trailing spaces, or spaces only | Valid; sent unchanged (UT-LAPI-04) |
| EDGE-L03 | Username made of only tabs or newlines (pasted) | Invalid; button disabled |
| EDGE-L04 | Unicode username (`josé`, `用户`) and emoji password (`pw🔒`) | Sent intact (INT-11) |
| EDGE-L05 | 10,000-character username and password | No UI freeze; the request is sent; a 4xx response shows the invalid-credentials message |
| EDGE-L06 | Quotes, backslashes or `\n` in either field | JSON is escaped correctly; the stub receives the exact values |
| EDGE-L07 | Username differs only in case (`Alice` vs `alice`) | Sent as typed; the frontend does no case folding |
| EDGE-L08 | Press Enter in Password before the server has received the latest keystroke | The submitted value matches what was typed (no stale value). If NiceGUI's debounce causes a mismatch, record it as a defect |
| EDGE-L09 | Paste credentials instead of typing | Button state updates the same way |
| EDGE-L10 | Browser autofill on page load, with no user interaction yet | Button becomes enabled. If NiceGUI does not see the autofill value until the user interacts, record it as a known limitation (shared with signup EDGE-08) |
| EDGE-L11 | Try to edit the fields during an in-flight request | Not possible: inputs are disabled (UI-L20) |
| EDGE-L12 | 401 error, then the user re-types the password and succeeds | Error clears on input; redirect happens; no stale error |
| EDGE-L13 | Timeout, then retry while the server is back up | The second attempt works; there is no leftover loading state (spinner, label) |
| EDGE-L14 | 2xx with `{"access_token": TOKEN}` but no `token_type` | Success; `token_type` is stored as `bearer` by default, or left absent — record the chosen behaviour |
| EDGE-L15 | 2xx with extra unknown fields | Ignored; success |
| EDGE-L16 | 2xx whose body is a JSON array or string | Success with no token; no exception |
| EDGE-L17 | Error response with a huge body (1 MB) | Fixed message; no slowdown in rendering, because the body is never displayed |
| EDGE-L18 | Client disconnects (tab closed) while the request is in flight | No unhandled exception in the server log when the response arrives and the UI update fails, or the failure is logged at `DEBUG` only |
| EDGE-L19 | Two tabs log in as the same user at once | Both redirect; there are no storage write errors |
| EDGE-L20 | Press Back after a successful redirect | `/login` renders empty; nothing is resubmitted; the password is not restored |
| EDGE-L21 | Navigate to `/login/` or `/Login` | Record NiceGUI's actual behaviour; only `/login` is required |
| EDGE-L22 | Visit `/login` while already logged in | Shows the form (redirecting logged-in users is out of scope); a new login overwrites the stored token |

## 8. Open Questions

1. **Focus assertion (UI-L28):** the NiceGUI `User` simulation may not expose browser focus. If it can't, check that the page sends the focus call to the password input, and confirm the actual focus manually (MAN-L03).
2. **Missing `STORAGE_SECRET` (UT-LCFG-06):** the feature spec doesn't say what happens if it is unset. The recommendation is to fail fast at startup, like `API_URL`. Update the feature spec.
3. **Redirects (INT-09):** should a 3xx from the login API be followed? `requests` follows it by default, and a 302/303 turns the POST into a GET, which would fail. Consider `allow_redirects=False` and treating any 3xx as a generic failure.
4. **Stub vs real backend:** INT-13 is blocked until `POST /api/login` exists in `src/`. Until then, the integration suite runs only against the stub.
5. **Default `token_type` (EDGE-L14):** decide whether to default to `bearer` or leave it unset.

## 9. Exit Criteria

- **Automated tests:** all UT-L*, UI-L*, INT-01..12 and SEC-L* tests pass; INT-13 passes once the backend exists.
- **Regression:** all existing signup tests (spec 01) still pass after the shared-helper refactor (UT-REG-01..03).
- **Manual checks:** MAN-L01..06 are done and recorded.
- **Coverage:** line coverage of at least 90% on `frontend/services/login_api.py` and `frontend/pages/login.py`, and 100% branch coverage on `message_for_status`.
- **Traceability:** every acceptance criterion has at least one passing test:

| AC | Covered by |
|---|---|
| AC-1 | UI-L01, UI-L03 |
| AC-2 | UI-L09..12, UI-L14 |
| AC-3 | UI-L13 |
| AC-4 | UT-LAPI-01..05, UI-L15, INT-01 |
| AC-5 | UI-L16, INT-02 |
| AC-6 | UI-L18..19 |
| AC-7 | UI-L20..21, SEC-L16..17 |
| AC-8 | UT-LAPI-06..12, UI-L22..25, INT-02 |
| AC-9 | UT-LAPI-13..17, UT-MSG-01..05, UI-L27..29, INT-03..04 |
| AC-10 | UT-LAPI-19..20, UI-L30, INT-05 |
| AC-11 | UT-LAPI-21..23, UI-L31..32, INT-06..08 |
| AC-12 | UI-L34, SEC-L04..05 |
| AC-13 | UI-L35..36 |
| AC-14 | UI-L06, SEC-L20, MAN-L06 |
| AC-15 | MAN-L01 |
| AC-16 | SEC-L01..03, SEC-L07, SEC-L09 |
| AC-17 | UI-L40 |
