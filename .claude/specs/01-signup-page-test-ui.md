# Test Spec 01: Signup Page UI

| Field | Value |
|---|---|
| Feature spec | [01-signup-page-ui.md](01-signup-page-ui.md) |
| Scope | Frontend `/signup` page (NiceGUI) and its API-call helpers |
| Test framework | `pytest`, `pytest-asyncio`, NiceGUI `User` fixture (`nicegui.testing.user_plugin`) |
| Status | Draft |

## 1. Purpose

This document defines the tests that prove the signup page meets the feature spec. Every test case traces back to a functional requirement (FR), non-functional requirement (NFR) or acceptance criterion (AC) in the feature spec.

## 2. Test Setup

### 2.1 Assumed units under test

These names come from NFR-5 of the feature spec. If the implementation names them differently, update this section.

| Unit | Location (suggested) | Responsibility |
|---|---|---|
| `is_form_valid(username, password) -> bool` | `frontend/services/validation.py` | Validation rules from FR-4.1. Kept out of the page module so unit tests don't import (and register) the page outside the NiceGUI user simulation. |
| `submit_signup(username, password) -> SignupResult` | `frontend/services/signup_api.py` | POST to `{API_URL}/api/signup`, mapping the outcome to a result object |
| `extract_error_message(response) -> str` | `frontend/services/signup_api.py` | Error-parsing rules from feature spec §2.1 |
| `API_URL`, `REQUEST_TIMEOUT` | `frontend/config.py` | Config loaded from `.env` |
| `signup_page()` / `signup_form()` | `frontend/pages/signup.py` | UI composition and event wiring |

`SignupResult` is assumed to expose `ok: bool` and `error: str | None`.

### 2.2 Test layout

```
tests/
  conftest.py                  # NiceGUI user plugin, env fixtures, stub /upload page
  unit/
    test_signup_validation.py
    test_signup_api.py
    test_error_extraction.py
    test_config.py
  ui/
    test_signup_page.py
  security/
    test_signup_security.py
```

### 2.3 Fixtures and mocking rules

- **Register the plugin.** `conftest.py` sets `pytest_plugins = ['nicegui.testing.user_plugin']`.
- **Never call a real backend.** Patch `requests.post` where the code looks it up (`signup_api` calls `requests.post` at call time). Patch the `requests` module object (`monkeypatch.setattr(requests, 'post', fake)`), not a dotted string: NiceGUI's per-test reset unloads the `frontend` package, which breaks dotted-path resolution.
- **Control the backend URL.** Use `monkeypatch.setenv('API_URL', 'http://test-backend:8000')`. Reload the config module when a test depends on how env values are loaded.
- **Stub the redirect target.** `/upload` doesn't exist yet, so the test suite registers `@ui.page('/upload')`, which shows the label `Upload stub`. Redirect tests then assert on that label.
- **Use one test password.** All tests use the sentinel `S3cr3t-P@ss!` so security tests can scan logs and the UI for it.

### 2.4 Commands

```sh
uv add --dev pytest pytest-asyncio
uv run pytest                          # full suite
uv run pytest tests/unit               # unit tests only
uv run pytest tests/security -v        # security tests
uv run pytest -k "UT-API-03"           # single case, if IDs are in test names/docstrings
```

## 3. Unit Tests

### 3.1 Validation: `is_form_valid` (FR-4.1, AC-2, AC-3)

| ID | Username | Password | Expected |
|---|---|---|---|
| UT-VAL-01 | `alice` | `pw` | `True` |
| UT-VAL-02 | `""` | `pw` | `False` |
| UT-VAL-03 | `alice` | `""` | `False` |
| UT-VAL-04 | `""` | `""` | `False` |
| UT-VAL-05 | `"   "` (spaces only) | `pw` | `False` |
| UT-VAL-06 | `"\t\n"` | `pw` | `False` |
| UT-VAL-07 | `"  alice  "` | `pw` | `True` |
| UT-VAL-08 | `alice` | `"   "` (spaces only) | `True`, because the password is not trimmed |
| UT-VAL-09 | `None` | `pw` | `False`, with no exception |
| UT-VAL-10 | `alice` | `None` | `False`, with no exception |
| UT-VAL-11 | `alice` | `a` (1 character) | `True`, because there is no strength policy (out of scope) |

### 3.2 API call: `submit_signup` (FR-5, FR-6, FR-7)

`requests.post` is mocked in every case.

