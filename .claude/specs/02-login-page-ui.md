# Feature Spec 02: Login Page UI

| Field | Value |
|---|---|
| Feature | User login page (frontend) |
| Route | `/login` |
| Stack | NiceGUI frontend (`frontend/`), FastAPI backend (`src/`) |
| Design rules | [.claude/rules/ui-design.md](../rules/ui-design.md) |
| Related spec | [01-signup-page-ui.md](01-signup-page-ui.md) (shares config, validation, layout and error-handling helpers) |
| Status | Draft |

## 1. User Story

> As a **registered user**, I want to **log in with my username and password** on a simple, responsive page, so that I can **securely reach the file upload page**.

The login page shows a centered form with **Username** and **Password** fields. It sends the credentials to the backend login API at the base URL set in `.env` (`API_URL`). After a successful login, the user is redirected to `/upload`.

## 2. Context & Dependencies

| Dependency | Status | Notes |
|---|---|---|
| `frontend/main.py` (NiceGUI entry point, port 8080) | Exists | Add an import of the new page module so `/login` is registered. |
| `frontend/config.py` | Exists | Add `LOGIN_PATH = '/api/login'` and `LOGIN_URL = build_url(API_URL, LOGIN_PATH)`. Reuse `API_URL` and `REQUEST_TIMEOUT`. |
| `frontend/services/validation.py` | Exists | Reuse `is_form_valid()`. The rules are the same as signup (FR-4.1). Update the module docstring so it covers both forms. |
| `frontend/components/layout.py` | Exists | Reuse `standard_layout(show_drawer=False)`. |
| `frontend/services/signup_api.py` | Exists | Its error-parsing helpers should move to a shared module rather than being copied (see NFR-5). |
| Backend `POST /api/login` | **Not implemented yet** | This spec covers only the UI. The contract below is assumed and must match the backend spec. |
| `/upload` page | **Not implemented yet** | Redirect target only. |
| `API_URL` in `.env` | Required | For example `API_URL=http://localhost:8000`. |

> **Conflict note:** [.claude/skills/auth-skill.md](../skills/auth-skill.md) describes `POST /api/auth/login`, an email field and a redirect to `/dashboard`. **This spec follows the user story**: `POST /api/login`, a **username** field and a redirect to `/upload`. The skill file should be updated, or this conflict resolved, before the backend login endpoint is built (see Open Questions).

### 2.1 Assumed API Contract

**Request**
```
POST {API_URL}/api/login
Content-Type: application/json

{ "username": "<string>", "password": "<string>" }
```

**Success response (assumed, following the auth skill):**
```json
{ "access_token": "<jwt>", "token_type": "bearer" }
```

**Responses**

| Status | Meaning | Frontend behaviour | Message shown |
|---|---|---|---|
| `2xx` | Authenticated | Store the token if present (FR-6.2), then redirect to `/upload`. | — |
| `401` / `403` | Invalid credentials | Stay on `/login`. | **"Invalid username or password."** |
| `400` / `404` / `422` | Rejected input / unknown user | Treat as invalid credentials. | **"Invalid username or password."** |
| Other `4xx` (e.g. `429`) | Unexpected client error | Stay on `/login`. | "Login failed. Please try again." |
| `5xx` | Server error | Stay on `/login`. | "Something went wrong. Please try again later." |
| Network error / timeout | Backend unreachable | Stay on `/login`. | "Unable to reach the server. Please check your connection and try again." |

**Error messages differ from signup on purpose.** On the login page the frontend shows **fixed messages only** and never shows the server's `message`/`detail` text. This keeps the UI from revealing whether a username exists (user enumeration) and keeps backend internals hidden. The status code alone decides the message.

## 3. Functional Requirements

### FR-1: Route & Page Registration
- **FR-1.1** The page is registered with `@ui.page('/login', title=...)` in `frontend/pages/login.py`.
- **FR-1.2** `frontend/main.py` imports the page module so the route gets registered.
- **FR-1.3** The browser tab title is `Log In | Decision Intelligence`.

### FR-2: Layout
- **FR-2.1** The page uses the standard shell (`standard_layout(show_drawer=False)`): a white header with the "Decision Intelligence" brand label and no left drawer, because this page is seen before login.
- **FR-2.2** The form is centered horizontally and vertically in the main content area. Use the same centering wrapper as the signup page (`w-full min-h-[calc(100vh-8rem)] items-center justify-center`).
- **FR-2.3** The form sits in a card styled `bg-white shadow-sm border border-slate-200 rounded-lg p-6 w-full max-w-sm gap-4`, with the `flat` prop so Quasar's default elevation is removed.
- **FR-2.4** The page background is `bg-slate-50`.

