"""Chatbot page: ``/chatbot`` (feature spec 10).

One chat card: header, a scrolling message list, an inline error area and the input bar. Each
question is sent in one plain ``POST /api/chat`` request (no WebSocket, no streaming). The
conversation lives only in page-local state, one per browser tab (FR-3.6).
"""

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from fastapi.responses import RedirectResponse
from nicegui import app, run, ui

from frontend.components.layout import standard_layout
from frontend.services.chat_api import (
    MAX_QUESTION_LENGTH,
    MSG_GENERIC_FAILURE,
    MSG_SESSION_EXPIRED,
    ChatResult,
    send_question,
    validate_question,
)
from frontend.services.session import clear_auth_session

logger = logging.getLogger(__name__)

PAGE_TITLE = 'Assistant | Decision Intelligence'
LOGIN_ROUTE = '/login'
USER_NAME = 'You'
ASSISTANT_NAME = 'Assistant'
ASSISTANT_ICON = 'smart_toy'
THINKING_TEXT = 'Assistant is thinking…'
PLACEHOLDER = 'Ask a question…'

MESSAGE_TEXT_CLASSES = 'whitespace-pre-wrap break-words'
BUBBLE_WIDTH_CLASSES = 'max-w-[85%] md:max-w-[75%]'  # NFR-1


@dataclass(frozen=True)
class ChatMessage:
    """One message in the conversation. Never written to any storage (FR-3.6)."""

    role: Literal['user', 'assistant']
    # repr=False: message text may contain confidential document content (NFR-3).
    text: str = field(repr=False)
    created_at: datetime = field(default_factory=datetime.now)


@dataclass
class _ChatState:
    """Page-local state, one per browser tab (FR-3.6, FR-5.3)."""

    messages: list[ChatMessage] = field(default_factory=list)
    pending: bool = False


# --- components ----------------------------------------------------------------------------------

def chat_header() -> None:
    """Card title and muted subtitle (FR-2.3)."""
    with ui.column().classes('w-full px-6 py-4 border-b border-slate-200 gap-1'):
        ui.label('Assistant').classes('text-slate-900 font-semibold text-xl')
        ui.label('Ask questions about your uploaded documents.').classes('text-slate-500 text-sm')


def chat_bubble(message: ChatMessage) -> ui.chat_message:
    """One ``ui.chat_message`` for ``message`` (FR-3.1).

    The text is passed as ``text=`` with ``text_html=False``, so NiceGUI HTML-escapes it: markup in a
    question or an answer is shown literally and never executes or renders (FR-3.2, NFR-3).
    """
    sent = message.role == 'user'
    bubble = ui.chat_message(
        text=message.text,
        name=USER_NAME if sent else ASSISTANT_NAME,
        stamp=message.created_at.strftime('%H:%M'),
        sent=sent,
        text_html=False,
    ).classes(f'{BUBBLE_WIDTH_CLASSES} {"self-end" if sent else "self-start"}')
    if sent:
        bubble.props('bg-color=blue-6 text-color=white').mark('chat-message-user')
    else:
        bubble.props('bg-color=grey-2 text-color=grey-10').mark('chat-message-assistant')
        with bubble.add_slot('avatar'):
            ui.icon(ASSISTANT_ICON).classes('text-3xl text-slate-500 mr-2 self-end')
    for part in bubble.default_slot.children:  # the escaped text parts
        part.classes(MESSAGE_TEXT_CLASSES)
    return bubble


def empty_state() -> ui.column:
    """Shown while the conversation has no messages (FR-3.3)."""
    with ui.column().classes('w-full items-center text-center gap-2 py-16').mark('chat-empty') as box:
        ui.icon('forum').classes('text-5xl text-slate-300')
        ui.label('No messages yet').classes('text-slate-700 text-base')
        ui.label('Ask a question about your uploaded documents to get started.').classes('text-slate-500 text-sm')
    return box


def thinking_indicator() -> ui.row:
    """Assistant-side row with a spinner and text, so it is not only visual (FR-3.4, NFR-4)."""
    with ui.row().classes('items-center gap-2 self-start no-wrap').mark('chat-thinking') as row:
        ui.icon(ASSISTANT_ICON).classes('text-3xl text-slate-500')
        ui.spinner('dots', size='md').classes('text-slate-500')
        ui.label(THINKING_TEXT).classes('text-slate-500 text-sm')
    return row