| ID | Scenario | Mock behaviour | Expected |
|---|---|---|---|
| UT-API-01 | Request URL | 201 | `post` is called once with URL `http://test-backend:8000/api/signup` |
| UT-API-02 | Request body | 201 | `json={"username": "alice", "password": "S3cr3t-P@ss!"}`, passed as `json=`, not `data=` or `params=` |
| UT-API-03 | Username is trimmed | input `"  alice  "` | Body has `"username": "alice"` |
| UT-API-04 | Password is not trimmed | input `"  pw  "` | Body has `"password": "  pw  "` |
| UT-API-05 | Timeout is set | 201 | `timeout=` is passed and equals `REQUEST_TIMEOUT` (10) |
| UT-API-06 | Success, 200 | 200 | `ok=True`, `error=None` |
| UT-API-07 | Success, 201 | 201 | `ok=True` |
| UT-API-08 | Success, 204 with no body | 204, empty body | `ok=True`; the empty body is never parsed as JSON |
| UT-API-09 | 400 | 400 `{"message": "Bad input"}` | `ok=False`, `error="Bad input"` |
| UT-API-10 | 409 duplicate username | 409 `{"message": "Username already exists"}` | `ok=False`, `error="Username already exists"` |
| UT-API-11 | 409 with no readable body | 409, non-JSON | `error="Username is already taken."` |
| UT-API-12 | 422 Pydantic error | 422 `{"detail": [{"msg": "field required"}]}` | `error="field required"` |
| UT-API-13 | 500 | 500 HTML body | `error="Something went wrong. Please try again later."` |
| UT-API-14 | 503 | 503 | Same generic 5xx message |
| UT-API-15 | Connection refused | raises `requests.ConnectionError` | `ok=False`, `error="Unable to reach the server. Please check your connection and try again."` |
| UT-API-16 | Timeout | raises `requests.Timeout` | Same connection message as UT-API-15 |
| UT-API-17 | Other request exception | raises `requests.RequestException` | `ok=False` with the connection message; the exception is not re-raised |
| UT-API-18 | Unexpected non-2xx status (e.g. 418) | 418, no body | `ok=False` with a generic error that is never empty |

### 3.3 Error extraction: `extract_error_message` (feature spec §2.1)

| ID | Status | Body | Expected message |
|---|---|---|---|
| UT-ERR-01 | 400 | `{"message": "A"}` | `A` |
| UT-ERR-02 | 400 | `{"detail": "B"}` | `B` |
| UT-ERR-03 | 400 | `{"message": "A", "detail": "B"}` | `A`, because `message` takes precedence |
| UT-ERR-04 | 422 | `{"detail": [{"msg": "X"}, {"msg": "Y"}]}` | `X` |
| UT-ERR-05 | 422 | `{"detail": []}` | Generic 400/422 message |
| UT-ERR-06 | 422 | `{"detail": [{"loc": ["body"]}]}` (no `msg`) | Generic 400/422 message |
| UT-ERR-07 | 400 | `{"message": ""}` | Generic 400/422 message, never an empty string |
| UT-ERR-08 | 400 | `{"message": null}` | Generic 400/422 message |
| UT-ERR-09 | 400 | `"plain string"` (valid JSON, not an object) | Generic message, with no exception |
| UT-ERR-10 | 400 | `[1, 2]` (JSON list) | Generic message, with no exception |
| UT-ERR-11 | 400 | `<html>…</html>` | Generic message, with no exception |
| UT-ERR-12 | 409 | `{}` | `Username is already taken.` |
| UT-ERR-13 | 500 | `{"message": "Traceback (most recent call last)…"}` | Generic 5xx message, because server internals are never surfaced (FR-7.5) |
| UT-ERR-14 | 400 | `{"message": 123}` (non-string) | Generic message, or `"123"`; it must not raise |

### 3.4 Configuration (FR-5.2)

| ID | Scenario | Expected |
|---|---|---|
| UT-CFG-01 | `API_URL=http://host:8000` | Endpoint is `http://host:8000/api/signup` |
| UT-CFG-02 | `API_URL=http://host:8000/` (trailing slash) | Endpoint is `http://host:8000/api/signup`, with no double slash |
| UT-CFG-03 | `API_URL=http://host:8000/base` (path prefix) | Endpoint is `http://host:8000/base/api/signup` |
| UT-CFG-04 | `API_URL` loaded from a `.env` file, not the shell | Value comes from the `.env` file |
| UT-CFG-05 | `API_URL` unset | The app fails fast with a clear startup error naming `API_URL`; it does not silently fall back to a hard-coded URL. **See §7 open question 1.** |

## 4. UI Tests (NiceGUI `User` fixture)

