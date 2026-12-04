# Feature Spec: Signup API (Backend)

| Field | Value |
|---|---|
| Feature | User registration endpoint (backend) |
| Endpoint | `POST /api/signup` |
| Stack | FastAPI (`src/`), MongoDB (pymongo), bcrypt |
| Rules | [.claude/rules/api-design.md](../.claude/rules/api-design.md), [CLAUDE.md](../CLAUDE.md) |
| Consumer | Signup page — [.claude/specs/01-signup-page-ui.md](../.claude/specs/01-signup-page-ui.md), client in [frontend/services/signup_api.py](../frontend/services/signup_api.py) |
| Status | Draft |

---

## 1. User Story

> As a **new user**, I want to **create an account with a username and password**, so that I can **get into the application and upload files**.

The signup page is already built. It sends `POST {API_URL}/api/signup` with `{ "username", "password" }` and expects a `2xx` on success. This spec defines the backend endpoint that receives that request, checks it, stores the user with a hashed password, and returns a safe response.

### 1.1 Analysis of the Story

| Story element | Backend implication |
|---|---|
| "new user" | The username must not exist yet. A duplicate gets **409 Conflict**. |
| "create an account" | Store a user document in the `users` collection and return **201 Created**. |
| "username and password" | Accept exactly these two fields. **No email** (this differs from `auth-skill.md`; see §9). |
| "get into the application" | Signup **does** sign the user in: the `201` body carries a JWT (`access_token`, `token_type`), which the frontend stores in its session (spec 01 FR-8). See FR-4.10. |
| "securely" (implied) | Hash with bcrypt, never store or log the plaintext password, and never return the hash. |

---

## 2. Current State & Dependencies

| Item | Status | Action |
|---|---|---|
| `src/main.py` | Stub (prints "Hello") | Replace with the FastAPI app, startup DB connect, the global `AppException` handler and router registration. Serve on port 8000. |
| `src/db/mongo_connection.py` | Missing | Create the `MongoDBConnection` singleton (`connect()`, `get_collection()`). |
| `src/utils/exception.py` | Missing | Create `AppException(message, status_code=400)`. |
| `src/utils/auth.py` | Missing | Create `AuthUtils` with `hash_password()`, `validate_hash_password(plain, hashed)`, `jwt_settings()`, `create_access_token(user_id, username)` and `decode_access_token(token)`. |
| `JWT_SECRET` in `.env` | Required | The app refuses to start without it (FR-7.2). `JWT_ALGORITHM` (default `HS256`) and `JWT_EXPIRES_IN` (seconds, default `3600`) are optional. |
| `src/logging/logger.py` | Missing | Create idempotent `setup_logging()` that writes to the console and to `logs/app.log`. |
| Dependencies | Missing in `pyproject.toml` | `uv add fastapi uvicorn pymongo bcrypt python-jose`. |
| MongoDB | `docker-compose.yaml` | Must be running; reached through `MONGO_URI` / `DATABASE_NAME` in `.env`. |

---

## 3. API Contract

### 3.1 Request

```
POST /api/signup
Content-Type: application/json

{ "username": "<string>", "password": "<string>" }
```

