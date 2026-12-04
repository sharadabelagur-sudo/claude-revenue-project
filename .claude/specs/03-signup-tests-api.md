# Test Spec 03: Signup API (Backend)

| Field | Value |
|---|---|
| Feature spec | [03-signup-spec.md](03-signup-spec.md) |
| Scope | Backend `POST /api/signup`: schemas, service, repository, router, app bootstrap and the shared foundations it needs (`AppException`, `MongoDBConnection`, `AuthUtils`, `setup_logging`) |
| Out of scope | The NiceGUI signup page and its client (covered by [01-signup-page-test-ui.md](01-signup-page-test-ui.md)) |
| Test framework | `pytest`, `fastapi.testclient.TestClient`, `unittest.mock`, real MongoDB for DB-backed tests |
| Rules | [api-design.md §11](../rules/api-design.md) |
| Status | Draft |

## 1. Purpose

This document defines the tests that prove the signup API meets its feature spec. Every case traces back to a functional requirement (FR), non-functional requirement (NFR) or acceptance criterion (AC) in [03-signup-spec.md](03-signup-spec.md). §9 maps every AC to its tests.

The plan has four levels:

| Level | What is real | What is faked | Speed |
|---|---|---|---|
| **Unit** (§3) | One class or function | Everything it calls (repository, `AuthUtils`, pymongo) | ms |
| **Integration** (§4) | Router + service + schemas + exception handler (§4.1), or repository + MongoDB (§4.2) | The repository (§4.1) or nothing (§4.2) | ms / tens of ms |
| **End-to-end** (§5) | The full stack: HTTP → MongoDB → HTTP | Nothing | ~250 ms per signup (bcrypt) |
| **Security** (§6) | Mostly the full stack | Nothing, except where a failure must be forced | mixed |

Edge cases are grouped in §7 and also referenced from the levels above.

## 2. Test Setup

### 2.1 Units under test

These names come from feature spec §4. If the implementation names them differently, update this table.

| Unit | Location | Spec ref |
|---|---|---|
| `SignupRequest`, `SignupResponse` | `src/schemas/signup.py` | FR-3 |
| `SignupService.register(payload) -> dict` | `src/services/signup.py` | FR-4 |
| `SignupRepository` (`find_by_username_normalized`, `insert`, `ensure_indexes`) | `src/repository/signup.py` | FR-5 |
| `signup_router`, `signup()` | `src/api/signup.py` | FR-2 |
| `app`, lifespan, `AppException` handler | `src/main.py` | FR-7 |
| `AppException` | `src/utils/exception.py` | §2 |
| `MongoDBConnection` | `src/db/mongo_connection.py` | §2 |
| `AuthUtils.hash_password`, `AuthUtils.validate_hash_password` | `src/utils/auth.py` | §2, FR-4.4 |
| `setup_logging()` | `src/logging/logger.py` | §2, FR-7.1 |

### 2.2 Test layout

The names avoid clashing with the existing **frontend** tests (`tests/unit/test_signup_api.py`, `tests/security/test_signup_security.py`).

```
tests/
  conftest.py                         # existing (frontend); shared PASSWORD sentinel
  unit/
    test_signup_schemas.py            # §3.1
    test_signup_service.py            # §3.2
    test_signup_repository.py         # §3.3
    test_auth_utils.py                # §3.4
    test_app_exception.py             # §3.5
    test_mongo_connection.py          # §3.6
    test_logger.py                    # §3.7
  integration/
    conftest.py                       # api_client (mocked repo), mongo_db fixtures
    test_signup_router.py             # §4.1
    test_signup_repository_db.py      # §4.2
  e2e/
    conftest.py                       # e2e_client (real app + test DB)
    test_signup_api.py                # §5
  security/
    test_signup_api_security.py       # §6
```

Edge cases (§7) live in the file for their level. Their IDs (`EDGE-*`) appear in the test names.

### 2.3 Fixtures

| Fixture | Scope | Behaviour |
|---|---|---|
| `PASSWORD` | constant | Reuse the existing sentinel `S3cr3t-P@ss!` from `tests/conftest.py`. Security tests scan logs and responses for it. |
| `mock_repo` | function | `MagicMock(spec=SignupRepository)`. `find_by_username_normalized` returns `None` and `insert` returns `"6740c0ffee0000000000abcd"`. |
| `service` | function | `SignupService()` with `_repo` replaced by `mock_repo`. |
| `fast_hash` | function | Patches `AuthUtils.hash_password` to return `"$2b$12$fakehash..."`, so unit tests don't pay the bcrypt cost. |
| `api_client` | function | `TestClient(app)` **not** used as a context manager, so the lifespan (and its MongoDB connect) doesn't run. `src.api.signup._service._repo` is replaced by `mock_repo`. |
| `mongo_db` | session | Connects with `MongoDBConnection.connect(MONGO_URI, "decision_intelligence_test")` and `serverSelectionTimeoutMS=1000`. If MongoDB is unreachable it calls `pytest.skip("MongoDB not available")`, so the unit suite still runs offline. |
| `clean_users` | function | Drops `users` and calls `SignupRepository().ensure_indexes()` before each DB-backed test. |
| `e2e_client` | function | Sets `DATABASE_NAME=decision_intelligence_test`, then yields `with TestClient(app) as c` so the real lifespan (connect + `ensure_indexes`) runs. Depends on `clean_users`. |
| `log_file` | function | Points `logs/app.log` at `tmp_path`, or reads the real file and takes a byte offset before the test, so the test only scans its own lines. Combined with `caplog` at `DEBUG`. |