`submit_signup`, or `requests.post`, is patched in every case.

| ID | Traces to | Steps | Expected |
|---|---|---|---|
| UI-01 | AC-1, FR-1 | Open `/signup` | You see "Create an account", a Username input, a Password input and a "Sign Up" button |
| UI-02 | FR-1.3 | Open `/signup` | Page title is `Sign Up \| Decision Intelligence` |
| UI-03 | AC-2 | Open `/signup` with both fields empty | Sign Up button is disabled |
| UI-04 | AC-2 | Type only the username | Button is disabled |
| UI-05 | AC-2 | Type only the password | Button is disabled |
| UI-06 | AC-3 | Type both fields | Button is enabled |
| UI-07 | FR-4.2 | Type both fields, then clear the username | Button becomes disabled again |
| UI-08 | AC-2 | Username `"   "` with a password | Button is disabled |
| UI-09 | AC-4 | Fill the fields and click Sign Up | `submit_signup` is called once with `("alice", "S3cr3t-P@ss!")` |
| UI-10 | FR-3.4 | Fill the fields and press Enter in the password field | Submits once |
| UI-11 | FR-3.4 | Fields invalid; press Enter | No request is sent |
| UI-12 | AC-5, FR-5.3 | Mock a slow response; click Sign Up; check before it resolves | Button is disabled and shows the loading state; both inputs are disabled |
| UI-13 | AC-6 | Mock success | You see `Upload stub` (redirected to `/upload`) |
| UI-14 | AC-7 | Mock a 409 response | You see "Username is already taken."; you don't see `Upload stub` |
| UI-15 | AC-7, FR-7.3 | Mock a 400 response | Field values stay; inputs are re-enabled; button is enabled |
| UI-16 | AC-8 | Mock `ConnectionError` | You see the connection error message; you stay on `/signup` |
| UI-17 | AC-9, FR-7.4 | After an error, type one character in the username | Error message is no longer visible |
| UI-18 | FR-7.2 | Mock a 400 response | Error label sits inside the card, above the button, with class `text-red-600` |
| UI-19 | FR-3.2 | Open `/signup` | Username input has `autofocus` |
| UI-20 | FR-3.3 | Open `/signup` | Password input is type `password` with a toggle button |
| UI-21 | Design rules §5 | Open `/signup` | Button classes include `bg-blue-600`; card classes include `bg-white`, `border-slate-200` and `max-w-sm` |

### 4.1 Manual / visual checks (NFR-1, NFR-4, AC-10)

| ID | Check | Expected |
|---|---|---|
| MAN-01 | View `/signup` in browser dev tools at 360 px, 768 px and 1440 px widths | Form is centered; no horizontal scroll; card is full width on mobile and capped on desktop |
| MAN-02 | Complete signup using only the keyboard | Tab order is Username → Password → visibility toggle → Sign Up; Enter submits |
| MAN-03 | Trigger an error with a screen reader running (NVDA or VoiceOver) | Error is announced (`role="alert"` / `aria-live`) |
| MAN-04 | Run Lighthouse accessibility audit on `/signup` | No contrast or label failures |
| MAN-05 | End to end with the real backend: sign up a new user, then sign up the same user again | First attempt redirects to `/upload`; second attempt shows the duplicate-username error |

## 5. Security Tests

| ID | Traces to | Test | Expected |
|---|---|---|---|
| SEC-01 | NFR-3, AC-11 | Run success, 4xx, 5xx, connection-error and timeout flows with `caplog` at `DEBUG` | The sentinel password appears in no log record |
| SEC-02 | NFR-3, AC-11 | For each error flow, capture every `ui.notify` call and the inline error text | The sentinel password never appears |
| SEC-03 | AC-11 | Mock a 400 whose server message echoes the password, e.g. `{"message": "Invalid password S3cr3t-P@ss!"}` | The message shown does not contain the password; it falls back to the generic message |
| SEC-04 | NFR-3 | Inspect the `requests.post` call | The password is only in `json=`; it is absent from the URL and `params=` |
| SEC-05 | NFR-3 | Open `/signup` | Password input has `type="password"` by default |
| SEC-06 | NFR-3 | Open `/signup` | Autocomplete is `username` on the username input and `new-password` on the password input |
| SEC-07 | FR-7.5 | Mock `ConnectionError("http://internal-host:8000 refused")` | The URL and exception text are not displayed; the generic message is |
| SEC-08 | FR-7.5 | Mock a 500 whose body contains a stack trace | No trace text is displayed (see UT-ERR-13) |
| SEC-09 | XSS | Mock a 400 with `{"message": "<script>alert(1)</script>"}` | Rendered as literal text; no `<script>` element appears in the DOM; no `ui.html` is used for error output |
| SEC-10 | XSS | Enter username `<img src=x onerror=alert(1)>` and mock a 409 | No markup is interpreted anywhere on the page |
| SEC-11 | FR-5.3 | Click Sign Up 5 times rapidly while the mock response is slow | `requests.post` is called exactly once |
| SEC-12 | FR-5.5 | Mock a request that hangs past the timeout | The UI recovers with the connection error; the page doesn't freeze; the button is re-enabled |
| SEC-13 | FR-5.2 | Static check: grep `frontend/` for `localhost:8000` or `http://` literals in signup code | No hard-coded backend URL |
| SEC-14 | NFR-5 | Mock a failed signup and inspect the log records | Only the status code and username are logged; the request body is not |
| SEC-15 | NFR-2 | Mock `requests.post` to sleep 2 s; while waiting, make another client request to the app | The other request is served (`run.io_bound` keeps the event loop free) |