| Field | Type | Rules |
|---|---|---|
| `username` | string | Trimmed before validation. 3–50 characters. Pattern `^[A-Za-z0-9_.-]+$`. |
| `password` | string | **Not trimmed.** 8–72 characters, and at most **72 bytes** in UTF-8 (bcrypt's input limit). |

Unknown extra fields are rejected (`model_config = ConfigDict(extra="forbid")`).

### 3.2 Success Response — `201 Created`

```json
{
  "id": "6740c0ffee0000000000abcd",
  "username": "jane_doe",
  "created_at": "2026-11-17T10:15:00Z",
  "access_token": "<jwt>",
  "token_type": "bearer"
}
```

`access_token` / `token_type` have the same shape as the login response, so the frontend stores both the same way.

The response must never include `_id`, `password`, `password_hash` or `username_normalized`. Error responses (4xx/5xx) never include a token.

### 3.3 Error Responses

| Status | Cause | Source | Body |
|---|---|---|---|
| `422` | Schema validation fails (missing field, length, pattern, extra field) | FastAPI / Pydantic | `{ "detail": [ { "msg": "...", ... } ] }` (FastAPI default) |
| `400` | Business validation fails that the schema cannot express (e.g. password over 72 bytes) | Service → `AppException` | Error body, see §3.4 |
| `409` | Username already taken (case-insensitive) | Service → `AppException` | `"Username is already taken."` |
| `500` | Database or hashing failure | Service → `AppException` | `"Something went wrong. Please try again later."` |

### 3.4 Error Body Shape — ⚠ needs alignment

`CLAUDE.md` / `api-design.md` §7 say the global handler returns `{ "success": false, "error": "<message>" }`.
The frontend ([signup_api.py](../frontend/services/signup_api.py) `_message_from_body`) reads **`message`**, then **`detail`**. It **never reads `error`**, so it would always fall back to its generic text.

**Decision for this feature:** the global handler returns **both** keys, so both the documented contract and the existing client work:

```json
{ "success": false, "error": "Username is already taken.", "message": "Username is already taken." }
```

Update `api-design.md` §7 to match, or change the frontend to read `error`. This must be settled before implementation (§9, Q2).

---

## 4. Functional Requirements

### FR-1: Files & Naming (api-design.md §2)

| Layer | File | Name |
|---|---|---|
| Schemas | `src/schemas/signup.py` | `SignupRequest`, `SignupResponse` |
| Repository | `src/repository/signup.py` | `SignupRepository` (collection `users`) |
| Service | `src/services/signup.py` | `SignupService` |
| Router | `src/api/signup.py` | `signup_router` |

> The `users` collection will also be used by login. If a later spec adds a `UsersRepository`, `SignupRepository` can be merged into it. For now this follows the one-file-per-feature rule.

### FR-2: Router (`src/api/signup.py`)
- **FR-2.1** `signup_router = APIRouter(prefix="/api/signup", tags=["Signup"])`.
- **FR-2.2** The route is registered at path `""` (not `"/"`), so the URL is exactly `/api/signup`. A trailing-slash route would cause a 307 redirect on the frontend's POST.
- **FR-2.3** `@signup_router.post("", response_model=SignupResponse, status_code=201)` on an `async def signup(payload: SignupRequest)`.
- **FR-2.4** The router only calls `_service.register(payload)`. It has no try/except and no business logic. `_service = SignupService()` is created at module level.
- **FR-2.5** `src/main.py` registers the router with `app.include_router(signup_router)`.

### FR-3: Schemas (`src/schemas/signup.py`)
- **FR-3.1** `SignupRequest`:
  - `username: str = Field(min_length=3, max_length=50, pattern=r"^[A-Za-z0-9_.-]+$")`
  - `password: str = Field(min_length=8, max_length=72)`
  - A `@field_validator("username", mode="before")` classmethod strips whitespace, so length and pattern are checked on the trimmed value.
  - `extra="forbid"`.
- **FR-3.2** `SignupResponse`: `id: str`, `username: str`, `created_at: datetime`, `access_token: str`, `token_type: str = "bearer"`.
- **FR-3.3** Request and response are separate models (api-design.md §4).

### FR-4: Service (`src/services/signup.py`)
`SignupService.register(payload) -> dict`:
1. **FR-4.1** Normalise: `username_normalized = payload.username.lower()`.
2. **FR-4.2** Reject a password over 72 UTF-8 bytes with `AppException("Password is too long.", 400)`. Non-ASCII characters can pass the 72-*character* schema check and still go over bcrypt's byte limit.
3. **FR-4.3** Check uniqueness with `self._repo.find_by_username_normalized(...)`. If found, raise `AppException("Username is already taken.", 409)`.
4. **FR-4.4** Hash with `AuthUtils.hash_password(payload.password)` (bcrypt, random salt).
5. **FR-4.5** Insert `{ username, username_normalized, password_hash, created_at: utcnow }`.
6. **FR-4.6** **Race condition:** if the insert raises `pymongo.errors.DuplicateKeyError` (two concurrent signups), raise `AppException("Username is already taken.", 409)`.
7. **FR-4.7** Any other pymongo or bcrypt error: log with `logger.error` (without the password) and raise `AppException("Something went wrong. Please try again later.", 500)`. An `AppException` is never caught and re-wrapped.
8. **FR-4.8** Return `{ "id", "username", "created_at", "access_token", "token_type" }`. The username is returned as the user typed it (trimmed), not lowercased.
9. **FR-4.9** The service is synchronous and creates `self._repo = SignupRepository()` in `__init__`.
10. **FR-4.10** **Issue a JWT** after a successful insert with `AuthUtils.create_access_token(user_id, username)`:
    - Claims: `sub` = user id, `username`, `iat`, `exp` = now + `JWT_EXPIRES_IN`.
    - Signed with `JWT_SECRET` / `JWT_ALGORITHM` from the environment via `python-jose`.
    - No token is created when signup fails at any earlier step.
    - A `JWTError` / `ValueError` is logged (type name only) and raised as `AppException(MSG_SERVER_ERROR, 500)`.
    - The token is never logged.

### FR-5: Repository (`src/repository/signup.py`)
- **FR-5.1** `_collection` is a `@property` returning `MongoDBConnection.get_collection("users")`.
- **FR-5.2** `find_by_username_normalized(name) -> dict | None`.
- **FR-5.3** `insert(document) -> str` returns `str(inserted_id)`.
- **FR-5.4** `ensure_indexes()` creates a **unique index** on `username_normalized`. It is called once at app startup, after `MongoDBConnection.connect()`.
- **FR-5.5** Every public method logs `logger.info` at entry. The log never includes the document, which holds the hash.
- **FR-5.6** Add `users` to the collections index comment in `src/db/mongo_connection.py`.

### FR-6: Stored Document (`users` collection)

```json
{
  "_id": ObjectId,
  "username": "Jane_Doe",
  "username_normalized": "jane_doe",
  "password_hash": "$2b$12$...",
  "created_at": ISODate
}
```

### FR-7: App Bootstrap (`src/main.py`)
- **FR-7.1** Call `setup_logging()` first, then load `.env`.
- **FR-7.2** On startup (lifespan): first `AuthUtils.jwt_settings()`, which fails fast if `JWT_SECRET` is missing or `JWT_EXPIRES_IN` is invalid. Then `MongoDBConnection.connect(MONGO_URI, DATABASE_NAME)`, then `SignupRepository().ensure_indexes()`.
- **FR-7.3** Register the global `AppException` handler, which returns the body in §3.4 with `exc.status_code`.
- **FR-7.4** `python -m src.main` starts uvicorn on port 8000.

---

## 5. Non-Functional Requirements

### NFR-1: Security
- Passwords are hashed with bcrypt (cost factor ≥ 12). Plaintext is never stored.
- The password and its hash never appear in logs, exception messages or responses. Log only the username and the outcome.
- Uniqueness is case-insensitive (`Jane` and `jane` are the same user), which blocks look-alike accounts.
- The 409 response does reveal that a username exists. The signup UI story accepts this, since it shows "Username is already taken." Login must not do the same (see login spec).
- Rate limiting and CAPTCHA are out of scope (§7). Production must sit behind HTTPS.

### NFR-2: Reliability
- The unique index is the real guard against duplicates. The pre-check in FR-4.3 exists only to give a friendly message on the common path.
- A missing DB connection surfaces as `AppException` → 500, never as an unhandled traceback.

### NFR-3: Performance
- p95 under 500 ms locally. bcrypt cost 12 takes roughly 250 ms by design.
- The bcrypt and pymongo calls are blocking. FastAPI runs sync work in a threadpool only for `def` routes, and the rules require `async def` routes, so the router should call the service through `starlette.concurrency.run_in_threadpool`. Otherwise one signup blocks the event loop. **Note:** this is a small deviation from the router template in api-design.md §3, kept to one line.

### NFR-4: Observability
- `logger.info("Signup succeeded: username=%s", ...)` and `logger.warning("Signup rejected: username taken: %s", ...)`.
- `logger.error` on DB or hashing failures, with the exception type and no secrets.

---

## 6. Acceptance Criteria

| ID | Given | When | Then |
|---|---|---|---|
| AC-1 | No user `jane_doe` exists | POST `{"username":"jane_doe","password":"Secret123"}` | `201`, body has `id`, `username: "jane_doe"`, `created_at`, `access_token` and `token_type: "bearer"`. No password fields. The token decodes with `JWT_SECRET` to `sub` = `id` and `username` = `"jane_doe"`. |
| AC-2 | AC-1 has run | The same request is sent again | `409`, `message` = "Username is already taken." |
| AC-3 | `jane_doe` exists | POST with `"JANE_DOE"` | `409` (case-insensitive). |
| AC-4 | — | POST `{"username":"  bob  ", ...}` | Stored and returned as `"bob"`. |
| AC-5 | — | Username missing, under 3 or over 50 chars, or containing a space or `@` | `422`. |
| AC-6 | — | Password missing or under 8 characters | `422`. |
| AC-7 | — | Password of 72 characters but over 72 UTF-8 bytes | `400`, "Password is too long." |
| AC-8 | — | Body has an extra field (e.g. `"role":"admin"`) | `422`. |
| AC-9 | A user was created | Read the DB document | `password_hash` starts with `$2b$`, and `AuthUtils.validate_hash_password(plain, hash)` is `True`. No plaintext field exists. |
| AC-10 | MongoDB is down | POST a valid body | `500`, a generic message, and no stack trace in the response. |
| AC-11 | Two identical requests at the same time | Both are sent concurrently | Exactly one `201` and one `409`. |
| AC-12 | Any request | Inspect `logs/app.log` | The password, hash and access token never appear. |
| AC-14 | — | Any `4xx`/`5xx` response | The body contains no `access_token`. |
| AC-15 | `JWT_SECRET` is not set | Start the app | Startup fails with a clear error. |
| AC-13 | The frontend is running against this backend | Sign up through `/signup` | Redirect to `/upload`. A duplicate shows "Username is already taken." |

---

## 7. Out of Scope

- Token refresh, revocation and logout.
- An email field, email verification or password reset.
- Password strength rules beyond length (no complexity rules).
- Rate limiting, CAPTCHA, MFA.
- `POST /api/login` and protecting the `/upload` route (separate spec).
- User roles or profiles.

---

## 8. Testing

Follow api-design.md §11.

**Unit — `tests/unit/test_signup_service.py`** (repository replaced with `MagicMock`; `AuthUtils.hash_password` patched):
- Happy path: the insert is called with `username_normalized` and `password_hash`, and with no `password` key. The return value has `id`, `username` and `created_at`.
- Duplicate found by the pre-check → `AppException` 409.
- `DuplicateKeyError` on insert → 409.
- Generic pymongo error → 500, and the message does not contain the password.
- Password over 72 bytes → 400.
- Username lowercased for the lookup and kept as typed in the response.

**Schema — `tests/unit/test_signup_schemas.py`**: trimming, length limits, pattern, `extra="forbid"`, password not trimmed.

**E2E — `tests/e2e/test_signup_api.py`** (`TestClient`, a real test DB such as `decision_intelligence_test`, dropped per test):
- AC-1 through AC-9 and AC-11.
- The URL is exactly `/api/signup`, with no 307 redirect.
- The error body contains `message` (and `error`), per §3.4.

> Note: `tests/unit/test_signup_api.py` already exists and tests the **frontend** client. Keep the new backend test names as listed above to avoid confusion.

---

## 9. Open Questions

1. ~~**Token on signup?**~~ **Resolved: yes.** Signup returns `{access_token, token_type}` (FR-4.10), and the frontend stores it in its session (spec 01 FR-8).
2. **Error body key** (§3.4): return both `error` and `message` (recommended), or change the frontend?
3. **Password minimum of 8:** the UI spec has no password policy, so a short password reaches the backend and the user sees Pydantic's 422 message ("String should have at least 8 characters"). Accept that, or add a matching hint in the UI?
4. **`auth-skill.md` conflict:** it describes `POST /api/auth/signup` with `email`. This spec follows the user story and the built frontend (`/api/signup`, `username`). Update the skill file?
5. **Python version:** `pyproject.toml` requires `>=3.14`, while `CLAUDE.md` says 3.12. Which one is correct?
6. **Repository naming:** keep `SignupRepository`, or introduce a shared `UsersRepository` now, since login will need the same collection?
