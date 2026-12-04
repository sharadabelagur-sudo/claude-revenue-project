# Feature Spec 04: Login API (Backend) + Frontend Token Handling

| Field | Value |
|---|---|
| Feature | User authentication endpoint (backend), plus the frontend's handling of the returned token |
| Endpoint | `POST /api/login` |
| Stack | FastAPI (`src/`), MongoDB (pymongo), bcrypt, python-jose |
| Rules | [.claude/rules/api-design.md](../rules/api-design.md), [.claude/rules/ui-design.md](../rules/ui-design.md), [CLAUDE.md](../../CLAUDE.md) |
| Consumer | Login page — [02-login-page-ui.md](02-login-page-ui.md), client in [frontend/services/login_api.py](../../frontend/services/login_api.py) |
| Related | [03-signup-api.md](03-signup-api.md) (creates the `users` documents this endpoint reads) |
| Status | Draft |

---

## 1. User Story

> As a **registered user**, I want to **log in with my username and password**, so that I **receive a JWT and land on the `/upload` page**.

**Description (from the story):** Build `POST /api/login`. It checks the given username and password against the credentials stored in MongoDB. If they match, it creates a JWT and returns it. The frontend stores the token in the browser's `sessionStorage` and redirects to `/upload`.

### 1.1 Acceptance Criteria as Written

1. Create a POST ~~`/api/signup`~~ **`/api/login`** endpoint.
2. Accept `username` and `password` in the request body.
3. Verify that the username exists in MongoDB.
4. Compare the given password with the stored hashed password.
5. Return **401 Unauthorized** if the username or password is invalid.
6. Create and return a JWT on successful authentication.
7. Store the received JWT in the browser's `sessionStorage`.
8. Redirect the user to `/upload` after a successful login.
9. Return appropriate HTTP status codes for success and failure.

### 1.2 Analysis of the Story

| Story element | Implication | Decision |
|---|---|---|
| AC 1 says `POST /api/signup` | Typo. `/api/signup` already exists (spec 03), and the description and title say login. | Endpoint is **`POST /api/login`**. |
| "validate the provided username against the stored credentials" | Both the username **and** the password are checked (AC 3 and AC 4). | §4 FR-4. |
| "Verify that username exists" | Signup stores `username_normalized` (lowercase) with a unique index. | Look up by `username.strip().lower()`, so login is **case-insensitive**, like signup. |
| "Compare with stored hashed password" | Hashes are bcrypt (`password_hash` field). | Use the canonical `AuthUtils.validate_hash_password(plain, hashed)`. |
| "401 if the username **and** password are invalid" | Read as "if the username **or** the password is invalid". | Unknown user and wrong password both return the **same 401 and the same message** (no user enumeration, NFR-1). |
| "Generate and return a JWT" | `AuthUtils.create_access_token(user_id, username)` already exists and signup uses it. | Reuse it. The response shape matches signup (`access_token`, `token_type`). |
| "Store the JWT in the browser's `sessionStorage`" | **Conflicts with the current frontend.** Spec 02 FR-6.2 / NFR-3 keep the token server-side in `app.storage.user`, and existing security tests fail if `sessionStorage` appears in page code. | See §6 and Open Question 1. This spec follows the story. |
| "Redirect to `/upload`" | Already done by the login page (`SUCCESS_ROUTE = '/upload'`). | No backend work. Redirect happens only after the token is stored. |
| "Appropriate HTTP status codes" | | `200` success, `401` bad credentials, `422` malformed body, `500` server failure (§3.3). |

---

## 2. Current State & Dependencies

