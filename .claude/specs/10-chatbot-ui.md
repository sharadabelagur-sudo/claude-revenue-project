# Feature Spec 10: Chatbot Page UI

| Field | Value |
|---|---|
| Feature | Chatbot page (frontend) |
| Route | `/chatbot` |
| Stack | NiceGUI frontend (`frontend/`), FastAPI backend (`src/`) |
| Design rules | [.claude/rules/ui-design.md](../rules/ui-design.md) |
| Related specs | [05-upload-page-ui.md](05-upload-page-ui.md) (redirects here after a successful upload), [02-login-page-ui.md](02-login-page-ui.md) / [04-login-api.md](04-login-api.md) (session token), [07-pdf-chunking.md](07-pdf-chunking.md) and [09-kg-pipeline.md](09-kg-pipeline.md) (the data the answers come from) |
| Status | Draft |

## 1. User Story

> As a **logged-in user**, I want to **ask questions in a clean, modern chat window** and see the assistant's answers in the conversation, so that I can **get insights from the documents I uploaded**.

The `/chatbot` page shows a conversation between the user and the assistant. The user types a question and clicks **Send** (or presses Enter). The page sends the question in one `POST` request to the backend chat endpoint and shows the answer in the conversation as an assistant message. While waiting, the **Send** button is disabled and a "thinking" indicator is shown. If the request fails, a clear error message is shown and the question can be sent again. Plain HTTP request/response only: no WebSocket, no streaming.

### 1.1 Interpretation of the Acceptance Criteria

| Story text | Interpretation in this spec |
|---|---|
| "Develop the chatbot page using Python NiceGUI" | A page module `frontend/pages/chatbot.py`, built with NiceGUI elements (`ui.chat_message`, `ui.scroll_area`, `ui.textarea`, `ui.button`), following the existing page structure. |
| "accessible through the /chatbot route" | `@ui.page('/chatbot')`. Like `/upload`, it is a **post-login** page: without a session token the user is redirected to `/login` (FR-1.4), because `/api/chat` needs the token. |
| "clean, modern, and responsive chat interface" | One full-height chat card: message list that scrolls, input bar fixed at the bottom of the card, works from 360 px to desktop (NFR-1). Styling per `ui-design.md`. |
| "conversation format (user and assistant)" | User messages on the right (blue bubble), assistant messages on the left (white/grey bubble), each with a sender label and time (FR-3). |
| "text input and Send button" | A multi-line `ui.textarea` that grows up to 5 lines, and a primary **Send** button. Enter sends, Shift+Enter adds a new line (FR-4). |
| "Clicking Send issues a POST request to /api/chat" | `POST {API_URL}/api/chat` with the Bearer token and the JSON body in §2.1. Pressing Enter does the same. |
| "Display the assistant's response in the chat window" | The `answer` string from the response is appended as an assistant message (FR-6.1). |
| "Disable the Send button while waiting" | Send is disabled with a loading state from the click until the response or error arrives, plus a double-submit guard in the handler (FR-5). |
| "appropriate error message if the API request fails" | A fixed, user-friendly message chosen by status code or failure type (§2.1 table), shown inline above the input. The question is put back in the input so it can be resent (FR-6.3). |
| "No WebSocket implementation is required" | The page calls the backend with a blocking `requests.post` inside `run.io_bound`. NiceGUI's own internal browser connection is not affected and not counted as a feature WebSocket. |

## 2. Context & Dependencies

