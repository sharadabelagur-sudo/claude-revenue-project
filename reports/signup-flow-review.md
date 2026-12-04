# Signup Flow Review

| Field | Value |
|---|---|
| Date | 2026-11-17 |
| Scope | `POST /api/signup` backend (`src/api`, `src/services`, `src/repository`, `src/schemas`, `src/utils/auth.py`, `src/main.py`, `src/db`, `src/logging`) and the frontend signup client/page (`frontend/pages/signup.py`, `frontend/services/signup_api.py`, `api_common.py`, `session.py`) |
| Reference | `.claude/specs/03-signup-api.md`, `.claude/rules/api-design.md`, `CLAUDE.md` |
| Focus | Bugs, security, architecture violations, error handling, logging |
| Test status | `tests/unit/test_signup_service.py` + `tests/e2e/test_signup_api.py`: **31 passed** (real MongoDB, no skips) |

## Summary

The implementation is solid overall. Layering follows the rules, passwords are bcrypt-hashed at cost 12, the unique index guards against duplicate users, and secrets are kept out of logs. The test suite covers every acceptance criterion.

The review found **1 high**, **4 medium** and **5 low** issues. Findings marked **Verified** were reproduced by running code. The others come from reading the code.

| # | Severity | Area | Finding | Verified |
|---|---|---|---|---|
| H1 | High | Bug / error handling | A bad `JWT_ALGORITHM` passes the startup check. Signup then creates the user and returns a plain-text 500, and every retry gets 409 | ✅ |
| M1 | Medium | Security | 422 responses echo the plaintext password back in `detail[].input` | ✅ |
| M2 | Medium | Bug / reliability | If MongoDB is unreachable at startup, the unique index is never created and nothing retries | — |
| M3 | Medium | Error handling | No catch-all exception handler, so unexpected errors break the error-body contract | ✅ |
| M4 | Medium | Security | Any non-empty `JWT_SECRET` is accepted, even 1 character | ✅ |
| L1 | Low | Logging | `LOG_LEVEL` in `.env` is ignored, and an invalid value crashes startup | ✅ (order) |
| L2 | Low | Architecture | Unused `AuthRepository` writes `users` documents without `username_normalized` | — |
| L3 | Low | Security | bcrypt-heavy endpoint with no rate limit (out of scope in the spec) | — |
| L4 | Low | UX / error handling | Raw Pydantic messages, including a regex, are shown to users | ✅ |
| L5 | Low | Nits | Unused router logger, log path depends on the working directory | — |

---

## High

### H1. A bad `JWT_ALGORITHM` creates the account, then fails with a non-contract 500, and every retry gets 409