### FR-3: Form Fields
- **FR-3.1** The card shows the heading **"Log in"** (header typography) and the muted subtitle **"Welcome back. Sign in to continue."**
- **FR-3.2** **Username** input:
  - Label: "Username"
  - Full card width, `outlined`
  - Autofocused on page load
  - `autocomplete=username`
- **FR-3.3** **Password** input:
  - Label: "Password"
  - **Masked** (`password=True`). Typed characters are never shown in plain text by default.
  - Show/hide toggle (`password_toggle_button=True`)
  - Full card width, `outlined`
  - `autocomplete=current-password`, so password managers offer saved credentials. Signup uses `new-password` instead.
- **FR-3.4** Below the Submit button there is a muted link: **"Don't have an account? Sign up"**, pointing to `/signup` (`text-sm text-blue-600 hover:text-blue-700`).
- **FR-3.5** Each element has a stable test marker via `.mark(...)`: `login-card`, `username`, `password`, `login-error`, `login-submit`, `signup-link`.

### FR-4: Client-side Validation & Submit Button State
- **FR-4.1** A value is **valid** when:
  - **Username:** it is not empty after trimming whitespace.
  - **Password:** it is not empty. The password is **not** trimmed.

  No other rules apply (see Out of Scope). Reuse `validation.is_form_valid()`.
- **FR-4.2** The **Submit** button is **disabled** until both fields are valid. Its state is re-evaluated on every input change, including browser autofill.
- **FR-4.3** The Submit button uses the primary action style `bg-blue-600 text-white hover:bg-blue-700`, is full card width, has the `unelevated no-caps` props and the label **"Log In"**.

### FR-5: Submission
- **FR-5.1** Clicking Submit sends `POST {API_URL}/api/login` with a JSON body holding the **trimmed** username and the **unchanged** password.
- **FR-5.2** **Enter key:**
  - Pressing **Enter in the Password field** submits the form, but only when all fields are valid. If they are not, nothing happens and no request is sent.
  - Pressing Enter in the Username field behaves the same way, for consistency with the signup page.
- **FR-5.3** The URL comes from `config.LOGIN_URL`, built from `API_URL` in `.env`. It is never hard-coded.
- **FR-5.4** While the request is in flight:
  - The Submit button is disabled, shows the Quasar `loading` state and the label "Logging in…".
  - Both inputs are disabled.
  - Double submission is impossible, whether by repeated clicks, repeated Enter presses or a mix of both. The guard lives in the submit handler, not only in the button state.
- **FR-5.5** The request uses `requests` (project convention), wrapped in `nicegui.run.io_bound(...)` so the event loop is not blocked.
- **FR-5.6** The request uses `timeout=config.REQUEST_TIMEOUT`.

### FR-6: Success Handling
- **FR-6.1** On any `2xx` response, redirect to `/upload` with `ui.navigate.to('/upload')`. The form stays in its busy state until navigation, so it cannot be resubmitted.
- **FR-6.2** If the response body contains `access_token`, store it in server-side per-user storage (`app.storage.user['access_token']`, plus `token_type` and `username`).
  - The token is never written to logs, the URL or client-visible markup.
  - `app.storage.user` requires `ui.run(storage_secret=...)`. Read the secret from the environment (e.g. `STORAGE_SECRET` in `.env`), never from a literal.
  - If the body has no token, or is not JSON, the login still counts as successful and the redirect still happens.
- **FR-6.3** No success toast is needed. The redirect is the feedback.

### FR-7: Error Handling
- **FR-7.1** On any non-`2xx` response, network failure or timeout, the user **stays on `/login`** and sees the message for that case from §2.1.
- **FR-7.2** The error appears **inline** inside the card, directly above the Submit button:
  - Use a plain `ui.label` (never `ui.html`) with `text-red-600 text-sm` and `role=alert aria-live=polite`.
  - The label is hidden when there is no error.
- **FR-7.3** After an **invalid-credentials** error:
  - The username is kept.
  - The **password field is cleared and receives focus**. Clearing it disables Submit again until the user re-enters a password.
- **FR-7.4** After a **network/server** error, both values are kept, because the problem is not the user's input. The inputs are re-enabled and the button returns to its validity-based state.
- **FR-7.5** The inline error clears as soon as the user edits either field.
- **FR-7.6** Raw exception text, stack traces, server response bodies and internal URLs are never shown to the user. An unexpected exception in the submit path is caught, logged and shown as the generic failure message.

## 4. Non-Functional Requirements

### NFR-1: Responsiveness
- The page works from 360 px (mobile) through tablet to desktop widths, with no horizontal scroll.
- The card is full width minus page padding on small screens, and capped at `max-w-sm` on larger ones.