| Dependency | Status | Notes |
|---|---|---|
| `frontend/main.py` | Exists | Add `from frontend.pages.chatbot import chatbot_page` so `/chatbot` is registered. |
| `frontend/config.py` | Exists | Add `CHAT_PATH = '/api/chat'`, `CHAT_URL = build_url(API_URL, CHAT_PATH)` and `CHAT_TIMEOUT` (FR-5.5). |
| `frontend/components/layout.py` | Exists | Reuse `standard_layout()` with the drawer (post-login page). |
| `frontend/services/api_common.py` | Exists | Reuse `is_success`, `safe_json`, `non_empty_str`, `MSG_SERVER_ERROR`, `MSG_CONNECTION_ERROR`. |
| `frontend/services/session.py` | Exists | Read `access_token` from `app.storage.user`; call `clear_auth_session()` on `401`. |
| `frontend/services/upload_api.py` | Exists | Reuse `authorization_header(token)` (always `Bearer <token>`). |
| `/upload` page | Exists | Already redirects to `/chatbot` after a successful upload (`SUCCESS_ROUTE`). |
| Backend `POST /api/chat` | **Not implemented yet** | This spec covers only the UI. The contract in §2.1 is assumed and must match the future backend spec. |
| `tests/conftest.py` | Exists | The `upload_user` fixture registers a `/chatbot` **stub** page. Once the real page exists, the UI upload tests must still pass (see §8). |

### 2.1 Assumed API Contract

**Request**
```
POST {API_URL}/api/chat
Content-Type: application/json
Authorization: Bearer <access_token>

{ "question": "Which deals did we lose because of skill shortages?" }
```

- `question` is the trimmed text from the input, 1 to 2,000 characters (FR-4.3).
- The user is identified by the token only. No user ID, username or conversation history is sent (see Open Questions 2 and 3).

**Success response (assumed):**
```json
{ "success": true, "answer": "Two deals were lost because of skill shortages: ..." }
```
The page reads only `answer`, which must be a non-blank string. Any other fields (for example `sources`) are ignored for now (Open Question 4). A `2xx` response whose body has no usable `answer` counts as a failure (`MSG_EMPTY_ANSWER`).

**Error response:** the global `AppException` handler shape `{"success": false, "error": "...", "message": "..."}` ([api-design.md](../rules/api-design.md) §7).

**Responses**

| Outcome | Meaning | Frontend behaviour | Message shown |
|---|---|---|---|
| `2xx` with a non-blank `answer` | Answered | Append the assistant message. | — |
| `2xx` without a usable `answer` | Bad or empty body | Treat as a failure (FR-6.3). | "The assistant returned an empty response. Please try again." (`MSG_EMPTY_ANSWER`) |
| `401` | Token missing, expired or invalid | Clear the auth session, notify, redirect to `/login`. | "Your session has expired. Please log in again." (`MSG_SESSION_EXPIRED`) |
| `403` | Not allowed to chat | Failure (FR-6.3). | "You do not have permission to use the assistant." (`MSG_FORBIDDEN`) |
| `400` / `422` | Question rejected | Failure (FR-6.3). | "Your question could not be processed. Please rephrase it and try again." (`MSG_REJECTED`) |
| `429` | Rate limited | Failure (FR-6.3). | "Too many questions at once. Please wait a moment and try again." (`MSG_RATE_LIMITED`) |
| Other `4xx` | Unexpected client error | Failure (FR-6.3). | "The assistant could not answer. Please try again." (`MSG_GENERIC_FAILURE`) |
| `503` | Assistant service (LLM, database) unavailable | Failure (FR-6.3). | "The assistant is temporarily unavailable. Please try again later." (`MSG_UNAVAILABLE`) |
| Other `5xx` | Server error | Failure (FR-6.3). | "Something went wrong. Please try again later." (`MSG_SERVER_ERROR`) |
| Timeout | No answer within `CHAT_TIMEOUT` | Failure (FR-6.3). | "The assistant took too long to respond. Please try again." (`MSG_TIMEOUT`) |
| Network error | Backend unreachable | Failure (FR-6.3). | "Unable to reach the server. Please check your connection and try again." (`MSG_CONNECTION_ERROR`) |

As on the login and upload pages, **only fixed messages are shown for errors**. The server's `error`/`message` text is never displayed, because it may contain internal details. The status code (or failure type) alone decides the message.

## 3. Functional Requirements

