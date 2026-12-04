# Feature Spec 01: Signup Page UI

| Field | Value |
|---|---|
| Feature | User signup page (frontend) |
| Route | `/signup` |
| Stack | NiceGUI frontend (`frontend/`), FastAPI backend (`src/`) |
| Design rules | [.claude/rules/ui-design.md](../rules/ui-design.md) |
| Related specs | [02-login-page-ui.md](02-login-page-ui.md) (token storage, FR-6.2), [03-signup-api.md](03-signup-api.md) (backend contract) |
| Status | Draft |

## 1. User Story

> As a **new user**, I want to **create an account with a username and password** on a simple, responsive signup page, so that I can **get into the application and upload files**.

The signup page shows a centered form with **Username** and **Password** fields. It sends the form to the backend signup API at the base URL set in `.env` (`API_URL`). After a successful signup, the JWT returned by the backend is stored in the user's browser session (FR-8), and the user goes to the file upload page (`/upload`) already signed in.

## 2. Context & Dependencies

| Dependency | Status | Notes |
|---|---|---|
| `frontend/main.py` (NiceGUI entry point, port 8080) | To be created if missing | Registers pages by importing page modules. |
| Backend `POST /api/signup` | Implemented (spec 03) | The contract below must match spec 03 §3. |
| `/upload` page | **Not implemented yet** | This is only the redirect target. Building the page is out of scope. |
| `API_URL` in `.env` | Required | For example `API_URL=http://localhost:8000`. |
| `STORAGE_SECRET` in `.env` | Required | Signs the NiceGUI browser-session cookie behind `app.storage.user`. Already read by `frontend/config.py` and passed to `ui.run(storage_secret=...)`. |
| `app.storage.user` session keys | Defined by login spec FR-6.2 | Signup writes the **same keys** (`access_token`, `token_type`, `username`), so the future `/upload` guard reads one place. |
| Backend signup returns a JWT | Implemented (spec 03 FR-4.10) | The `201` body carries `access_token` and `token_type`. A backend that predates this returns no token, and FR-8.4 applies (redirect, nothing stored). |
| `JWT_SECRET` in `.env` | **Required by the backend** | The backend refuses to start without it (spec 03 FR-7.2). `JWT_ALGORITHM` (default `HS256`) and `JWT_EXPIRES_IN` (default `3600`) are optional. |

### 2.1 Assumed API Contract

**Request**
```
POST {API_URL}/api/signup
Content-Type: application/json

{ "username": "<string>", "password": "<string>" }
```

**Success response — `201 Created`**
```json
{
  "id": "6740c0ffee0000000000abcd",
  "username": "jane_doe",
  "created_at": "2026-11-17T10:15:00Z",
  "access_token": "<jwt>",
  "token_type": "bearer"
}
```
`access_token` and `token_type` use the same shape as the login response (spec 02 §2.1), so both pages parse tokens the same way.

**Responses**