## 6. Edge Cases

| ID | Scenario | Expected |
|---|---|---|
| EDGE-01 | Username with leading or trailing spaces | Trimmed before sending (UT-API-03) |
| EDGE-02 | Password made only of spaces | Valid; sent unchanged (UT-VAL-08, UT-API-04) |
| EDGE-03 | Unicode username, e.g. `用户` or `josé` | Sent as UTF-8 JSON; no encoding error |
| EDGE-04 | Emoji in the password, e.g. `pw🔒` | Sent unchanged |
| EDGE-05 | Very long inputs (10,000 characters each) | No UI freeze or crash; the request is sent; any server-side 4xx is shown as a normal error |
| EDGE-06 | Username containing quotes, backslashes or newlines (pasted) | JSON is correctly escaped; the request is sent |
| EDGE-07 | Paste into the fields instead of typing | Button state updates the same as when typing |
| EDGE-08 | Browser autofill fills both fields | Button becomes enabled. If NiceGUI doesn't see the autofill change, note it as a known limitation |
| EDGE-09 | Edit the fields while a request is in flight | Not possible, because the inputs are disabled (UI-12) |
| EDGE-10 | Success response with an unexpected or empty body | Still redirects; 2xx alone decides success |
| EDGE-11 | 3xx response | `requests` follows redirects by default; the final status decides the outcome; a final non-2xx status is an error |
| EDGE-12 | Two browser tabs submit the same new username simultaneously | One redirects; the other shows the duplicate error (manual or E2E check) |
| EDGE-13 | Submit with a timeout, then submit again | The second attempt works normally; no leftover loading state |
| EDGE-14 | Error shown, then a successful retry | Redirects; no error text lingers |
| EDGE-15 | Navigate directly to `/signup/` (trailing slash) or `/Signup` | Document the actual NiceGUI behaviour; only `/signup` is required |
| EDGE-16 | Press browser Back after a successful redirect | The signup page reloads empty; it doesn't auto-resubmit |

## 7. Open Questions

1. **Missing `API_URL`** (UT-CFG-05): the feature spec doesn't say what happens when `API_URL` is missing. The recommendation is to fail fast at startup. The feature spec should be updated to say so.
2. **Server message echoing the password** (SEC-03): this test enforces AC-11 strictly. Confirm that falling back to the generic message is the behaviour you want.
3. **Autofill** (EDGE-08): NiceGUI may not send browser-autofill values to the server until the user interacts with the page. Check this during implementation, and update the feature spec if a workaround is needed.

## 8. Exit Criteria

- **Automated tests:** all UT, UI and SEC tests pass.
- **Manual checks:** MAN-01 to MAN-05 are done and recorded.
- **Coverage:** line coverage of at least 90% on `frontend/services/signup_api.py` and `frontend/pages/signup.py`.
- **Traceability:** every AC-1 to AC-11 in the feature spec has at least one passing test:

| AC | Covered by |
|---|---|
| AC-1 | UI-01 |
| AC-2 | UT-VAL-02..06, UI-03..05, UI-08 |
| AC-3 | UT-VAL-01, UI-06 |
| AC-4 | UT-API-01..02, UI-09..10 |
| AC-5 | UI-12 |
| AC-6 | UT-API-06..08, UI-13 |
| AC-7 | UT-API-09..14, UI-14..15 |
| AC-8 | UT-API-15..16, UI-16 |
| AC-9 | UI-17 |
| AC-10 | MAN-01 |
| AC-11 | SEC-01..03 |