### FR-1: Route, Registration & Access
- **FR-1.1** The page is registered with `@ui.page('/chatbot', title=PAGE_TITLE)` in `frontend/pages/chatbot.py`.
- **FR-1.2** `frontend/main.py` imports the page module so the route gets registered.
- **FR-1.3** The browser tab title is `Assistant | Decision Intelligence`.
- **FR-1.4** **Access guard:** when the page loads and `app.storage.user` has no `access_token`, the handler returns `RedirectResponse('/login')` before any UI is built (same pattern as `upload_page()`), so no chat handler exists for anonymous users.

### FR-2: Layout
- **FR-2.1** The page uses `standard_layout()` (header + left drawer).
- **FR-2.2** Content is one chat card, centered horizontally, styled `bg-white shadow-sm border border-slate-200 rounded-lg w-full max-w-3xl`, with the `flat` prop. The card fills the available height of the viewport below the header (`h-[calc(100vh-8rem)]`, minimum `min-h-[420px]`), so the input bar is always visible without scrolling the page.
- **FR-2.3** Card content, top to bottom:
  1. **Card header:** title **"Assistant"** and muted subtitle **"Ask questions about your uploaded documents."**, separated from the messages by `border-b border-slate-200`.
  2. **Message area** (FR-3): fills the remaining height and scrolls on its own.
  3. **Error area** (FR-6.3): hidden when there is no error.
  4. **Input bar** (FR-4): text input and Send button, separated from the messages by `border-t border-slate-200`.
- **FR-2.4** The page background is `bg-slate-50` (set by `standard_layout`).

### FR-3: Conversation Display
- **FR-3.1** Messages are rendered with NiceGUI's `ui.chat_message`, in the order they were added, inside a `ui.scroll_area`.
  - **User message:** `sent=True` (right-aligned), name **"You"**, blue bubble (`bg-color=blue-6 text-color=white`).
  - **Assistant message:** `sent=False` (left-aligned), name **"Assistant"**, light bubble (`bg-color=grey-2 text-color=grey-10`), avatar icon `smart_toy`.
  - Each message shows its local time as `stamp` in `HH:MM` format.
- **FR-3.2** **Message text is plain text.** It is passed as `text=` (NiceGUI escapes it; `text_html` stays `False`). `ui.html` and `ui.markdown` are never used for message content, because both the question and the answer may contain markup (see NFR-3 and Open Question 5). Line breaks are kept (`whitespace-pre-wrap`) and long words wrap (`break-words`), so long answers and URLs never widen the card.
- **FR-3.3** **Empty state:** when the conversation has no messages, the message area shows a centered icon (`forum`, `text-slate-300`), the text **"No messages yet"** (`text-slate-700`) and the hint **"Ask a question about your uploaded documents to get started."** (`text-slate-500 text-sm`). It disappears when the first message is added.
- **FR-3.4** **Thinking indicator:** while a request is pending, an assistant-side row is shown at the end of the list with `ui.spinner('dots')` and the muted text **"Assistant is thinking…"**. It is removed when the answer or error arrives.
- **FR-3.5** **Auto-scroll:** after a message or the thinking indicator is added, the scroll area scrolls to the bottom (`scroll_area.scroll_to(percent=1.0)`), so the latest message is visible.
- **FR-3.6** The conversation lives in **page-local state** created inside the page function (one per browser tab): a list of `ChatMessage` frozen dataclasses (`role: Literal['user', 'assistant']`, `text: str`, `created_at: datetime`). It is **never** written to `app.storage.user`, `app.storage.general` or browser storage. Reloading the page starts a new, empty conversation (Open Question 3).