| Item | Status | Action |
|---|---|---|
| `src/main.py` | FastAPI app, lifespan, global `AppException` handler, signup router | Register `login_router`. Nothing else changes. |
| `src/utils/auth.py` | Has `validate_hash_password`, `create_access_token`, `jwt_settings`, `TOKEN_TYPE` | Reuse as-is. No changes. |
| `src/db/mongo_connection.py` | Exists, `users` collection already listed | No change. |
| `users` collection | Written by signup: `username`, `username_normalized` (unique index), `password_hash`, `created_at` | Read only. |
| `src/repository/auth.py` (`AuthRepository`) | **Unused.** Queries the raw `username` (case-sensitive) and doesn't match the signup document shape. | Delete it as part of this feature (FR-5.4). |
| `frontend/services/login_api.py` | Done. Posts to `config.LOGIN_URL`, reads `access_token`/`token_type`, maps statuses to fixed messages. | No change. The contract in §3 matches what it expects. |
| `frontend/pages/login.py` + `frontend/services/session.py` | Store the token in `app.storage.user`, then redirect to `/upload` | Add `sessionStorage` storage (§6). |
| `/upload` page | Not built | Redirect target only. Out of scope. |

---

## 3. API Contract

### 3.1 Request

```
POST /api/login
Content-Type: application/json

{ "username": "<string>", "password": "<string>" }
```

| Field | Type | Rules |
|---|---|---|
| `username` | string | Trimmed before validation. 1–50 characters after trimming. |
| `password` | string | **Not trimmed.** 1–128 characters. |

- Extra fields are rejected (`extra="forbid"`).
- **The login schema is deliberately looser than signup.** It does not repeat signup's pattern or minimum lengths. A value that could never have been registered simply fails authentication with 401, so the format rules for registration are not revealed. The upper limits exist only to cap work per request.
- A password longer than 72 UTF-8 bytes can never match (signup rejects those). `validate_hash_password` returns `False` for it, which gives a normal 401.

### 3.2 Success Response — `200 OK`

```json
{
  "access_token": "<jwt>",
  "token_type": "bearer",
  "expires_in": 3600
}
```

| Field | Notes |
|---|---|
| `access_token` | JWT signed with `JWT_SECRET` / `JWT_ALGORITHM`. Claims: `sub` = user id (string of `_id`), `username` (as stored, original case), `iat`, `exp`. |
| `token_type` | Always `"bearer"` (`TOKEN_TYPE`). |
| `expires_in` | Seconds until `exp`, from `JWT_EXPIRES_IN`. Lets the frontend know the lifetime without decoding the token. |

The response never contains `_id`, `password`, `password_hash` or `username_normalized`.

### 3.3 Error Responses

| Status | Cause | Source | Message |
|---|---|---|---|
| `401` | Unknown username, wrong password, or stored user has no usable hash | Service → `AppException` | `"Invalid username or password."` |
| `422` | Body fails schema validation (missing field, empty after trimming, too long, extra field, wrong type) | FastAPI / Pydantic | FastAPI default `{ "detail": [...] }` |
| `500` | Database failure or token creation failure | Service → `AppException` | `"Something went wrong. Please try again later."` |

- The `AppException` body is the existing global shape: `{ "success": false, "error": "<msg>", "message": "<msg>" }`.
- A `401` response includes the header `WWW-Authenticate: Bearer` (RFC 7235). See FR-2.4.
- No error response ever contains a token.
- The frontend already maps `401` and `422` to "Invalid username or password." and `5xx` to the generic error, and never shows the server text (spec 02 §2.1).

---

## 4. Functional Requirements

### FR-1: Files & Naming (api-design.md §2)

| Layer | File | Name |
|---|---|---|
| Schemas | `src/schemas/login.py` | `LoginRequest`, `LoginResponse` |
| Repository | `src/repository/login.py` | `LoginRepository` (collection `users`) |
| Service | `src/services/login.py` | `LoginService` |
| Router | `src/api/login.py` | `login_router` |

### FR-2: Router (`src/api/login.py`)
- **FR-2.1** `login_router = APIRouter(prefix="/api/login", tags=["Login"])`.
- **FR-2.2** Register the route at path `""`, so the URL is exactly `/api/login` with no 307 redirect (same as signup FR-2.2).
- **FR-2.3** `@login_router.post("", response_model=LoginResponse, status_code=200)` on `async def login(payload: LoginRequest)`.
- **FR-2.4** The router calls the service with `await run_in_threadpool(_service.authenticate, payload)`, since bcrypt and pymongo block (same reason as signup NFR-3). No try/except, no business logic. `_service = LoginService()` is created at module level.
  - For the `WWW-Authenticate: Bearer` header on 401: add an optional `headers: dict | None = None` argument to `AppException` and have the global handler pass it to `JSONResponse`. Existing callers are unaffected.