**Where:** [src/utils/auth.py:41](../src/utils/auth.py#L41), [src/services/signup.py:68-73](../src/services/signup.py#L68-L73)

**Problem:**
1. `jwt_settings()` checks that `JWT_SECRET` and `JWT_EXPIRES_IN` are set, but accepts any `JWT_ALGORITHM` string. The fail-fast startup check (FR-7.2 / AC-15) does not catch a typo such as `HS265`, or an asymmetric algorithm such as `RS256` used with an HMAC secret.
2. With such an algorithm, `jose.jwt.encode` raises `jose.exceptions.JWSError`. That is neither a `JWTError` nor a `ValueError`, so the service's `except (JWTError, ValueError)` misses it.
3. The exception reaches Starlette, which returns `500 text/plain "Internal Server Error"` instead of the `{success, error, message}` body.
4. The token step runs **after** the insert, so the user document already exists. When the user retries, they get *"Username is already taken."* for an account they think was never created.

**Reproduction** (real MongoDB, `JWT_ALGORITHM=HS265`):
```
first : 500 text/plain; charset=utf-8 'Internal Server Error'
users in DB after failed signup: 1
retry : 409 {"success":false,"error":"Username is already taken.", ...}
```

**Fix:**
- In `jwt_settings()`, allow only HMAC algorithms and raise `ValueError` for anything else, so the app refuses to start:
  ```python
  SUPPORTED_JWT_ALGORITHMS = {"HS256", "HS384", "HS512"}
  if algorithm not in SUPPORTED_JWT_ALGORITHMS:
      raise ValueError(f"JWT_ALGORITHM must be one of {sorted(SUPPORTED_JWT_ALGORITHMS)}")
  ```
- In the service, catch the base class `jose.exceptions.JOSEError` instead of `JWTError`.
- Optional: generate the `ObjectId` in the service and sign the token **before** inserting, so a token failure never leaves an orphan account. The repository's `insert()` would then accept a document that already has an `_id`.
- Add a unit test with `JWT_ALGORITHM=HS265` for both startup and `register()`.

---

## Medium

### M1. 422 responses echo the plaintext password

**Where:** FastAPI's default `RequestValidationError` handler (no override in [src/main.py](../src/main.py))

**Problem:** Pydantic v2 puts the rejected value in `detail[].input`. For a missing field, `input` is the **whole request body**. Reproduced:
```
{"password":"Secret123"}                     -> 422 ... "input":{"password":"Secret123"}
{"username":"jane_doe","password":"short1"}  -> 422 ... "input":"short1"
password of 73 chars                         -> 422 ... "input":"aaaa…"
```
The password goes back only to the client that sent it. But response bodies are often captured by reverse proxies, API gateways, APM tools and browser devtools or HAR exports. This conflicts with NFR-1: *"The password and its hash never appear in logs, exception messages or responses."* The frontend only uses `detail[0].msg`, so removing `input` breaks nothing.

**Fix:** Register a `RequestValidationError` handler that removes `input` (and `ctx`) from each error. That keeps the `detail[].msg` shape the frontend relies on. Optionally, add `success` and `message` keys so 422 bodies match the §3.4 contract. Add an e2e test asserting the password never appears in a 422 body.

### M2. Unique index silently missing if MongoDB is down at startup

**Where:** [src/main.py:36-40](../src/main.py#L36-L40)

**Problem:** If `ensure_indexes()` fails, the error is logged (exception type only) and the app keeps serving. Nothing retries it. The unique index is the **only** real guard against duplicates (NFR-2): the pre-check is racy. So after a cold start where MongoDB comes up after the API (common with `docker-compose`), the app accepts concurrent duplicate and case-variant signups until someone restarts it. The same applies if existing data violates the index, for example documents written without `username_normalized` (see L2). Then `create_index` raises `OperationFailure`, which is swallowed the same way.

**Fix (pick one):**
- Fail startup when the index cannot be created. This is consistent with the JWT fail-fast policy, and `docker-compose` `depends_on: condition: service_healthy` handles ordering.
- Or keep serving, but have the repository retry `ensure_indexes()` (once, guarded by a flag) before the first insert, and refuse to insert until it succeeds.

In both cases, log at `error` with the exception message as well as the type. Index errors do not contain secrets.

### M3. No catch-all exception handler

**Where:** [src/main.py:48-54](../src/main.py#L48-L54)

**Problem:** Only `AppException` is handled. Anything else that escapes, such as the `JWSError` in H1, a `bson` error (not a `PyMongoError`), or a future bug, returns `text/plain "Internal Server Error"`. That breaks the documented error contract, and nothing logs it under the app's own logger name. The frontend copes, because every 5xx maps to a generic message. Other API clients and monitoring do not.

**Fix:** Add `@app.exception_handler(Exception)`. It should call `logger.exception("Unhandled error on %s", request.url.path)` and return the generic 500 body with `success`, `error` and `message`. Never put `str(exc)` in the response.

### M4. Weak `JWT_SECRET` accepted

**Where:** [src/utils/auth.py:38-40](../src/utils/auth.py#L38-L40)

**Problem:** Any non-empty secret passes. Reproduced with `JWT_SECRET=x`. An HS256 token is offline-brute-forceable when the secret is short or guessable. Anyone who gets one signup token, which is free to obtain, can then forge a token for any `sub` or `username`.

**Fix:** Require at least 32 bytes (RFC 7518 §3.2 requires a key at least as long as the hash output). Fail startup otherwise, and document `openssl rand -hex 32` in `CLAUDE.md` / README.

---

## Low

### L1. `LOG_LEVEL` from `.env` is ignored, and an invalid value crashes startup

**Where:** [src/main.py:3-17](../src/main.py#L3-L17), [src/logging/logger.py:22](../src/logging/logger.py#L22)

`setup_logging()` reads `LOG_LEVEL` at line 5, and `.env` is loaded only at line 17. So `LOG_LEVEL=DEBUG` in `.env` has no effect: only a real environment variable works. Also, `root.setLevel("VERBOSE")` raises `ValueError` at import time, so a typo crashes the app with an unclear traceback.

The spec itself (FR-7.1) prescribes this order. **Fix:** call `load_dotenv()` before `setup_logging()` (it doesn't log anything that matters), and fall back to `INFO` with a warning on an unknown level. Update FR-7.1.

### L2. Unused `AuthRepository` would corrupt the `users` collection

**Where:** [src/repository/auth.py](../src/repository/auth.py)

This second repository for `users` is not referenced anywhere. However:
- `insert_user()` writes documents without `username_normalized`. The unique index treats a missing field as `null`, so the second such insert fails with `DuplicateKeyError`. Any such documents also escape the case-insensitive uniqueness check.
- `find_by_username()` matches `username` exactly (case-sensitive). If login is built on it, `JANE_DOE` cannot log in as `Jane_Doe`, which contradicts the case-insensitive identity signup enforces.
- It has no `ensure_indexes`, and it logs with f-strings instead of lazy `%s` formatting.

**Fix:** Delete it, or merge both into a single `UsersRepository` (spec 03 open question 6) before the login API is built. Lookups should always go through `username_normalized`.

### L3. Unauthenticated bcrypt endpoint with no rate limiting

Each signup costs about 250 ms of CPU (bcrypt cost 12) in a threadpool that defaults to 40 workers. A few dozen concurrent requests can saturate the API. Usernames are cheap to generate, so the duplicate pre-check does not throttle anything. The spec lists rate limiting as out of scope (§7). Track it before production: a per-IP limit at the reverse proxy, or `slowapi`.

### L4. Raw Pydantic messages shown to users

**Where:** [frontend/services/signup_api.py:52-63](../frontend/services/signup_api.py#L52-L63), [frontend/services/validation.py](../frontend/services/validation.py)

Client-side validation only checks that fields are non-empty. Every other rule (username 3–50 characters and the character pattern, password of at least 8 characters) is found only through a 422, and the user sees Pydantic's text verbatim. For example: *"String should match pattern '^[A-Za-z0-9_.-]+$'"*. This is spec 03 open question 3. **Fix:** mirror the rules in `validation.py` with friendly hints, and/or map 422 `loc` and `type` to user-facing messages on the backend (fits naturally with the M1 handler).

### L5. Nits

- [src/api/signup.py:12](../src/api/signup.py#L12): `logger` is declared but never used. Harmless, and the rules ask every module to declare one, so this is informational only.
- [src/logging/logger.py:8](../src/logging/logger.py#L8): `LOG_DIR = Path("logs")` is relative to the working directory. Starting the app from another folder writes logs elsewhere, and the AC-12 test then checks the wrong file and passes vacuously. Anchor it to the project root (`Path(__file__).resolve().parents[2] / "logs"`) or make it configurable.
- `pyproject.toml` requires Python `>=3.14`, while `CLAUDE.md` says 3.12 (spec open question 5, still open).

---

## What's done well

- **Architecture:** the router → service → repository → db layering is followed exactly. The router has no try/except and no logic. Only the repository touches `MongoDBConnection`. `AppException` is never re-wrapped (the unit test `test_app_exception_from_repo_is_not_rewrapped` covers this). The `run_in_threadpool` deviation is documented and justified (NFR-3).
- **Password handling:** bcrypt cost 12 with a random salt. The 72-*byte* limit is checked in the service, which catches multi-byte passwords that pass the 72-*character* schema check. The password is never trimmed, and the hash is never returned.
- **Duplicates:** case-insensitive uniqueness via `username_normalized` plus a unique index. `DuplicateKeyError` is mapped to 409, and the concurrency test (AC-11) proves it works.
- **Logging hygiene:** only usernames and exception *type names* are logged. The pattern restricts usernames to `[A-Za-z0-9_.-]`, which rules out log injection. `pymongo` DEBUG command logs, which contain full documents, are suppressed. Repository `insert()` deliberately never logs the document.
- **Response safety:** `SignupResponse` exposes no internal fields. The pre-check projection fetches only `_id`. Error bodies carry no token.
- **Frontend:** the token is kept server-side in `app.storage.user` and excluded from `repr` (`field(repr=False)`). Error text is rendered with `ui.label`, never as HTML. 5xx bodies are never shown to users. Any server message containing the password is replaced with a generic one. The previous session is cleared on every signup.

## Recommended order of fixes

1. **H1**: validate `JWT_ALGORITHM` at startup and catch `JOSEError` (small change, prevents orphan accounts).
2. **M1 + M3 + L4**: add `RequestValidationError` and catch-all `Exception` handlers in `main.py` together.
3. **M4**: enforce a minimum `JWT_SECRET` length.
4. **M2**: make the unique index guaranteed.
5. **L1, L2**: fix the dotenv/logging order; remove or merge `AuthRepository` before login work starts.