### FR-4: Input & Send
- **FR-4.1** The input is a `ui.textarea` with placeholder **"Ask a question…"**, props `outlined dense autogrow` and a maximum height of about 5 lines (`max-h-40 overflow-y-auto`), so it grows with the text and then scrolls.
- **FR-4.2** **Keyboard:** **Enter** sends (same as clicking Send). **Shift+Enter** inserts a new line. This is done with a `keydown.enter` handler that ignores the event when Shift is held and prevents the default new line otherwise.
- **FR-4.3** **Validation before sending** (in Python, in the click/Enter handler):
  - The text is trimmed. Blank text (empty or whitespace only) is never sent.
  - Maximum length `MAX_QUESTION_LENGTH = 2000` characters, also set as the textarea's `maxlength` prop with a counter (`counter` prop). Longer text (for example pasted past the browser limit) is rejected with the inline message **"Questions can be at most 2,000 characters."** and not sent.
- **FR-4.4** **Send button:** label **"Send"**, icon `send`, primary style. It is **disabled** while the trimmed input is blank, re-evaluated on every input change, and enabled as soon as there is text.
- **FR-4.5** When a question is sent:
  1. the user message is appended to the conversation immediately (FR-3.1),
  2. the input is cleared,
  3. the error area is cleared,
  4. the thinking indicator is shown (FR-3.4),
  5. the request starts (FR-5).
- **FR-4.6** The input keeps focus after sending and after the response, so the user can keep typing.