- **FR-2.5** `src/main.py` registers the router with `app.include_router(login_router)`.

### FR-3: Schemas (`src/schemas/login.py`)
- **FR-3.1** `LoginRequest`:
  - `username: str = Field(min_length=1, max_length=50)`, with a `@field_validator("username", mode="before")` classmethod that strips whitespace.
  - `password: str = Field(min_length=1, max_length=128)`, not trimmed.
  - `model_config = ConfigDict(extra="forbid")`.
- **FR-3.2** `LoginResponse`: `access_token: str`, `token_type: str = "bearer"`, `expires_in: int`.
- **FR-3.3** `LoginRequest` does **not** inherit from or reuse `SignupRequest` (different rules, see §3.1).

### FR-4: Service (`src/services/login.py`)
`LoginService.authenticate(payload: LoginRequest) -> dict`:

1. **FR-4.1** Normalise: `username_normalized = payload.username.lower()`.
2. **FR-4.2** Look up the user with `self._repo.find_by_username_normalized(username_normalized)`. A `PyMongoError` is logged (type name only) and raised as `AppException(MSG_SERVER_ERROR, 500)`.
3. **FR-4.3** **Constant-work check.** If no user is found, or the document has no string `password_hash`, still run `AuthUtils.validate_hash_password(payload.password, DUMMY_HASH)` and discard the result. `DUMMY_HASH` is a module-level bcrypt hash created once with the same cost (12). This keeps the response time for an unknown username close to a wrong password, so timing does not reveal which usernames exist.
4. **FR-4.4** If the user is missing, has no usable hash, or `validate_hash_password(payload.password, user["password_hash"])` is `False`, raise `AppException(MSG_INVALID_CREDENTIALS, 401)`. Every case uses **the same message and status**.
5. **FR-4.5** On a match, create the token with `AuthUtils.create_access_token(str(user["_id"]), user["username"])`. A `JWTError` or `ValueError` is logged (type name only) and raised as `AppException(MSG_SERVER_ERROR, 500)`.
6. **FR-4.6** Return `{ "access_token", "token_type": TOKEN_TYPE, "expires_in" }`, with `expires_in` from `AuthUtils.jwt_settings()`.
7. **FR-4.7** Never catch and re-wrap an `AppException` (api-design.md §7).
8. **FR-4.8** The service is synchronous and creates `self._repo = LoginRepository()` in `__init__`.
9. **FR-4.9** Message constants: `MSG_INVALID_CREDENTIALS = "Invalid username or password."` and `MSG_SERVER_ERROR` (import from `src.services.signup` or move both to a shared module; do not define the string twice).

### FR-5: Repository (`src/repository/login.py`)
- **FR-5.1** `_collection` is a `@property` returning `MongoDBConnection.get_collection("users")`.
- **FR-5.2** `find_by_username_normalized(username_normalized: str) -> dict | None` uses `find_one` with the projection `{"_id": 1, "username": 1, "password_hash": 1}`. It uses the existing unique index; no new index is needed.
- **FR-5.3** It logs `logger.info` at entry with the username only. It never logs the returned document (it holds the hash).
- **FR-5.4** Delete the unused `src/repository/auth.py` (`AuthRepository`). Confirm with a grep that nothing imports it.

### FR-6: Frontend — Store the Token in `sessionStorage` (story AC 7)

> Follows the user story. Read Open Question 1 first: this reverses a deliberate security decision in spec 02.

- **FR-6.1** After a `2xx` login with an `access_token`, the login page writes the token to the browser's `sessionStorage` **before** redirecting:
  ```python
  await ui.run_javascript(
      f"sessionStorage.setItem('access_token', {json.dumps(token)});"
      f"sessionStorage.setItem('token_type', {json.dumps(token_type)});"
  )
  ui.navigate.to('/upload')
  ```
  - Values are passed through `json.dumps` so the token is a safely escaped JS string literal. Never build the script with unescaped f-string interpolation.
  - `sessionStorage` is per tab and is cleared when the tab closes. That is the intended lifetime.