class MessageList:
    """The scrolling conversation: messages, empty state and thinking indicator (FR-3).

    New messages are appended to the existing column; the list is never rebuilt (NFR-2).
    """

    def __init__(self, state: _ChatState) -> None:
        self._state = state
        self._bubbles: dict[int, ui.chat_message] = {}
        self._thinking: ui.row | None = None
        self._empty: ui.column | None = None
        # NiceGUI already pads the scroll area's content, so the padding lives there.
        self.scroll_area = ui.scroll_area().classes('w-full flex-1 min-h-0') \
            .props('role=log aria-live=polite') \
            .mark('chat-messages')
        with self.scroll_area:
            self._column = ui.column().classes('w-full gap-3')
        for message in state.messages:
            self._append_bubble(message)
        self._sync_empty_state()

    def add(self, message: ChatMessage) -> None:
        """Append ``message`` to the conversation and scroll to it (FR-3.1, FR-3.5)."""
        self._state.messages.append(message)
        self._append_bubble(message)
        self._sync_empty_state()
        self.scroll_to_bottom()

    def remove(self, message: ChatMessage) -> None:
        """Remove ``message`` (a failed question, FR-6.3) from the conversation."""
        self._state.messages = [m for m in self._state.messages if m is not message]
        bubble = self._bubbles.pop(id(message), None)
        if bubble is not None:
            bubble.delete()
        self._sync_empty_state()

    def show_thinking(self) -> None:
        if self._thinking is None:
            with self._column:
                self._thinking = thinking_indicator()
        self.scroll_to_bottom()

    def hide_thinking(self) -> None:
        if self._thinking is not None:
            self._thinking.delete()
            self._thinking = None

    def scroll_to_bottom(self) -> None:
        self.scroll_area.scroll_to(percent=1.0)

    def _append_bubble(self, message: ChatMessage) -> None:
        with self._column:
            bubble = chat_bubble(message)
        if self._thinking is not None:  # the indicator always stays last
            self._thinking.move(target_index=-1)
        self._bubbles[id(message)] = bubble

    def _sync_empty_state(self) -> None:
        if self._state.messages and self._empty is not None:
            self._empty.delete()
            self._empty = None
        elif not self._state.messages and self._empty is None:
            with self._column:
                self._empty = empty_state()
            self._empty.move(target_index=0)


def message_list(state: _ChatState) -> MessageList:
    """Scroll area with the messages, the empty state and the thinking indicator (FR-3)."""
    return MessageList(state)


class ErrorArea:
    """Inline error above the input: hidden when there is no error (FR-6.3)."""

    def __init__(self) -> None:
        with ui.row().classes('w-full px-6 pt-3 flex items-center gap-2 no-wrap') \
                .props('role=alert aria-live=polite') \
                .mark('chat-error') as self.box:
            ui.icon('error_outline').classes('text-red-600 text-lg shrink-0')
            self.label = ui.label('').classes('text-red-600 text-sm')
        self.clear()

    @property
    def text(self) -> str:
        return self.label.text if self.box.visible else ''

    def show(self, message: str) -> None:
        self.label.set_text(message)
        self.box.set_visibility(True)

    def clear(self) -> None:
        self.label.set_text('')
        self.box.set_visibility(False)


def error_area() -> ErrorArea:
    """Inline error label with show/clear helpers (FR-6.3)."""
    return ErrorArea()


class ChatInput:
    """Textarea, Enter handling and the Send button (FR-4)."""

    def __init__(self, state: _ChatState, on_send: Callable[[], Awaitable[None]]) -> None:
        self._state = state
        with ui.row().classes('w-full px-4 py-3 border-t border-slate-200 flex items-end gap-2 no-wrap'):
            self.textarea = ui.textarea(placeholder=PLACEHOLDER, on_change=lambda: self.refresh()) \
                .classes('flex-1 min-w-0') \
                .props(f'outlined dense autogrow counter maxlength={MAX_QUESTION_LENGTH}') \
                .mark('chat-input')
            # Set directly, never parsed as a props string.
            self.textarea.props['aria-label'] = 'Your question'
            self.textarea.props['input-class'] = 'max-h-40 overflow-y-auto'  # grows to ~5 lines, then scrolls
            # Enter sends; Shift+Enter (and other modifier combos) keep the browser's default new line.
            # `.exact` only fires with no modifier held, `.prevent` stops the new line (FR-4.2).
            self.textarea.on('keydown.enter.exact.prevent', on_send)

            self.button = ui.button(icon='send', color=None, on_click=on_send) \
                .classes('bg-blue-600 text-white hover:bg-blue-700 shrink-0') \
                .props('unelevated no-caps') \
                .mark('chat-send')
            self.button.props['aria-label'] = 'Send'
            with self.button:
                ui.label('Send').classes('hidden sm:inline ml-2')  # icon-only below `sm` (NFR-1)
        self.refresh()

    @property
    def text(self) -> str:
        return self.textarea.value or ''

    def set_text(self, text: str) -> None:
        self.textarea.set_value(text)

    def focus(self) -> None:
        self.textarea.run_method('focus')

    def refresh(self) -> None:
        """Send is enabled only for non-blank text and no pending request (FR-4.4, FR-5.2)."""
        if self._state.pending:
            self.button.props('loading')
            self.button.set_enabled(False)
        else:
            self.button.props(remove='loading')
            self.button.set_enabled(bool(self.text.strip()))