**Environment rules**
- Set `MONGO_URI`, `DATABASE_NAME` and the JWT variables **before** importing `src.main`, the same way the root conftest sets `API_URL` for the frontend.
- The test DB name must end in `_test`. The `mongo_db` fixture asserts this before dropping anything, so a misconfigured `.env` can never wipe the real `users` collection.
- `MongoDBConnection` is a singleton. Add a fixture that resets its internal state between unit tests in §3.6.

### 2.4 Commands

```sh
docker compose up -d mongo                 # needed for §4.2, §5, and DB-backed §6 and §7 cases
uv run pytest tests/unit -k "signup or auth_utils or app_exception or mongo or logger"
uv run pytest tests/integration
uv run pytest tests/e2e
uv run pytest tests/security/test_signup_api_security.py -v
uv run pytest --cov=src --cov-report=term-missing
```

### 2.5 Exit criteria
- All cases in this document pass. Cases that need MongoDB may be *skipped* locally but must *pass* in CI.
- Line coverage of at least 90% on `src/schemas/signup.py`, `src/services/signup.py`, `src/repository/signup.py` and `src/api/signup.py`, and 100% branch coverage on `SignupService.register`.
- No test makes a network call other than to the local test MongoDB.

---

## 3. Unit Tests

### 3.1 Schemas: `SignupRequest` / `SignupResponse` (FR-3)

Each case builds the model directly and asserts either the parsed value or a `pydantic.ValidationError` on the named field.

| ID | Input | Expected | Ref |
|---|---|---|---|
| UT-SCH-01 | `username="jane_doe"`, `password=PASSWORD` | Valid. Values unchanged. | FR-3.1 |
| UT-SCH-02 | `username="  bob  "` | Valid. `username == "bob"` (trimmed). | FR-3.1, AC-4 |
| UT-SCH-03 | `password="  pass word  "` | Valid. The password is kept **exactly**, with its spaces. | §3.1 |
| UT-SCH-04 | `username="ab"` (2 chars) | Error on `username` (min_length). | AC-5 |
| UT-SCH-05 | `username="abc"` (3 chars) | Valid (lower bound). | AC-5 |
| UT-SCH-06 | `username="a"*50` | Valid (upper bound). | AC-5 |
| UT-SCH-07 | `username="a"*51` | Error (max_length). | AC-5 |
| UT-SCH-08 | `username="  ab  "` | Error, because the trimmed value is only 2 chars (proves trimming happens **before** the length check). | FR-3.1 |
| UT-SCH-09 | `username="jane doe"` | Error (pattern: inner space). | AC-5 |
| UT-SCH-10 | `username="jane@doe"` | Error (pattern). | AC-5 |
| UT-SCH-11 | `username` with each allowed special char: `"a.b"`, `"a_b"`, `"a-b"` | Valid. | FR-3.1 |
| UT-SCH-12 | `password="a"*7` | Error (min_length). | AC-6 |
| UT-SCH-13 | `password="a"*8` | Valid. | AC-6 |
| UT-SCH-14 | `password="a"*72` | Valid. | §3.1 |
| UT-SCH-15 | `password="a"*73` | Error (max_length). | §3.1 |
| UT-SCH-16 | `username` missing | Error, type `missing`. | AC-5 |
| UT-SCH-17 | `password` missing | Error, type `missing`. | AC-6 |
| UT-SCH-18 | Extra field `role="admin"` | Error, type `extra_forbidden`. | AC-8 |
| UT-SCH-19 | `username=None` | `ValidationError`, **not** `AttributeError` (the `mode="before"` validator must leave non-strings alone). See EDGE-TYPE-02. | FR-3.1 |
| UT-SCH-20 | `username=12345` | `ValidationError` (strict string type, no int coercion), **not** `AttributeError`. | FR-3.1 |
| UT-SCH-21 | `SignupResponse(id=..., username=..., created_at=datetime)` then `.model_dump()` | The keys are exactly `{"id", "username", "created_at"}`. | FR-3.2, §3.2 |
| UT-SCH-22 | `SignupResponse.model_fields` | Contains no `_id`, `password`, `password_hash` or `username_normalized`. | §3.2 |
| UT-SCH-23 | `SignupRequest is not SignupResponse` and no inheritance between them | Separate models. | FR-3.3 |

### 3.2 Service: `SignupService.register` (FR-4)