### FR-5: Request & Busy State
- **FR-5.1** Sending a question issues `POST {config.CHAT_URL}` with the JSON body from §2.1 and the header `Authorization: Bearer <access_token>` (built with `authorization_header()`), with the token read from `app.storage.user`.
- **FR-5.2** **Disabled while waiting:** from the moment a question is sent until the answer or error arrives, the Send button is **disabled** and shows the Quasar `loading` state. The textarea stays editable so the user can draft the next question, but Enter does not send while a request is pending.
- **FR-5.3** **Double-submit guard:** the send handler returns immediately if a request is already pending (a `pending` flag in page state, checked in the handler, not only through the button's disabled state). Exactly one request is in flight per tab.
- **FR-5.4** The request runs inside `await run.io_bound(send_question, ...)`, so the event loop is never blocked. `requests` stays the HTTP client (project convention). No WebSocket, Server-Sent Events or streaming is used.
- **FR-5.5** Timeout: `config.CHAT_TIMEOUT`, read from the `CHAT_TIMEOUT` env var, default **60 s**. The general `REQUEST_TIMEOUT` (10 s) is too short: an answer may need retrieval, a knowledge-graph query and an LLM call. Invalid values fail fast with `ConfigError`, like `UPLOAD_TIMEOUT`.
- **FR-5.6** After the response or error, the busy state ends in **every** outcome (success, failure, unexpected exception): the thinking indicator is removed, `pending` is reset and the Send button returns to its FR-4.4 state.

### FR-6: Response & Error Handling
- **FR-6.1** **Success:** on a `2xx` response with a non-blank `answer` string, the answer (stripped of leading and trailing whitespace) is appended as an assistant message and the view scrolls to it.
- **FR-6.2** **`401`:** call `clear_auth_session()`, show `ui.notify(MSG_SESSION_EXPIRED, type='warning')` and redirect to `/login` with `ui.navigate.to('/login')`.
- **FR-6.3** **Any other failure** (non-`2xx`, empty answer, timeout, network error):
  - the user stays on `/chatbot`, and earlier messages in the conversation are kept,
  - the failed question's user message is **removed** from the conversation and its text is **put back in the input** (unless the user has already typed something new there, in which case the new text is kept and the failed message stays in the conversation), so the user can resend it with one click and no duplicate bubble appears,
  - the §2.1 message is shown **inline** in the error area above the input: a plain `ui.label`, `text-red-600 text-sm`, inside a container with `role=alert aria-live=polite`, with an `error_outline` icon.
- **FR-6.4** The error clears when the user sends another question. It is not cleared by typing, so the user can still read it while correcting the question.
- **FR-6.5** An unexpected exception in the send path is caught in the page handler, logged by **type name only**, and handled as a failure with `MSG_GENERIC_FAILURE`. Raw exception text, stack traces, response bodies and internal URLs are never shown.

## 4. Non-Functional Requirements

### NFR-1: Responsiveness
- Works from 360 px to desktop with no horizontal page scroll.
- The card is full width minus padding on small screens and capped at `max-w-3xl` on larger ones.
- Message bubbles are at most 85% of the card width on mobile and 75% on `md` and up; long words and URLs wrap inside the bubble.
- The input bar stays at the bottom of the card at every width; Send stays next to the input (icon-only below `sm`, icon and label from `sm` up, with `aria-label="Send"` in both cases).
- With 50 or more messages, only the message area scrolls; the header and input bar stay in place.

### NFR-2: Performance
- The page renders in under 1 s locally.
- The user message and thinking indicator appear within 100 ms of clicking Send (before the request finishes).
- The UI stays responsive (scrolling, typing) while a request is pending, because the request runs in `run.io_bound`.
- The message list is not rebuilt on every message: new messages are appended to the existing container. A full refresh is used only for clearing the empty state.

### NFR-3: Security
- **Questions and answers are never logged** at any level (including `DEBUG`). They may contain confidential document content.
- **The access token is never logged**, never put in a URL and never rendered. It is sent only in the `Authorization` header.
- Logged per request: question length in characters, status code, duration in seconds (`INFO` on success, `WARNING` on failure, with the failure type name for exceptions).
- All message text is rendered as escaped plain text (FR-3.2). A question or answer containing `<script>`, `<img onerror=…>` or Markdown links is shown literally and never executes or renders as markup.
- Server error text is never shown (§2.1).
- The conversation is never written to disk or to any NiceGUI storage (FR-3.6).
- Production must point `API_URL` at HTTPS (documented, not enforced by the UI).

### NFR-4: Accessibility
- The textarea has a visible placeholder and an `aria-label="Your question"`.
- The message area has `role=log` and `aria-live=polite`, so screen readers announce new assistant messages.
- Send is reachable and operable by keyboard (Tab, Enter, Space), and Enter in the textarea sends (FR-4.2).
- The thinking indicator has text ("Assistant is thinking…"), not just a spinner.
- Errors are announced (`role=alert`, `aria-live=polite`).
- Colour is never the only signal: each message has a sender name ("You" / "Assistant") as well as its side and colour.
- Contrast meets WCAG AA (the `ui-design.md` palette does; white on `blue-6` passes).

### NFR-5: Maintainability
- **Modular components**: split into small functions:

  | Function | Location | Responsibility |
  |---|---|---|
  | `chatbot_page()` | `pages/chatbot.py` | Route handler: access guard, layout, composes the card. |
  | `chat_header()` | `pages/chatbot.py` | Title and subtitle. |
  | `message_list(state)` | `pages/chatbot.py` | Scroll area with the messages, the empty state and the thinking indicator. |
  | `chat_bubble(message)` | `pages/chatbot.py` | One `ui.chat_message` for a `ChatMessage`. |
  | `chat_input(state, on_send)` | `pages/chatbot.py` | Textarea, Enter handling and the Send button. |
  | `error_area()` | `pages/chatbot.py` | Inline error label with show/clear helpers. |
  | `validate_question(text) -> str \| None` | `services/chat_api.py` | Pure: returns a validation message or `None` (FR-4.3). |
  | `send_question(question, token) -> ChatResult` | `services/chat_api.py` | Pure API client, no UI code. Never raises on network errors or timeouts. |
  | `message_for_status(status_code) -> str` | `services/chat_api.py` | Maps a status to the fixed §2.1 message. |
  | `extract_answer(body) -> str \| None` | `services/chat_api.py` | Pure: the non-blank `answer` string from a parsed body, or `None`. |

- `ChatResult` is a frozen dataclass: `ok: bool`, `answer: str | None = None`, `error: str | None = None`, `status_code: int | None = None`, with a `session_expired` property (`not ok and status_code == 401`). Its `answer` field uses `repr=False`, so answers never show up in logs or tracebacks.
- **Timeouts vs. network errors:** `post_body()` in `api_common.py` returns `None` for every network failure and cannot tell a timeout apart. `send_question` therefore calls `requests.post(url, json=..., headers=..., timeout=config.CHAT_TIMEOUT, allow_redirects=False)` itself, catching `requests.Timeout` (→ `MSG_TIMEOUT`) before `requests.RequestException` (→ `MSG_CONNECTION_ERROR`), and logs only the exception type. Do not change the behaviour of `post_json` or `post_body`.
- User-facing strings are module-level constants in `services/chat_api.py` (`MSG_EMPTY_ANSWER`, `MSG_FORBIDDEN`, `MSG_REJECTED`, `MSG_RATE_LIMITED`, `MSG_GENERIC_FAILURE`, `MSG_UNAVAILABLE`, `MSG_TIMEOUT`, `MSG_TOO_LONG`; reuse `MSG_SESSION_EXPIRED` from `upload_api` and `MSG_SERVER_ERROR` / `MSG_CONNECTION_ERROR` from `api_common`) so tests can assert on them.
- Config values (URL, timeout) live only in `frontend/config.py`; `MAX_QUESTION_LENGTH` lives only in `services/chat_api.py`.
- All imports use the `frontend.` prefix.
- **NiceGUI version:** the project pins `nicegui>=4.0.0`. Check the installed version's `ui.chat_message`, `ui.scroll_area.scroll_to` and key-event API before implementing.

## 5. Design Rules

All rules in [`.claude/rules/ui-design.md`](../rules/ui-design.md) apply. The page must look consistent with `/login`, `/signup` and `/upload`.

| Element | Classes / Rule |
|---|---|
| Page background | `bg-slate-50` (from `standard_layout`) |
| Chat card | `bg-white shadow-sm border border-slate-200 rounded-lg w-full max-w-3xl h-[calc(100vh-8rem)] min-h-[420px] flex flex-col gap-0 p-0`, prop `flat` |
| Card header | `w-full px-6 py-4 border-b border-slate-200 gap-1` |
| Title | `text-slate-900 font-semibold text-xl` |
| Subtitle, hint, timestamps, thinking text | `text-slate-500 text-sm` |
| Message area | `w-full flex-1 min-h-0 px-4 py-4` (`ui.scroll_area`), inner column `w-full gap-3` |
| User bubble | `ui.chat_message(sent=True)`, props `bg-color=blue-6 text-color=white`, text classes `whitespace-pre-wrap break-words` |
| Assistant bubble | `ui.chat_message(sent=False)`, props `bg-color=grey-2 text-color=grey-10`, text classes `whitespace-pre-wrap break-words` |
| Empty state | centered column, icon `forum` `text-5xl text-slate-300`, text `text-slate-700 text-base`, hint `text-slate-500 text-sm` |
| Error area | `w-full px-6 pt-3 flex items-center gap-2`, text `text-red-600 text-sm` |
| Input bar | `w-full px-4 py-3 border-t border-slate-200 flex items-end gap-2` |
| Textarea | `flex-1 min-w-0`, props `outlined dense autogrow counter maxlength=2000` |
| Send button | `bg-blue-600 text-white hover:bg-blue-700`, `color=None`, props `unelevated no-caps`, icon `send`, `shrink-0` |

- Tailwind utilities through `.classes()` only; no custom CSS blocks, no inline `style=`. Quasar colour props on `ui.chat_message` are the one exception, because its bubble colour is set through props.
- `color=None` on every `ui.button` so Quasar's default colour does not override Tailwind.
- No heavy shadows, gradients or decorative images.

**Test markers** (`.mark(...)`): `chat-card`, `chat-messages`, `chat-empty`, `chat-message-user`, `chat-message-assistant`, `chat-thinking`, `chat-error`, `chat-input`, `chat-send`.

## 6. Acceptance Criteria

| ID | Given | When | Then |
|---|---|---|---|
| AC-1 | The user is logged in | They open `/chatbot` | The chat card shows the "Assistant" header, the empty state, the input with placeholder "Ask a question…" and a **disabled** Send button. |
| AC-2 | The user is **not** logged in | They open `/chatbot` | They are redirected to `/login`; no chat UI is built. |
| AC-3 | The page is open | The user types a question | Send becomes enabled. Clearing the text, or typing only spaces, disables it again. |
| AC-4 | A question is typed | The user clicks **Send** | Exactly one `POST` goes to `{API_URL}/api/chat` with `Authorization: Bearer <token>` and body `{"question": "<trimmed text>"}`. |
| AC-5 | A question is typed | The user presses **Enter** | Same as AC-4. **Shift+Enter** adds a new line instead and sends nothing. |
| AC-6 | A question was sent | — | The user message appears right-aligned as "You" straight away; the input is cleared; the thinking indicator is shown. |
| AC-7 | A request is pending | — | Send is disabled with a loading state. |
| AC-8 | A request is pending | The user clicks Send or presses Enter again | No second request is sent. |
| AC-9 | The backend returns `200` with an `answer` | — | The answer appears left-aligned as "Assistant" below the question; the thinking indicator is gone; the view is scrolled to the answer; Send follows the input state again. |
| AC-10 | Several questions were answered | — | All messages are shown in order, alternating user/assistant; only the message area scrolls. |
| AC-11 | The backend returns `500`, `503`, `429`, `400`/`422`, `403`, or a `2xx` without `answer` | — | The matching §2.1 message appears inline above the input; the failed question is back in the input and not in the conversation; earlier messages remain; Send is enabled again. |
| AC-12 | The backend is unreachable, or does not answer within `CHAT_TIMEOUT` | — | `MSG_CONNECTION_ERROR` or `MSG_TIMEOUT` respectively, with the AC-11 behaviour. |
| AC-13 | The backend returns `401` | — | The auth session is cleared, a "session expired" notification appears and the user is redirected to `/login`. |
| AC-14 | The server error body has a custom message | The request fails | The custom message is **not** shown. |
| AC-15 | An error is shown | The user sends a new question | The error clears. |
| AC-16 | The question or the answer contains `<script>alert(1)</script>` or `**bold**` | It is displayed | It is shown literally as text; nothing executes or renders as markup. |
| AC-17 | The user pastes more than 2,000 characters | They send | The question is not sent and "Questions can be at most 2,000 characters." is shown. |
| AC-18 | Any outcome | — | Question text, answer text and the access token never appear in logs, notifications or storage. |
| AC-19 | Viewports from 360 px to desktop | A long answer with a long URL is shown | Everything is usable, the text wraps inside the bubble, the input bar stays visible, and there is no horizontal page scroll. |
| AC-20 | The user uploads files on `/upload` | The upload succeeds | They land on the real `/chatbot` page (not a stub). |

## 7. Out of Scope

- Implementing the backend `POST /api/chat` endpoint (retrieval over Chroma/MongoDB, Neo4j queries, the LLM call). Needs its own backend spec.
- WebSockets, Server-Sent Events and streaming answers token by token.
- Keeping conversations after a page reload, conversation history on the server, several conversations or a conversation list.
- Sending earlier messages as context with each question (Open Question 2).
- Rendering Markdown, tables or charts in answers (Open Question 5).
- Showing sources/citations for answers (Open Question 4).
- Cancelling a pending request, editing or deleting messages, copy/regenerate buttons, feedback (thumbs up/down).
- Suggested questions, file attachments in the chat, voice input.
- Navigation links in the header/drawer, and a logout button.
- Token refresh; only expiry handling via `401` (FR-6.2).

## 8. Testing Guidance

Follow the existing layout (`tests/unit`, `tests/ui`, `tests/security`) and reuse `tests/conftest.py` fixtures (`fake_post`, `make_response`, the `user` fixture).

- **Unit — `tests/unit/test_chat_api.py`** (patch `requests.post`):
  - Uses `config.CHAT_URL`, `config.CHAT_TIMEOUT`, `allow_redirects=False`, `Authorization: Bearer <token>`, body `{"question": ...}`.
  - `validate_question`: blank, whitespace only, exactly 2,000 and 2,001 characters, text with surrounding whitespace (trimmed before the length check).
  - `extract_answer`: valid answer; missing, `null`, blank, non-string (`123`, list) → `None`; non-dict body → `None`.
  - `200` with answer → `ok` with the stripped answer; `200` with an empty, non-JSON or answer-less body → `MSG_EMPTY_ANSWER`.
  - `401` → `session_expired`; `403`, `400`, `422`, `429`, `404`, `500`, `502`, `503` → the matching fixed message.
  - `requests.Timeout` → `MSG_TIMEOUT`; `requests.ConnectionError` → `MSG_CONNECTION_ERROR`; no exception raised.
  - `ChatResult` `repr()` does not contain the answer.
- **Unit — `tests/unit/test_config.py`:** `CHAT_URL` built correctly with a trailing slash in `API_URL`; `CHAT_TIMEOUT` default 60, override, and invalid values (`abc`, `0`, `-1`) raise `ConfigError`.
- **UI — `tests/ui/test_chatbot_page.py`** (NiceGUI `User` fixture, `send_question` patched or `fake_post`):
  - Redirect to `/login` with no token.
  - Empty state shown; Send disabled with empty or whitespace input; enabled after typing.
  - Send and Enter both send one request; Shift+Enter does not.
  - User bubble, thinking indicator and busy state while the request is held (`fake_post.hold()`); a second click sends nothing.
  - Answer bubble appears and the indicator is removed on success; several turns stay in order.
  - Inline errors for `500`, `503`, `429` and network errors, with the question restored to the input and removed from the list; session cleared and redirect to `/login` on `401`.
  - Error clears on the next send.
- **UI — regression:** `tests/ui/test_upload_page.py` still passes. Its `upload_user` fixture registers a `/chatbot` stub; if that clashes with the real page, change the fixture (for example, assert on the redirect URL only) rather than the page.
- **Security — `tests/security/test_chatbot_security.py`:**
  - Question text, answer text and the token never appear in `caplog` for any outcome (success, each error, exception).
  - `<script>alert(1)</script>` and `<img src=x onerror=alert(1)>` in a question and in an answer render as text, not markup.
  - A server error body echoing internal details is not shown.
  - The token is sent only in the header, never in the URL or body.
  - Nothing is written to `app.storage.user` except the existing auth keys.
- **Manual check:** log in, upload a file, land on `/chatbot`, ask a question and see the answer. Ask a multi-line question with Shift+Enter. Stop the backend and confirm the connection error with the question back in the input. Resize to 360 px and confirm the layout. (Until the backend endpoint exists, use a stub `POST /api/chat` that returns a fixed answer.)

## 9. Open Questions

1. **Request/response shape:** is `{"question": "..."}` → `{"answer": "..."}` right for the future backend spec, or does it use other field names (for example `message` / `response`)? The page relies only on these two fields.
2. **Conversation context:** should the page send the earlier turns (for example `history: [{role, content}]`, capped at the last N messages) so follow-up questions like "and the second one?" work? This spec sends only the current question.
3. **Persistence:** should the conversation survive a page reload (stored on the backend per user), or is a per-tab, in-memory conversation enough for now?
4. **Sources:** will the backend return the documents or graph facts it used (for example `sources: [{document_id, filename, page}]`)? If so, a follow-up spec can show them under each answer.
5. **Markdown:** LLM answers often contain Markdown (lists, bold, tables). This spec shows plain text for safety. Rendering Markdown would need sanitizing (no raw HTML, safe links); confirm whether that is wanted.
6. **Limits:** is 2,000 characters a good maximum question length, and is 60 s a good default timeout for the full RAG + knowledge-graph answer path?
7. **Scope of data:** should answers use only the current user's documents (filtered by `user_id` from the token)? This is a backend decision, but it changes the empty-state text if a user has not uploaded anything yet.