def chat_input(state: _ChatState, on_send: Callable[[], Awaitable[None]]) -> ChatInput:
    """Textarea, Enter handling and the Send button (FR-4)."""
    return ChatInput(state, on_send)


# --- page ----------------------------------------------------------------------------------------

def chat_card() -> ui.card:
    """Build the chat card and wire up the send flow (FR-2 to FR-6)."""
    state = _ChatState()

    with ui.card().props('flat').classes(
        'bg-white shadow-sm border border-slate-200 rounded-lg w-full max-w-3xl '
        'h-[calc(100vh-8rem)] min-h-[420px] flex flex-col gap-0 p-0'
    ).mark('chat-card') as card:
        chat_header()
        messages = message_list(state)
        errors = error_area()
        composer = chat_input(state, lambda: handle_send())

    def set_pending(pending: bool) -> None:
        state.pending = pending
        if pending:
            messages.show_thinking()
        else:
            messages.hide_thinking()
        composer.refresh()

    def expire_session() -> None:
        """401 or missing token: log the user out and send them to the login page (FR-6.2)."""
        clear_auth_session()
        ui.notify(MSG_SESSION_EXPIRED, type='warning')
        ui.navigate.to(LOGIN_ROUTE)

    def restore_failed_question(question: ChatMessage, error: str) -> None:
        """Put the failed question back in the input, unless the user already typed a new one (FR-6.3)."""
        if not composer.text.strip():
            messages.remove(question)
            composer.set_text(question.text)
        errors.show(error)

    async def handle_send() -> None:
        if state.pending:  # double-submit guard lives here, not only in the button (FR-5.3)
            return
        raw = composer.text
        if not raw.strip():  # blank text is never sent (FR-4.3)
            return
        invalid = validate_question(raw)
        if invalid is not None:
            errors.show(invalid)
            return
        token = app.storage.user.get('access_token')
        if not token:
            expire_session()
            return

        question = ChatMessage(role='user', text=raw.strip())
        messages.add(question)  # FR-4.5: user message, clear input, clear error, thinking, request
        composer.set_text('')
        errors.clear()
        set_pending(True)
        try:
            try:
                result = await run.io_bound(send_question, question.text, token)
            except Exception as exc:  # pylint: disable=broad-except
                # Type name only: exception text may contain internal URLs or content (FR-6.5).
                logger.error('Unexpected error while asking the assistant: %s', type(exc).__name__)
                result = ChatResult(ok=False, error=MSG_GENERIC_FAILURE)
        finally:
            set_pending(False)  # the busy state ends in every outcome (FR-5.6)

        if result.session_expired:
            expire_session()
            return
        if result.ok and result.answer:
            messages.add(ChatMessage(role='assistant', text=result.answer))
        else:
            restore_failed_question(question, result.error or MSG_GENERIC_FAILURE)
        composer.refresh()
        composer.focus()

    composer.focus()
    return card


@ui.page('/chatbot', title=PAGE_TITLE)
def chatbot_page() -> RedirectResponse | None:
    """Route handler: access guard, then the standard shell with the chat card (FR-1, FR-2)."""
    if not app.storage.user.get('access_token'):
        # Redirect before any UI is built, so no chat handler exists for anonymous users (FR-1.4).
        return RedirectResponse(LOGIN_ROUTE)
    content = standard_layout()
    with content:
        with ui.column().classes('w-full items-center'):
            chat_card()
    return None