All cases use `service`, `mock_repo` and `fast_hash`. Freeze or patch the clock where `created_at` is asserted.

| ID | Arrange | Act / Assert | Ref |
|---|---|---|---|
| UT-SVC-01 | Repo finds nothing | Returns `{"id": "6740c0ffee0000000000abcd", "username": "jane_doe", "created_at": <datetime>}`. | FR-4.8, AC-1 |
| UT-SVC-02 | Same as 01 | `mock_repo.insert` is called **once**. The document has the keys `username`, `username_normalized`, `password_hash` and `created_at`, and **no** `password` key. | FR-4.5, AC-9 |
| UT-SVC-03 | Same as 01 | `password_hash` in the inserted document equals the `fast_hash` return value, and `hash_password` was called with the exact raw password. | FR-4.4 |
| UT-SVC-04 | `username="Jane_Doe"` | `find_by_username_normalized` is called with `"jane_doe"`. The inserted `username_normalized == "jane_doe"` and `username == "Jane_Doe"`. The return value has `username == "Jane_Doe"`. | FR-4.1, FR-4.8 |
| UT-SVC-05 | `created_at` | Timezone-aware UTC (`tzinfo` is not None, offset 0). | FR-4.5 |
| UT-SVC-06 | Repo `find_by_username_normalized` returns a document | Raises `AppException`, `status_code == 409`, `message == "Username is already taken."`. `insert` and `hash_password` are **not** called (no wasted bcrypt work). | FR-4.3, AC-2 |
| UT-SVC-07 | Repo `insert` raises `pymongo.errors.DuplicateKeyError` | Raises `AppException(409, "Username is already taken.")`. | FR-4.6, AC-11 |
| UT-SVC-08 | Repo `find_by_username_normalized` raises `pymongo.errors.ServerSelectionTimeoutError` | Raises `AppException(500, "Something went wrong. Please try again later.")`. | FR-4.7, AC-10 |
| UT-SVC-09 | Repo `insert` raises `pymongo.errors.PyMongoError` | `AppException(500, generic message)`. | FR-4.7 |
| UT-SVC-10 | `hash_password` raises `ValueError` | `AppException(500, generic message)`. | FR-4.7 |
| UT-SVC-11 | Same as 08, 09 and 10, with `caplog` | One `ERROR` record per failure. Neither `PASSWORD` nor the hash appears in any record's message or `exc_text`. | FR-4.7, NFR-1 |
| UT-SVC-12 | Password made of 37 × `"é"` (37 chars, 74 bytes) | `AppException(400, "Password is too long.")`. Neither the repo nor `hash_password` is called. | FR-4.2, AC-7 |
| UT-SVC-13 | Password made of 36 × `"é"` (72 bytes) | Succeeds (byte boundary). | FR-4.2 |
| UT-SVC-14 | Repo `find_by_username_normalized` raises `AppException(503, "x")` (simulated) | The **same** exception propagates unchanged, not re-wrapped as 500. | FR-4.7, api-design §7 |
| UT-SVC-15 | Happy path with `caplog` | One `INFO` record "Signup succeeded" containing the username and not the password. | NFR-4 |
| UT-SVC-16 | Duplicate path with `caplog` | One `WARNING` record "Signup rejected: username taken". | NFR-4 |
| UT-SVC-17 | `SignupService()` constructed twice | Each has its own `_repo` instance (no shared global repo). | FR-4.9 |
| UT-SVC-18 | `inspect.iscoroutinefunction(SignupService.register)` | `False` (synchronous). | FR-4.9 |

### 3.3 Repository: `SignupRepository` (FR-5), with mocked collection

Patch `MongoDBConnection.get_collection` to return a `MagicMock` collection.

| ID | Act | Assert | Ref |
|---|---|---|---|
| UT-REPO-01 | `find_by_username_normalized("jane_doe")` | `collection.find_one({"username_normalized": "jane_doe"})` is called. The return value passes through. | FR-5.2 |
| UT-REPO-02 | `insert(doc)` where `insert_one` returns `inserted_id=ObjectId(...)` | Returns a **`str`** equal to `str(ObjectId)`. | FR-5.3 |
| UT-REPO-03 | `ensure_indexes()` | `create_index` is called with key `username_normalized` and `unique=True`. | FR-5.4 |
| UT-REPO-04 | Any method | `get_collection` is called with `"users"`. The collection is fetched on each access (property), never cached in `__init__`. | FR-5.1 |
| UT-REPO-05 | Construct `SignupRepository()` **before** `MongoDBConnection.connect()` | No exception at construction (lazy property). | FR-5.1 |
| UT-REPO-06 | Each public method, with `caplog` | At least one `INFO` record at entry. `insert` logs neither the document nor `password_hash`. | FR-5.5 |
| UT-REPO-07 | `insert_one` raises `DuplicateKeyError` | The repository lets `DuplicateKeyError` through (not `AppException`), after an `ERROR` log. | api-design §6 |
| UT-REPO-08 | Static check: `src/repository/signup.py` source | Does not import `fastapi` or `AppException` and does not reference HTTP status codes. | api-design §1 |