### NFR-2: Performance
- The page renders in under 1 s on a local setup.
- The loading state appears within 100 ms of Submit.
- Network I/O never blocks the NiceGUI event loop (FR-5.5).

### NFR-3: Security
- **The password is never logged**, printed, stored, or included in error messages or notifications.
- **The access token is never logged** and never exposed in URLs.
- Credentials are sent **only in the JSON body** of a POST, never in query strings.
- Messages are **generic** for every credential failure (§2.1), so the UI does not reveal whether a username exists.
- Failed logins are logged at `WARNING` with the status code and username only. Successful logins are logged at `INFO`. Exceptions are logged by type name only, because exception text may hold internal URLs.
- Production deployments must point `API_URL` at an HTTPS endpoint (documented here; not enforced by the UI).
- No credentials are kept in client-side storage (browser `localStorage`/cookies written by the page).

### NFR-4: Accessibility
- Every input has a visible label. Placeholders are not the only label.
- The whole flow can be completed with the keyboard: Tab order is Username → Password → (password toggle) → Log In → Sign-up link, and Enter submits.
- Errors are announced to assistive technology (`role=alert`, `aria-live=polite`).
- Contrast meets WCAG AA; the `ui-design.md` palette already does.
- After an invalid-credentials error, focus moves to the password field (FR-7.3).

### NFR-5: Maintainability
- **Modular components.** Split the page into small functions:

  | Function | Responsibility |
  |---|---|
  | `login_page()` | Route handler; composes the layout. |
  | `login_heading()` | Heading and subtitle. |
  | `login_form()` | Builds the card and inputs; wires up the events. |
  | `submit_login(username, password) -> LoginResult` | Pure API client in `frontend/services/login_api.py`, no UI code. Never raises on network errors. |
  | `message_for_status(status_code) -> str` | Maps a status code to the fixed user message from §2.1. |

- **No duplication.** If the page needs any shared HTTP or result helpers, move them from `signup_api.py` into a shared module (e.g. `frontend/services/api_common.py`). Do not copy them. The signup behaviour must not change, and existing signup tests must still pass.
- `LoginResult` is a frozen dataclass: `ok: bool`, `error: str | None`, `status_code: int | None`, `access_token: str | None`. Give it a `__repr__` that hides the token.
- User-facing strings are module-level constants (`MSG_INVALID_CREDENTIALS`, `MSG_SERVER_ERROR`, `MSG_CONNECTION_ERROR`, `MSG_GENERIC_FAILURE`), so tests can assert on them.
- Config values live only in `frontend/config.py`.
- All imports use the `frontend.` prefix, matching existing modules.

## 5. Design Rules

All rules in [`.claude/rules/ui-design.md`](../rules/ui-design.md) apply. Visually, the page must match the signup page.

| Element | Classes / Rule |
|---|---|
| Page background | `bg-slate-50` (set by `standard_layout`) |
| Card | `bg-white shadow-sm border border-slate-200 rounded-lg p-6 w-full max-w-sm gap-4`, prop `flat` |
| Heading | `text-slate-900 font-semibold text-xl` |
| Subtitle | `text-slate-500 text-sm` |
| Inputs | `w-full`, prop `outlined` |
| Submit button | `w-full bg-blue-600 text-white hover:bg-blue-700`, `color=None`, props `unelevated no-caps` |
| Inline error | `text-red-600 text-sm` |
| Sign-up link | `text-sm text-blue-600 hover:text-blue-700 self-center` |
| Spacing | `gap-4` between form elements; `gap-1` inside the heading block |

- Style only with Tailwind utilities through `.classes()`. No custom CSS blocks and no inline `style=`.
- Pass `color=None` on `ui.button` so Quasar's default color does not override the Tailwind classes.
- No heavy shadows, extra borders, logos or decorative imagery.
- Center with flexbox; no absolute positioning.

## 6. Acceptance Criteria