- **FR-6.2** Put this in a helper in `frontend/services/session.py` (e.g. `store_browser_token(token, token_type)`), not inline in the page (NFR-5 of spec 02).
- **FR-6.3** Keep writing `app.storage.user` as today, so existing server-side code and tests keep working, unless Open Question 1 decides to drop it.
- **FR-6.4** If the JavaScript call fails or times out, log a warning (no token in the log) and still redirect. The login itself succeeded.
- **FR-6.5** If the response has no `access_token`, nothing is written and the redirect still happens (spec 02 FR-6.2 behaviour is unchanged).
- **FR-6.6** Update the tests that currently forbid `sessionStorage` in page code (`tests/security/test_login_security.py:119`, `tests/ui/test_signup_session.py:159`): they must allow it on the login page, and still assert the token never appears in the URL, logs or rendered markup.

### FR-7: Redirect (story AC 8)
- **FR-7.1** On success the user goes to `/upload` (already implemented by `SUCCESS_ROUTE`). The redirect happens after FR-6.1 finishes, so `/upload` can read the token.
- **FR-7.2** On any failure the user stays on `/login` (spec 02 FR-7, unchanged).

---

## 5. Non-Functional Requirements

### NFR-1: Security
- Unknown username and wrong password give the **same status, message and roughly the same timing** (FR-4.3, FR-4.4). No user enumeration through login.
- The password, the hash and the token are never logged, put in an exception message, or returned in an error body.
- Credentials travel only in the JSON body of a POST. Production must use HTTPS.
- The token is signed with `JWT_SECRET`. The app already refuses to start without it (signup FR-7.2).
- **`sessionStorage` risk:** any script running on the page (for example through an XSS bug) can read the token. NiceGUI renders user text with `ui.label` (escaped) and the project bans `ui.html` for user data; keep it that way.
- Rate limiting, account lockout and MFA are out of scope (§8). Without them, online password guessing is only limited by bcrypt's cost. Track this for a later story.

### NFR-2: Reliability
- MongoDB being down gives a clean `500`, never a traceback in the response.
- A user document missing `password_hash` (e.g. inserted by hand) gives `401`, not `500`.

### NFR-3: Performance
- p95 under 500 ms locally. bcrypt cost 12 is about 250 ms by design, and FR-4.3 means the unknown-user path costs the same.
- Blocking work runs in the threadpool (FR-2.4).

### NFR-4: Observability
- `logger.info("Login succeeded: username=%s", ...)`.
- `logger.warning("Login rejected: invalid credentials: username=%s", ...)`. The log does **not** say whether the user was missing or the password was wrong, so the log file cannot be used for enumeration either.
- `logger.error` on DB or token failures, with the exception type name only.

---

## 6. Acceptance Criteria