### 3.4 `AuthUtils` (§2, FR-4.4, NFR-1)

Uses the real bcrypt library.

| ID | Case | Expected |
|---|---|---|
| UT-AUTH-01 | `hash_password(PASSWORD)` | A `str` starting with `$2b$`. |
| UT-AUTH-02 | Cost factor | The prefix is `$2b$12$` or higher (parse the 2-digit cost and assert it is at least 12). |
| UT-AUTH-03 | Hash the same password twice | Two **different** hashes (random salt). |
| UT-AUTH-04 | `validate_hash_password(PASSWORD, hash)` | `True`. |
| UT-AUTH-05 | `validate_hash_password("wrong", hash)` | `False`. |
| UT-AUTH-06 | `validate_hash_password(PASSWORD + " ", hash)` | `False` (no trimming or normalisation). |
| UT-AUTH-07 | `validate_hash_password(PASSWORD, "not-a-hash")` | Returns `False` or raises a documented error, and never crashes the process. Record which one and keep it consistent with the login spec. |
| UT-AUTH-08 | Hash and verify the 72-byte password from UT-SVC-13 | Round trip succeeds. |
| UT-AUTH-09 | `hasattr(AuthUtils, "validate_hash_password")` and no alias such as `verify_password` | The canonical name exists, and no alias does (CLAUDE.md invariant). |

### 3.5 `AppException` and the global handler (FR-7.3, §3.4)

| ID | Case | Expected |
|---|---|---|
| UT-EXC-01 | `AppException("x")` | `status_code == 400` (default), `message == "x"`. |
| UT-EXC-02 | `AppException("x", status_code=409)` | `status_code == 409`. |
| UT-EXC-03 | Call the handler function directly with `AppException("Boom", 409)` | A `JSONResponse` with status 409 and body exactly `{"success": false, "error": "Boom", "message": "Boom"}`. **Depends on Open Question 2.** If it is resolved differently, update this case and IT-API-07. |
| UT-EXC-04 | `issubclass(AppException, Exception)` | `True`. Nothing in `src/` defines another custom exception class (grep). |

### 3.6 `MongoDBConnection` (§2)

| ID | Case | Expected |
|---|---|---|
| UT-DB-01 | `get_collection("users")` before `connect()` | Raises `AppException` (CLAUDE.md invariant). |
| UT-DB-02 | `connect()` twice with `MongoClient` patched | `MongoClient` is constructed once (singleton). |
| UT-DB-03 | After `connect(uri, "dbname")` | `get_collection("users")` returns `client["dbname"]["users"]`. |
| UT-DB-04 | Source comment | The collections index comment lists `users` (FR-5.6). This is a cheap regex check on the file. |

### 3.7 `setup_logging()` (FR-7.1)

| ID | Case | Expected |
|---|---|---|
| UT-LOG-01 | Call twice | The root logger's handler count is unchanged after the second call (idempotent). |
| UT-LOG-02 | After the call | There is a console handler and a `RotatingFileHandler` whose path ends in `logs/app.log`. |
| UT-LOG-03 | Static check over `src/**/*.py` | No `print(` calls (api-design §8). |

---

## 4. Integration Tests

### 4.1 Router + service + schemas + handler, with mocked repository (`api_client`)

These run without MongoDB. They prove the HTTP wiring, status codes and body shapes.