| ID | Given | When | Then |
|---|---|---|---|
| AC-1 | The frontend is running | The user opens `/login` | A centered card appears with **Username** and **Password** inputs, a **Log In** button and a sign-up link. |
| AC-2 | Either field is empty, or the username is whitespace only | The page loads or a field changes | **Log In** is **disabled**. |
| AC-3 | Both fields hold valid values | — | **Log In** is **enabled**. |
| AC-4 | Valid input | The user clicks **Log In** | A `POST` goes to `{API_URL}/api/login` (from `.env`) with JSON `{username (trimmed), password}`. |
| AC-5 | Valid input, focus in the Password field | The user presses **Enter** | The form is submitted exactly as in AC-4. |
| AC-6 | Invalid input, focus in the Password field | The user presses **Enter** | No request is sent. |
| AC-7 | A request is in flight | The user clicks again or presses Enter | No second request is sent. The button shows a loading state, and the inputs are disabled. |
| AC-8 | The backend returns `2xx` | — | The user is redirected to `/upload`. If an `access_token` was returned, it is stored in `app.storage.user`. |
| AC-9 | The backend returns `401` (or `400`/`403`/`404`/`422`) | — | **"Invalid username or password."** appears inline. The user stays on `/login`, the username is kept, the password is cleared and focused. |
| AC-10 | The backend returns `5xx` | — | **"Something went wrong. Please try again later."** appears. The user stays on `/login` and both values are kept. |
| AC-11 | The backend is unreachable or times out | The user submits | **"Unable to reach the server. Please check your connection and try again."** appears. The user stays on `/login`. |
| AC-12 | The server error body contains a custom message | Login fails | The custom message is **not** shown; only the fixed message from §2.1 is. |
| AC-13 | An error is visible | The user edits either field | The error clears. |
| AC-14 | The page is open | The user types a password | The characters are masked. The toggle reveals them, and toggling again masks them. |
| AC-15 | Any viewport from 360 px to desktop | The page loads | The form is centered and usable, with no horizontal scroll. |
| AC-16 | Any outcome | — | The password and the access token never appear in logs, notifications or the page. |
| AC-17 | The user is on `/login` | The user clicks "Sign up" | The user goes to `/signup`. |

## 7. Out of Scope

- Password strength validation or password policy enforcement.
- Social login (Google, GitHub, Microsoft, etc.).
- Email verification or account activation.
- CAPTCHA, MFA or bot protection, including client-side rate limiting or lockout.
- User profile creation or account settings.
- Implementing the backend `POST /api/login` endpoint. That needs a separate backend spec.
- Implementing the `/upload` page, and protecting it with a route guard that checks the stored token.
- Logout, token refresh and token expiry handling.
- "Remember me" and "Forgot password?" features.
- Redirecting already-logged-in users away from `/login`.

## 8. Testing Guidance

Follow the existing test layout (`tests/unit`, `tests/ui`, `tests/security`) and reuse the fixtures in `tests/conftest.py`.

- **Unit tests** (`tests/unit/test_login_api.py`): mock `requests.post` and cover:
  - `2xx` with a token, `2xx` without a token, and `2xx` with a non-JSON body
  - `401`, `403`, `400`, `422` (all → invalid credentials)
  - `429` (→ generic failure) and `500` (→ server error)
  - `requests.ConnectionError` and `requests.Timeout`
  - The username is trimmed and the password is sent unchanged.
  - The request uses `config.LOGIN_URL` and `config.REQUEST_TIMEOUT`.
- **Unit tests** (`tests/unit/test_config.py`): `LOGIN_URL` is built correctly when `API_URL` has a trailing slash.
- **UI tests** (`tests/ui/test_login_page.py`), using NiceGUI's `User` fixture:
  - Button disabled/enabled state as the fields change
  - Enter in the Password field submits when valid and does nothing when invalid
  - Redirect to `/upload` on a mocked success
  - Inline errors and field state for invalid credentials, server error and network error
  - The error clears after an edit
  - The sign-up link navigates to `/signup`
- **Security tests** (`tests/security/test_login_security.py`):
  - The password and token never appear in captured logs (`caplog`), whatever the outcome.
  - A server body echoing the password is not shown.
  - The credentials appear only in the JSON body, not the URL.
- **Regression:** all existing signup tests still pass after any shared-helper refactor.
- **Manual check:** with the backend running:
  1. Sign up a user.
  2. Log in with the correct credentials and confirm the redirect to `/upload`.
  3. Log in with a wrong password and confirm the error.
  4. Stop the backend, log in again and confirm the connection error.

## 9. Open Questions

1. **Endpoint path and identifier:** the user story says `POST /api/login` with a username; `auth-skill.md` says `/api/auth/login` with an email. Which one will the backend implement? This spec assumes the user story.
2. **Token storage:** confirm that `app.storage.user` with a `STORAGE_SECRET` env var is the agreed session mechanism, so the `/upload` route guard in a later spec can rely on it.
3. **Landing route:** `/` currently redirects to `/signup`. Should it redirect to `/login` now that a login page exists, since returning users are the majority?
4. **Signup → login link:** should the signup page get a matching "Already have an account? Log in" link (spec 01, open question 4)?
5. **Rate limiting:** should the frontend show a specific message for `429 Too Many Requests` if the backend adds throttling later?