| ID | Given | When | Then |
|---|---|---|---|
| AC-1 | User `jane_doe` / `Secret123` exists (via signup) | POST `{"username":"jane_doe","password":"Secret123"}` | `200`. Body has `access_token`, `token_type: "bearer"`, `expires_in`. The token decodes with `JWT_SECRET` to `sub` = the user's `_id` and `username: "jane_doe"`. |
| AC-2 | `jane_doe` exists | POST with `"JANE_DOE"` or `"  jane_doe  "` | `200` (case-insensitive, trimmed). |
| AC-3 | `jane_doe` exists | POST with the wrong password | `401`, message "Invalid username or password.", header `WWW-Authenticate: Bearer`, no token. |
| AC-4 | No user `ghost` | POST `{"username":"ghost","password":"anything"}` | `401` with exactly the same body as AC-3. |
| AC-5 | `jane_doe` exists | POST with the right password but different case or trailing space | `401` (the password is case-sensitive and not trimmed). |
| AC-6 | — | Missing field, username blank after trimming, empty password, extra field, or non-string values | `422`. |
| AC-7 | — | Password of 100 characters | `401`, not `500`. |
| AC-8 | A user document has no `password_hash` | Log in as that user | `401`. |
| AC-9 | MongoDB is down | POST a valid body | `500`, generic message, no stack trace. |
| AC-10 | — | Compare the average response time of AC-3 and AC-4 over 20 requests each | Within ~20% of each other. |
| AC-11 | Any request | Inspect `logs/app.log` | No password, hash or token appears. |
| AC-12 | — | POST to `/api/login` | No 307 redirect. |
| AC-13 | Frontend and backend running, valid user | Log in through `/login` | `sessionStorage.getItem('access_token')` in the browser returns the token, and the user is on `/upload`. |
| AC-14 | AC-13 done | Close the tab, open `/upload` in a new tab | `sessionStorage` has no token. |
| AC-15 | Frontend running | Log in with a wrong password | User stays on `/login`, sees "Invalid username or password.", and nothing is written to `sessionStorage`. |

---

## 7. Testing

Follow api-design.md §11.

**Unit — `tests/unit/test_login_service.py`** (repository is a `MagicMock`; real bcrypt with a low-cost hash, or `AuthUtils` patched):
- Happy path: returns `access_token`, `token_type`, `expires_in`; `create_access_token` is called with `str(_id)` and the stored `username`.
- Username is lowercased for the lookup.
- User not found → `AppException` 401, **and** `validate_hash_password` is still called once (with `DUMMY_HASH`).
- Wrong password → 401 with the same message as not found.
- Document without `password_hash` → 401.
- `PyMongoError` on lookup → 500, message does not contain the password.
- `JWTError` / `ValueError` from token creation → 500.

**Schema — `tests/unit/test_login_schemas.py`**: username trimmed, blank rejected, max lengths, `extra="forbid"`, password not trimmed.

**E2E — `tests/e2e/test_login_api.py`** (`TestClient`, real test database, users created through `POST /api/signup`):
- AC-1 to AC-9, AC-11 and AC-12.
- Error body has both `error` and `message`.
- AC-10 as a loose timing test (mark it `slow` if it is flaky in CI).

**Frontend — update existing tests:**
- `tests/ui/test_login_page.py`: on success, `ui.run_javascript` is called with `sessionStorage.setItem('access_token', ...)` **before** navigation; not called on failure or when there is no token; a JS failure still redirects.
- Security tests: see FR-6.6.
- All existing signup and login tests still pass.

---

## 8. Out of Scope

- Rate limiting, account lockout, CAPTCHA, MFA.
- Refresh tokens, logout and token revocation.
- Protecting `/upload` (or any API) by checking the token. That needs its own story and spec.
- Building the `/upload` page.
- "Remember me", "forgot password" and password reset.
- Login by email.

---

## 9. Open Questions

1. **`sessionStorage` vs. server-side session (needs a decision before FR-6 is built).** The story asks for `sessionStorage`. Spec 02 chose `app.storage.user` on purpose, so the token is out of reach of page scripts, and security tests enforce that. Also, in NiceGUI the Python code (including a future `/upload` page that calls the API) runs on the server and cannot read `sessionStorage` directly; it would need a `run_javascript` round-trip. Options:
   - **(a) Follow the story:** write to `sessionStorage` and keep `app.storage.user` (what this spec describes).
   - **(b) Keep server-side only** and change the story's AC 7. Safer, and simpler for NiceGUI.

   Recommendation: **(b)**, unless something will run in the browser and needs the raw token.
2. **AC 1 typo:** confirm that `POST /api/signup` in the acceptance criteria means `POST /api/login`.
3. **`expires_in` in the response:** fine to add, or keep the response to `access_token` + `token_type` only?
4. **`WWW-Authenticate` header:** needs a small change to `AppException` (an optional `headers` argument). OK, or skip the header?
5. **`auth-skill.md`** still describes `/api/auth/login` with email and a redirect to `/dashboard`. Update it to match specs 02–04?