| ID | Request | Arrange | Expected | Ref |
|---|---|---|---|---|
| IT-API-01 | `POST /api/signup` with a valid body | Repo empty | `201`. JSON keys are exactly `{"id", "username", "created_at"}`. `created_at` is ISO-8601. | FR-2.3, AC-1 |
| IT-API-02 | Same | — | `Content-Type: application/json`. | §3.2 |
| IT-API-03 | `POST /api/signup` (no trailing slash) | — | No 307 redirect: `response.history == []` and the status is `201` with `follow_redirects=False`. | FR-2.2 |
| IT-API-04 | `POST /api/signup/` (trailing slash) | `follow_redirects=False` | Not `201` and not `500`. Record the actual behaviour (307 to `/api/signup` or 404) so a routing change gets noticed. | FR-2.2 |
| IT-API-05 | Valid body | Repo returns an existing user | `409`. `body["message"] == "Username is already taken."` | AC-2 |
| IT-API-06 | Valid body | Repo `insert` raises `DuplicateKeyError` | `409`. | AC-11 |
| IT-API-07 | Valid body | Repo raises `PyMongoError` | `500`. Body is `{"success": false, "error": <generic>, "message": <generic>}`, with no `"traceback"` and no pymongo class names. | AC-10, §3.4 |
| IT-API-08 | Body missing `password` | — | `422`. `body["detail"]` is a list and `detail[0]["msg"]` is a non-empty string (the frontend's fallback path). | AC-6, §3.3 |
| IT-API-09 | Body with extra `role` | — | `422`. | AC-8 |
| IT-API-10 | 74-byte, 37-char password | — | `400`. `body["message"] == "Password is too long."` | AC-7 |
| IT-API-11 | `GET /api/signup` | — | `405`. | FR-2.3 |
| IT-API-12 | `GET /openapi.json` | — | Path `/api/signup` exists with a `post` operation, tag `Signup`, a `201` response that references the `SignupResponse` schema, and a request body that references `SignupRequest`. | FR-2.1, FR-2.3 |
| IT-API-13 | Valid body | Spy on `SignupService.register` | Called once with a `SignupRequest` instance. The router does nothing else. | FR-2.4 |
| IT-API-14 | Static check on `src/api/signup.py` | — | No `try:`, no `MongoDBConnection` import, no `print(`. `_service` is defined at module level. | FR-2.4, api-design §3 |
| IT-API-15 | 20 concurrent valid requests via a thread pool | `fast_hash` replaced by a hash that sleeps 200 ms | Total wall time is well under 20 × 200 ms, which proves blocking work doesn't serialise on the event loop. | NFR-3 |

### 4.2 Repository against a real MongoDB (`mongo_db`, `clean_users`)

| ID | Case | Expected | Ref |
|---|---|---|---|
| IT-DB-01 | `insert(doc)` then `find_by_username_normalized(...)` | Returns the stored document. The id matches. | FR-5.2, FR-5.3 |
| IT-DB-02 | `ensure_indexes()` then `index_information()` | An index on `username_normalized` with `unique: True`. | FR-5.4 |
| IT-DB-03 | `ensure_indexes()` called twice | No error (idempotent at startup). | FR-7.2 |
| IT-DB-04 | Insert two documents with the same `username_normalized` | The second raises `DuplicateKeyError`. | NFR-2 |
| IT-DB-05 | `find_by_username_normalized("nobody")` | `None`. | FR-5.2 |
| IT-DB-06 | Insert a document with timezone-aware `created_at` and read it back | The value is preserved to the millisecond. Document whether the read returns naive UTC, since pymongo's default is naive. | FR-6 |

---

## 5. End-to-End Tests (`e2e_client`, real MongoDB)

File: `tests/e2e/test_signup_api.py`. Each test starts from an empty `users` collection that has the unique index.

| ID | Steps | Expected | Ref |
|---|---|---|---|
| E2E-01 | POST `{"username":"jane_doe","password":"Secret123"}` | `201`. Body has `id` (24-char hex), `username == "jane_doe"` and `created_at`. No password fields. | AC-1 |
| E2E-02 | E2E-01, then the same request again | `409`. `message == "Username is already taken."` Still exactly 1 document in `users`. | AC-2 |
| E2E-03 | Create `jane_doe`, then POST `JANE_DOE` | `409`. | AC-3 |
| E2E-04 | POST `"  bob  "` | `201`. Response `username == "bob"`. The DB document has `username == "bob"` and `username_normalized == "bob"`. | AC-4 |
| E2E-05 | Parametrised invalid usernames: missing, `"ab"`, `"a"*51`, `"jane doe"`, `"jane@doe"` | `422` each. 0 documents. | AC-5 |
| E2E-06 | Parametrised invalid passwords: missing, `"a"*7` | `422` each. 0 documents. | AC-6 |
| E2E-07 | 37 × `"é"` password | `400`, "Password is too long." 0 documents. | AC-7 |
| E2E-08 | Extra field `"role":"admin"` | `422`. 0 documents. | AC-8 |
| E2E-09 | After E2E-01, read the document directly from MongoDB | The keys are exactly `{_id, username, username_normalized, password_hash, created_at}`. `password_hash` starts with `$2b$`. `AuthUtils.validate_hash_password("Secret123", hash)` is `True`. No value in the document equals the plaintext. | AC-9, FR-6 |
| E2E-10 | The response `id` from E2E-01 | Equals `str(doc["_id"])` of the stored document. | §3.2 |
| E2E-11 | Stop MongoDB, or point the connection at `mongodb://127.0.0.1:1` with `serverSelectionTimeoutMS=500`, then POST a valid body | `500`. Generic message. No stack trace, host or port in the body. | AC-10 |
| E2E-12 | Fire 2 identical valid requests at the same moment (two threads released by a `threading.Barrier`). Repeat 10 times on fresh collections. | Every round: exactly one `201` and one `409`, and exactly 1 document. | AC-11, NFR-2 |
| E2E-13 | Create 3 different users | `201` each. 3 documents with distinct `_id` values and distinct hashes. | FR-4 |
| E2E-14 | Start the app on a DB **without** the index (drop it first) | After the lifespan starts, the unique index exists (proves FR-7.2 runs at startup). | FR-7.2 |
| E2E-15 | Latency: 20 sequential valid signups | p95 under 500 ms. Mark `@pytest.mark.slow` and keep it out of the default run. | NFR-3 |
| E2E-16 | **Cross-stack contract:** feed real backend responses (201, 409, 422, 400, 500) into the frontend's `extract_error_message` / `submit_signup` (with `requests.post` routed to `TestClient`) | 409 shows "Username is already taken." 400 shows "Password is too long." 422 shows the Pydantic `msg`. 201 gives `ok=True`. | AC-13, §3.4 |
| E2E-17 | Manual: run both apps (`python -m src.main`, `cd frontend && python main.py`), sign up through `/signup`, then repeat with the same name | Redirect to `/upload`, then "Username is already taken." | AC-13 |

---

## 6. Security Tests

File: `tests/security/test_signup_api_security.py`. They use `e2e_client` unless they say otherwise.

### 6.1 Secret handling

| ID | Attack / risk | Steps | Expected | Ref |
|---|---|---|---|---|
| SEC-01 | Plaintext stored | Sign up with `PASSWORD`. Dump the full document as JSON. | `PASSWORD` does not appear anywhere in it. | NFR-1, AC-9 |
| SEC-02 | Hash leaked in response | Successful signup | The response text contains neither `$2b$` nor `password`. | §3.2 |
| SEC-03 | Password in logs | Run the success, 409, 400, 422 and 500 paths with `PASSWORD`, capturing `caplog` (DEBUG) and the new lines of `logs/app.log` | `PASSWORD` and any `$2b$` string appear in neither. | NFR-1, AC-12 |
| SEC-04 | **Password echoed in a 422 body** | POST with a 7-char password `"S3cr3t!"` | The response body does **not** contain `"S3cr3t!"`. ⚠ **This fails with FastAPI's default handler**: Pydantic v2 errors include an `input` field that echoes the rejected value. The fix is a `RequestValidationError` handler that drops `input` (and `ctx` values) from each error and keeps `loc`, `msg` and `type`, so the frontend's `detail[0].msg` path still works. **This is a gap in the feature spec; add it as an FR before implementation.** | NFR-1 |
| SEC-05 | Password echoed in a 400 or 500 body | The 74-byte password path, and a forced DB failure | The body does not contain the password. | NFR-1 |
| SEC-06 | Salt reuse | Two users with the **same** password | Different `password_hash` values. | UT-AUTH-03 |
| SEC-07 | Weak cost | Inspect a stored hash | Cost of 12 or more. | NFR-1 |

### 6.2 Injection and mass assignment

| ID | Attack | Payload | Expected |
|---|---|---|---|
| SEC-08 | NoSQL operator injection (object) | `{"username": {"$ne": null}, "password": "..."}` | `422`. No DB query runs (spy on `find_one` in the variant that uses `api_client`). |
| SEC-09 | NoSQL operator in a string | `{"username": "$where", ...}`, `"a$ne"` | `422` (rejected by the pattern). |
| SEC-10 | Operator in the password | `{"password": {"$gt": ""}}` | `422`. |
| SEC-11 | Mass assignment of the hash | Extra `"password_hash": "$2b$12$attacker"` | `422`. No document created. |
| SEC-12 | Mass assignment of the id or a role | Extra `"_id": "..."`, `"id": "..."`, `"role": "admin"`, `"is_admin": true` | `422` each. |
| SEC-13 | Prototype-style or dotted keys | Extra `"username.normalized": "x"`, `"__proto__": {}` | `422`. |

### 6.3 Account takeover and impersonation

| ID | Risk | Steps | Expected |
|---|---|---|---|
| SEC-14 | Case variant of an existing account | `admin` exists. Sign up `Admin`, `ADMIN`. | `409` each. |
| SEC-15 | Homoglyph look-alike | `admin` exists. Sign up `аdmin` (Cyrillic `а`, U+0430). | `422` (the ASCII-only pattern rejects it). |
| SEC-16 | Full-width or compatibility characters | `ａｄｍｉｎ` (U+FF41…) | `422`. |
| SEC-17 | Invisible characters | `"admin​"` (zero-width space), `" admin"` (non-breaking space) | `422`. Python's `str.strip()` removes U+00A0 but not U+200B, so assert the **outcome**: either `422`, or the stored name is exactly `admin` and the request gets `409`. A second visually identical `admin` account must never be created. |
| SEC-18 | Overwrite an existing user | `jane` exists. POST `jane` with a new password. | `409`. The stored `password_hash` is **unchanged** (compare before and after). |

### 6.4 Information disclosure and robustness

| ID | Risk | Steps | Expected |
|---|---|---|---|
| SEC-19 | Stack trace or internals in errors | Force `PyMongoError("connection to 10.0.0.5:27017 refused")` | The body contains none of `Traceback`, `pymongo`, `10.0.0.5` or `27017`. |
| SEC-20 | Username enumeration (accepted risk) | POST an existing username | `409` with the fixed message. The test **documents** the accepted behaviour (NFR-1), so a change has to be deliberate. |
| SEC-21 | Oversized payload | `username` of 1 MB, `password` of 1 MB | `422` quickly (under 1 s). No bcrypt call (spy), no `500`. |
| SEC-22 | Deeply nested JSON | `{"username": [[[[...]]]]}`, 1,000 levels | `422` or `400`, never `500`. |
| SEC-23 | Regex cost | Username of 10,000 × `"a"` followed by `"!"` | Rejected in under 100 ms (max_length stops it, and the pattern is linear). |
| SEC-24 | HTTP method tampering | `PUT`, `PATCH`, `DELETE` on `/api/signup` | `405`. |
| SEC-25 | Content-type confusion | Same fields sent form-encoded (`data=`) | `422`. No user created. |

---

## 7. Edge Cases

Each case is implemented at the level shown. The ID goes in the test name.

### 7.1 Username boundaries and normalisation

| ID | Input | Expected | Level |
|---|---|---|---|
| EDGE-USR-01 | `"abc"` / `"a"*50` | `201` | E2E |
| EDGE-USR-02 | `"ab"` / `"a"*51` | `422` | E2E |
| EDGE-USR-03 | `"  ab  "` (5 chars raw, 2 trimmed) | `422` | Unit (UT-SCH-08) |
| EDGE-USR-04 | `"   "` (spaces only) and `""` | `422` | E2E |
| EDGE-USR-05 | `"\tbob\n"` | `201`, stored as `"bob"` (`strip()` removes all whitespace) | E2E |
| EDGE-USR-06 | Only allowed punctuation: `"..."`, `"---"`, `"___"` | `201` under the current pattern. ⚠ Confirm this is intended, since these are poor usernames. Raise with the product owner (§10). | E2E |
| EDGE-USR-07 | `"jane_doe"` vs `"Jane_Doe"` created in that order | Second gets `409`. The first keeps its original casing. | E2E |
| EDGE-USR-08 | `"ǅ"` and other non-ASCII letters | `422` | Unit |
| EDGE-USR-09 | Username with a trailing newline only: `"bob\n"` | `201` as `"bob"`, and **not** let through by a `$` anchor that matches before a final `\n` (Python `re` behaviour). Pydantic v2's Rust regex doesn't have that quirk, but the test pins the behaviour. | Unit |

### 7.2 Password boundaries and content

| ID | Input | Expected | Level |
|---|---|---|---|
| EDGE-PWD-01 | 8 and 72 ASCII chars | `201` | E2E |
| EDGE-PWD-02 | 7 and 73 ASCII chars | `422` | E2E |
| EDGE-PWD-03 | 36 × `"é"` (36 chars, 72 bytes) | `201`, and the round-trip verify succeeds | E2E |
| EDGE-PWD-04 | 37 × `"é"` (37 chars, 74 bytes) | `400` "Password is too long." | E2E |
| EDGE-PWD-05 | 18 × `"😀"` (72 bytes) / 19 × `"😀"` (76 bytes) | `201` / `400` | E2E |
| EDGE-PWD-06 | 8 spaces `"        "` | `201` (no strength policy; out of scope §7). Verify with the same 8 spaces succeeds, and with `""` it doesn't. | E2E |
| EDGE-PWD-07 | `"  Secret123  "` (leading and trailing spaces) | `201`. Verify with `"Secret123"` is **False**, and with the exact string it is **True**. | E2E |
| EDGE-PWD-08 | Contains a NUL byte: `"Secret\x00123"` | Must not return `500` with a traceback. ⚠ **Not specified.** bcrypt truncates at NUL or raises, depending on the version. Expected: reject with `400` or `422` (recommended), or accept with a verified round trip. Add a rule to the feature spec (§10). | E2E |
| EDGE-PWD-09 | Password equal to the username | `201` (no policy). Documents the current behaviour. | E2E |

### 7.3 Payload shape and types

| ID | Input | Expected | Level |
|---|---|---|---|
| EDGE-TYPE-01 | Empty body / `{}` / `[]` / `null` | `422` each | Integration |
| EDGE-TYPE-02 | `{"username": null, ...}` / `123` / `true` / `["bob"]` | `422`, never `500` (guards the `mode="before"` strip validator) | Integration |
| EDGE-TYPE-03 | Malformed JSON `{"username": "bob",` | `422` | Integration |
| EDGE-TYPE-04 | Duplicate keys `{"username":"a1x","username":"bob",...}` | `201` as `"bob"` (last key wins in Python's JSON parser). Documents the behaviour. | Integration |
| EDGE-TYPE-05 | `Content-Type: text/plain` with a JSON string | `422` | Integration |
| EDGE-TYPE-06 | UTF-8 BOM before the JSON | `422` or `201`, never `500`. Record which. | Integration |

### 7.4 State and environment

| ID | Scenario | Expected | Level |
|---|---|---|---|
| EDGE-ENV-01 | `users` collection doesn't exist yet (fresh DB) | First signup `201`. The collection and index are created. | E2E |
| EDGE-ENV-02 | MongoDB goes down **between** the uniqueness check and the insert (repo mock: `find` succeeds, `insert` raises `AutoReconnect`) | `500` generic. No partial state. | Integration |
| EDGE-ENV-03 | A legacy document has `username` but **no** `username_normalized` field | Behaviour documented. Two legacy docs with a missing field would collide on a non-sparse unique index (both `null`). Note this for the data-migration story. | Integration (DB) |
| EDGE-ENV-04 | App started with `MONGO_URI` unset | Startup fails fast with a clear error; no partly working app | E2E |
| EDGE-ENV-05 | Clock at a DST transition or with a non-UTC local TZ (`TZ=America/New_York`) | `created_at` is still UTC with offset `+00:00`, or ends in `Z` | Unit |

---

## 8. Test Data

| Name | Value | Use |
|---|---|---|
| `PASSWORD` | `S3cr3t-P@ss!` | Default valid password and leak-scan sentinel |
| `VALID_USER` | `jane_doe` | Default username |
| `PWD_72_BYTES` | `"é" * 36` | Byte boundary, accepted |
| `PWD_74_BYTES` | `"é" * 37` | Over the byte limit, 72-char check passes |
| `PWD_EMOJI_OK` / `PWD_EMOJI_BAD` | `"😀" * 18` / `"😀" * 19` | 4-byte characters |
| `HOMOGLYPH_ADMIN` | `"аdmin"` | SEC-15 |
| `FAKE_HASH` | `"$2b$12$" + "a" * 53` | Unit-test hash stub |

Use `pytest.mark.parametrize` with readable `ids=` for every table that has several inputs.

---

## 9. Traceability: Acceptance Criteria → Tests

| AC | Covered by |
|---|---|
| AC-1 | UT-SVC-01, IT-API-01, E2E-01 |
| AC-2 | UT-SVC-06, IT-API-05, E2E-02 |
| AC-3 | UT-SVC-04, E2E-03, SEC-14 |
| AC-4 | UT-SCH-02, E2E-04, EDGE-USR-05 |
| AC-5 | UT-SCH-04…11, UT-SCH-16, E2E-05, EDGE-USR-01…04 |
| AC-6 | UT-SCH-12, UT-SCH-13, UT-SCH-17, IT-API-08, E2E-06 |
| AC-7 | UT-SVC-12, IT-API-10, E2E-07, EDGE-PWD-04, EDGE-PWD-05 |
| AC-8 | UT-SCH-18, IT-API-09, E2E-08, SEC-11, SEC-12 |
| AC-9 | UT-SVC-02, UT-AUTH-01…04, E2E-09, SEC-01 |
| AC-10 | UT-SVC-08, IT-API-07, E2E-11, SEC-19 |
| AC-11 | UT-SVC-07, IT-API-06, IT-DB-04, E2E-12 |
| AC-12 | UT-SVC-11, UT-REPO-06, SEC-03 |
| AC-13 | E2E-16, E2E-17 |

| Requirement | Covered by |
|---|---|
| FR-2.2 (no trailing slash) | IT-API-03, IT-API-04 |
| FR-4.7 (no re-wrap of `AppException`) | UT-SVC-14 |
| FR-5.4 / FR-7.2 (unique index at startup) | UT-REPO-03, IT-DB-02, IT-DB-03, E2E-14 |
| NFR-1 (secrets) | SEC-01…07 |
| NFR-3 (non-blocking, p95) | IT-API-15, E2E-15 |
| §3.4 (error body shape) | UT-EXC-03, IT-API-07 |

---

## 10. Gaps Found in the Feature Spec

Writing this plan exposed requirements that [03-signup-spec.md](03-signup-spec.md) doesn't yet state. Each one has a test that will fail or stay ambiguous until it is settled.

| # | Gap | Affected tests | Suggested resolution |
|---|---|---|---|
| G-1 | FastAPI's default 422 body echoes the rejected `input`, **including the password**. This contradicts NFR-1. | SEC-04 | Add an FR: a custom `RequestValidationError` handler that removes `input` and `ctx` values. |
| G-2 | Passwords containing a NUL byte are not specified. | EDGE-PWD-08 | Reject with `400` "Password contains invalid characters." |
| G-3 | `str.strip()` doesn't remove zero-width characters. The ASCII pattern currently saves us, but the rule isn't written down. | SEC-17 | State in FR-3.1 that the username must be ASCII-only, as a deliberate security control. |
| G-4 | Usernames made only of punctuation (`"..."`) are accepted. | EDGE-USR-06 | Require at least one letter or digit, e.g. pattern `^(?=.*[A-Za-z0-9])[A-Za-z0-9_.-]+$`. |
| G-5 | The error body shape is still an open question (spec §9, Q2). | UT-EXC-03, IT-API-07 | Settle it before the tests are written. |
| G-6 | Whether pymongo returns `created_at` naive or timezone-aware is unspecified. The response serialisation depends on it. | IT-DB-06, EDGE-ENV-05 | Connect with `tz_aware=True`, or always return the in-memory value as the service does now. |
| G-7 | Not stated whether `ensure_indexes` failing at startup should stop the app. | E2E-14, EDGE-ENV-04 | Fail fast. |