| Status | Meaning | Frontend behaviour |
|---|---|---|
| `2xx` (e.g. `201 Created`) | Account created | Clear any previous session token, store the new token if present (FR-8), then redirect to `/upload`. |
| `400` / `422` | Invalid input | Show the server's error message, or a generic "Invalid username or password format." |
| `409` | Username already exists | Show "Username is already taken." (or the server's message). |
| `5xx` | Server error | Show "Something went wrong. Please try again later." |
| Network error / timeout | Backend unreachable | Show "Unable to reach the server. Please check your connection and try again." |

**Error body:** the frontend reads the message from the JSON body in this order: `message` (from the `AppException` handler), then `detail` (FastAPI default). If `detail` is a list (Pydantic 422), it uses the first entry's `msg`. If none of these can be read, it uses the generic message for the status code shown in the table above.

## 3. Functional Requirements

### FR-1: Route & Page Registration
- **FR-1.1** The page is registered with `@ui.page('/signup')` in its own module, e.g. `frontend/pages/signup.py`.
- **FR-1.2** `frontend/main.py` imports the page module so the route gets registered.
- **FR-1.3** The page title (browser tab) is `Sign Up | Decision Intelligence`.

### FR-2: Layout
- **FR-2.1** The page uses the standard shell from `ui-design.md` §3 (`standard_layout()`): a white header with the "Decision Intelligence" brand label.
- **FR-2.2** The signup form is centered horizontally and vertically in the main content area.
- **FR-2.3** The form sits inside a card styled as `bg-white shadow-sm border border-slate-200 rounded-lg`, with a constrained width (e.g. `w-full max-w-sm`).
- **FR-2.4** The page background is `bg-slate-50`.

### FR-3: Form Fields
- **FR-3.1** The card shows a heading "Create an account" (header typography) and an optional muted subtitle, e.g. "Sign up to get started".
- **FR-3.2** **Username** input:
  - Label: "Username"
  - Full card width
  - Autofocused on page load
- **FR-3.3** **Password** input:
  - Label: "Password"
  - Masked (`password=True`)
  - Has a show/hide toggle (`password_toggle_button=True`)
  - Full card width
- **FR-3.4** Pressing **Enter** in either field submits the form, but only when the Submit button is enabled.

### FR-4: Client-side Validation & Submit Button State
- **FR-4.1** A value is **valid** when:
  - **Username:** it is not empty after trimming whitespace.
  - **Password:** it is not empty. The password is **not** trimmed.

  No other rules apply (see Out of Scope).
- **FR-4.2** The **Submit** button is **disabled** until both fields are valid. Its state updates on every input change.
- **FR-4.3** The Submit button uses the primary action style: `bg-blue-600 text-white hover:bg-blue-700`, full card width, label "Sign Up".

### FR-5: Submission
- **FR-5.1** Clicking Submit sends `POST {API_URL}/api/signup` with a JSON body of the trimmed username and the unmodified password.
- **FR-5.2** `API_URL` is read from the environment (loaded from the project-root `.env`) when the module loads. Remove any trailing slash before joining the path. The URL must never be hard-coded.
- **FR-5.3** While the request is in flight:
  - The Submit button is disabled and shows a loading state (spinner or "Signing up…").
  - The inputs are disabled.
  - Double submission is impossible.
- **FR-5.4** The request uses `requests`, following project convention. Because `requests` is blocking, wrap it in `nicegui.run.io_bound(...)` so it doesn't block NiceGUI's event loop.
- **FR-5.5** The request has an explicit timeout, e.g. `timeout=10` seconds.

### FR-6: Success Handling
- **FR-6.1** On any `2xx` response, store the session token (FR-8), then redirect to `/upload` with `ui.navigate.to('/upload')`. The token is written **before** navigation, so `/upload` sees it on its first render.
- **FR-6.2** An optional success toast ("Account created") may appear before navigation, but it must not delay the redirect noticeably.

### FR-7: Error Handling
- **FR-7.1** On any non-`2xx` response, network failure or timeout:
  - The user **stays on `/signup`**.
  - An error message appears, following §2.1.
- **FR-7.2** The error shows inline inside the card, above the Submit button, in red text (e.g. `text-red-600 text-sm`). A `ui.notify(type='negative')` toast may also be used.
- **FR-7.3** After an error, the field values stay put, the inputs are re-enabled, and the Submit button goes back to its validity-based state.
- **FR-7.4** The inline error clears as soon as the user edits either field.
- **FR-7.5** Raw exception text, stack traces and internal URLs are never shown to the user.
- **FR-7.6** A failed signup never changes the session: existing `app.storage.user` auth keys are left exactly as they were.

### FR-8: JWT Session Storage
- **FR-8.1** **Where:** the token is kept in NiceGUI's per-browser session store, `app.storage.user`. This is the same mechanism as login (spec 02 FR-6.2). The browser holds only a signed session-ID cookie; the JWT itself stays on the NiceGUI server.
- **FR-8.2** **What:** on a `2xx` response, read the JSON body and store:

  | Key | Value |
  |---|---|
  | `access_token` | The `access_token` string from the body. |
  | `token_type` | The `token_type` string from the body, or `"bearer"` if missing. |
  | `username` | The trimmed username that was submitted. |

  The token is treated as opaque. The frontend does not decode, verify or inspect the JWT; the backend validates it on each protected call.
- **FR-8.3** **Replace, don't merge:** before writing, remove any existing `access_token`, `token_type` and `username` keys. This stops a token from an earlier session (e.g. another user on the same browser) surviving a new signup.
- **FR-8.4** **No token returned:** if the body is not JSON, or `access_token` is missing, empty or not a string, signup still counts as successful. The old keys are still cleared (FR-8.3), nothing new is stored, a `WARNING` is logged (status code and username only, never the body), and the user is still redirected. The future `/upload` guard then sends them to `/login`.
- **FR-8.5** **Never in client-readable storage:** the token must **not** be written to `window.sessionStorage`, `window.localStorage`, `app.storage.browser` (its contents are readable in the cookie), a non-`HttpOnly` cookie, the URL, page markup or any JavaScript run with `ui.run_javascript`. Keeping it server-side means an XSS bug in the page cannot read it.
- **FR-8.6** **Shared helper:** token read/write lives in one place, e.g. `frontend/services/session.py`, with `store_auth_session(access_token, token_type, username)` and `clear_auth_session()`. Move the storage logic from the login page's `remember_session` there so both pages use it. Login behaviour must not change, and existing login tests must still pass.
- **FR-8.7** **How to verify:** the token is **not** visible in the browser's DevTools → Application → Session Storage / Local Storage. That is intentional (FR-8.5). DevTools shows only NiceGUI's signed `id` cookie. The token lives in `.nicegui/storage-user-<id>.json` in the frontend's working directory.
- **FR-8.8** **Lifetime:** the entry lasts as long as NiceGUI's user storage for that browser. Logout, token expiry (`JWT_EXPIRES_IN`) and refresh are out of scope (§7), and are handled by the backend rejecting expired tokens.

## 4. Non-Functional Requirements

### NFR-1: Responsiveness
- The layout works from 360 px (mobile) through tablet to desktop widths, with no horizontal scroll.
- The card is full width minus page padding on small screens, and capped at `max-w-sm` on larger ones.

### NFR-2: Performance
- The page renders in under 1 s on a local setup.
- The UI shows feedback (the loading state) within 100 ms of clicking Submit.
- The NiceGUI event loop is never blocked by network I/O (see FR-5.4).

### NFR-3: Security
- The password is never logged, printed or included in error messages or notifications, on either the frontend or the backend.
- The password is sent only in the JSON request body, never in query strings.
- The password input is masked by default.
- Production deployments must point `API_URL` at an HTTPS endpoint (documented here; not enforced by the UI).
- The browser autocomplete hint is `autocomplete="new-password"` for the password and `autocomplete="username"` for the username.
- **The access token is never logged**, printed, shown in notifications, put in a URL or rendered in the page. It is stored only as described in FR-8.
- `SignupResult` hides the token from `repr()` (e.g. `field(repr=False)`, as `LoginResult` does), so a logged result object cannot leak it.
- `STORAGE_SECRET` comes from the environment, never from a literal. The frontend refuses to start without it (already enforced by `config.require_storage_secret`).

### NFR-4: Accessibility
- Every input has a visible label. Placeholders are not used as the only label.
- The whole form can be completed with the keyboard: logical Tab order, Enter submits.
- Error text is announced to assistive technology, e.g. through an element with `role="alert"` / `aria-live="polite"`.
- Text meets WCAG AA contrast. The palette in `ui-design.md` already does.

### NFR-5: Maintainability
- Following the "Modular Components" rule, the page is split into small functions, for example:
  - `signup_page()`: the route handler that composes the layout.
  - `signup_form()`: builds the card and inputs and wires up the events.
  - `submit_signup(username, password) -> SignupResult`: a pure API-call helper with no UI code, so it can be unit-tested. `SignupResult` gains `access_token: str | None` and `token_type: str | None`, parsed from the `2xx` body.
  - `extract_error_message(response) -> str`: the error-parsing logic from §2.1.
- The backend base URL and the timeout live in one config location, e.g. `frontend/config.py`. They are not scattered literals.
- Logging uses the standard `logging` module. Log failed signups with the status code and username only.

## 5. Design Rules

All rules in [`.claude/rules/ui-design.md`](../rules/ui-design.md) apply. These are the ones that matter most for this page:

| Element | Classes / Rule |
|---|---|
| Page background | `bg-slate-50` |
| Card | `bg-white shadow-sm border border-slate-200 rounded-lg p-6 w-full max-w-sm` |
| Heading | `text-slate-900 font-semibold text-xl` |
| Subtitle / labels | `text-slate-500 text-sm` |
| Body text | `text-slate-700 text-base` |
| Submit button | `bg-blue-600 text-white hover:bg-blue-700 w-full` |
| Inline error | `text-red-600 text-sm` |
| Spacing | `gap-4` between form elements |

- Style with Tailwind utilities through `.classes()` only. No custom CSS blocks.
- No heavy shadows, extra borders or decorative imagery.
- Use flexbox for centering (e.g. `items-center justify-center` on a full-height column).

## 6. Acceptance Criteria

| ID | Given | When | Then |
|---|---|---|---|
| AC-1 | The frontend is running | The user opens `/signup` | A centered form appears with **Username** and **Password** inputs and a **Sign Up** button. |
| AC-2 | Either field is empty (or the username is whitespace only) | The page is shown or a field changes | The Submit button is **disabled**. |
| AC-3 | Both fields hold valid values | — | The Submit button is **enabled**. |
| AC-4 | Valid input | The user clicks Submit (or presses Enter) | A `POST` goes to `{API_URL}/api/signup`, where `API_URL` comes from `.env`, with JSON `{username, password}`. |
| AC-5 | A request is in flight | — | The button shows a loading state, and the inputs and button are disabled. |
| AC-6 | The backend returns `2xx` | — | The user is redirected to `/upload`. |
| AC-7 | The backend returns a non-`2xx` status | — | An appropriate error message appears, the user stays on `/signup`, and the entered values are kept. |
| AC-8 | The backend is unreachable or times out | The user submits | A connection error message appears and the user stays on `/signup`. |
| AC-9 | An error message is visible | The user edits either field | The error message clears. |
| AC-10 | Any viewport from 360 px to desktop | The page loads | The form stays centered and usable, with no horizontal scrolling. |
| AC-11 | Any request outcome | — | The password never appears in logs, notifications or error text. |
| AC-12 | The backend returns `2xx` with `access_token` | — | `app.storage.user` holds `access_token`, `token_type` and the trimmed `username` **before** the redirect to `/upload`. |
| AC-13 | The backend returns `2xx` with no token, or a non-JSON body | — | The user is still redirected to `/upload`, and no `access_token` is in `app.storage.user`. |
| AC-14 | `app.storage.user` already holds a token from an earlier session | A new signup succeeds | The old token is replaced (or removed, if no new one was returned). |
| AC-15 | `app.storage.user` already holds a token | A signup fails (any non-`2xx`, network error or timeout) | The stored session is unchanged. |
| AC-16 | Any request outcome | — | The access token never appears in logs, notifications, page markup, the URL, `window.sessionStorage`/`localStorage` or `app.storage.browser`. |

## 7. Out of Scope

- Password strength validation or password policy enforcement.
- Social login (Google, GitHub, Microsoft, etc.).
- Email verification or account activation.
- CAPTCHA, MFA or bot protection.
- User profile creation or account settings.
- Implementing the backend `/api/signup` endpoint. That needs a separate backend spec.
- Implementing the `/upload` page. It is only the redirect target here.
- Login page (spec 02), logout, token refresh and token expiry handling.
- Protecting `/upload` with a route guard that checks the stored token (future spec).
- Decoding or verifying the JWT on the frontend.
- A "Confirm password" field.

## 8. Testing Guidance

- **Unit tests** (`tests/`): test `submit_signup` and `extract_error_message`, mocking `requests.post`. Cover:
  - a 2xx response
  - 400, 409, 422 (list `detail`) and 500 responses
  - a non-JSON body
  - `requests.ConnectionError` and `requests.Timeout`
  - a 2xx with a token, a 2xx without a token, and a 2xx with a non-string `access_token`
  - `repr(SignupResult(...))` does not contain the token
- **Unit tests** (`tests/unit/test_session.py`): `store_auth_session` writes the three keys; `clear_auth_session` removes them; storing replaces earlier values.
- **UI tests:** use NiceGUI's `User` testing fixture (`nicegui.testing`) to check:
  - the button's disabled/enabled state
  - the redirect to `/upload` on a mocked success
  - the inline error on a mocked failure
  - AC-12 to AC-15: `app.storage.user` contents after success with a token, success without a token, and failure with a pre-existing token
- **Security tests** (`tests/security/`): the token never appears in `caplog`, the rendered page or notifications; the signup page code contains no `localStorage`, `sessionStorage` or `storage.browser` (mirrors login test SEC-L08).
- **Regression:** all login tests still pass after the login storage logic moves to the shared session helper.
- **Manual check:** **restart** both the backend and the frontend (the frontend runs with `reload=False`, so it does not pick up code changes). Sign up a new user, then confirm that `.nicegui/storage-user-*.json` holds `access_token`, `token_type` and `username`. Repeat with the same username and confirm the error path, with the stored session unchanged.

## 9. Open Questions

1. **Left drawer:** the standard layout includes a left drawer for navigation. Should the signup page, which users see before they're logged in, hide it or leave it empty? The recommendation is to show only the header.
2. ~~**JWT on signup**~~ **Resolved:** spec 03 now issues a JWT on signup (FR-4.10), signed with the same `AuthUtils` helpers login will use.
3. **Username constraints:** should the UI enforce a length or character set to mirror backend validation, or rely on the server's error message?
4. **Navigation link:** should the page have an "Already have an account? Log in" link once a login page exists?
