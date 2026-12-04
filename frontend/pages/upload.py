"""Document upload page: ``/upload`` (feature spec 05)."""

import asyncio
import logging
from dataclasses import dataclass, field

from fastapi.responses import RedirectResponse
from nicegui import app, run, ui
from nicegui.events import MultiUploadEventArguments

from frontend.components.layout import standard_layout
from frontend.services.session import clear_auth_session
from frontend.services.upload_api import MSG_GENERIC_FAILURE, MSG_SESSION_EXPIRED, UploadResult, submit_upload
from frontend.services.upload_files import (
    ACCEPT_ATTRIBUTE,
    ENCODE_OFFLOAD_BYTES,
    FILE_ICONS,
    MAX_FILE_SIZE_BYTES,
    MAX_FILES,
    EncodedFile,
    encode_file,
    extension_of,
    format_size,
    limits_hint,
    rejected_by_browser_message,
    validate_file,
)

logger = logging.getLogger(__name__)

PAGE_TITLE = 'Upload Documents | Decision Intelligence'
SUCCESS_ROUTE = '/chatbot'
LOGIN_ROUTE = '/login'
UPLOADING_LABEL = 'Uploading…'
PROCESSING_LABEL = 'Processing…'
PROGRESS_INTERVAL = 0.1  # seconds (NFR-2)


def upload_button_label(count: int) -> str:
    """``Upload``, ``Upload 1 file`` or ``Upload 3 files`` (FR-5.2)."""
    if count == 0:
        return 'Upload'
    return f'Upload {count} file' if count == 1 else f'Upload {count} files'


def totals_text(files: list[EncodedFile]) -> str:
    """``3 files · 4.1 MB`` (FR-4.5)."""
    count = len(files)
    noun = 'file' if count == 1 else 'files'
    return f'{count} {noun} · {format_size(sum(item.size for item in files))}'


@dataclass
class _UploadState:
    """Page-local state, one per browser tab. Never written to any storage (FR-4.4)."""

    files: list[EncodedFile] = field(default_factory=list)
    uploading: bool = False
    # Written by the upload worker thread, read by the page timer (FR-6.4). Plain ints only.
    sent: int = 0
    total: int = 0
    selection_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def report_progress(self, sent: int, total: int) -> None:
        """Progress callback for the worker thread: it only stores numbers, never touches the UI."""
        self.sent = sent
        self.total = total


def upload_heading() -> None:
    """Card heading and muted subtitle (FR-2.3)."""
    with ui.column().classes('w-full gap-1'):
        ui.label('Upload documents').classes('text-slate-900 font-semibold text-xl')
        ui.label('Add TXT, PDF, CSV or Excel files to start a conversation.').classes('text-slate-500 text-sm')


def file_picker(on_selection, on_rejected) -> ui.upload:
    """The configured ``ui.upload`` (FR-3.2).

    ``on_multi_upload`` receives each selection as one ordered batch, so files are validated one
    after another (an ``on_upload`` handler per file would run concurrently and race on the totals).
    """
    picker = ui.upload(
        multiple=True,
        auto_upload=True,
        max_file_size=MAX_FILE_SIZE_BYTES,
        max_files=MAX_FILES,
        on_multi_upload=on_selection,
        on_rejected=on_rejected,
        label='Drop files here or click to browse',
    ).classes('w-full border-2 border-dashed border-slate-300 rounded-lg') \
        .props('flat bordered hide-upload-btn') \
        .mark('file-picker')
    picker.props['accept'] = ACCEPT_ATTRIBUTE
    return picker


def file_row(item: EncodedFile, *, enabled: bool, on_remove) -> None:
    """One selected file: icon, name (with tooltip), size and a Remove button (FR-4.5)."""
    with ui.row().classes(
        'w-full flex items-center gap-3 py-2 border-b border-slate-100 last:border-b-0 no-wrap'
    ).mark('file-row'):
        ui.icon(FILE_ICONS.get(extension_of(item.filename), 'description')).classes('text-slate-500 text-xl shrink-0')
        # ui.label and tooltip text are escaped: file names are user-controlled (NFR-3).
        with ui.label(item.filename).classes('text-slate-700 text-base truncate flex-1 min-w-0'):
            ui.tooltip(item.filename)
        ui.label(format_size(item.size)).classes('text-slate-500 text-sm shrink-0')
        remove = ui.button(icon='close', color=None, on_click=lambda: on_remove(item)) \
            .props('flat round dense') \
            .classes('text-slate-500 hover:text-red-600 shrink-0') \
            .mark('file-remove')
        remove.props['aria-label'] = f'Remove {item.filename}'  # set directly: never parsed as a props string
        remove.set_enabled(enabled)


def upload_form() -> ui.card:
    """Build the upload card and wire up its events."""
    state = _UploadState()

    with ui.card().props('flat').classes(
        'bg-white shadow-sm border border-slate-200 rounded-lg p-6 w-full max-w-2xl gap-4'
    ).mark('upload-card') as card:
        upload_heading()

        picker = file_picker(lambda e: handle_selection(e), lambda: handle_rejected())
        ui.label(limits_hint()).classes('text-slate-500 text-sm')

        selection_errors = ui.column().classes('w-full gap-1') \
            .props('role=alert aria-live=polite') \
            .mark('selection-errors')

        file_list = ui.column().classes('w-full gap-0').mark('file-list')
        totals = ui.label('').classes('text-slate-500 text-sm').mark('file-totals')

        with ui.column().classes('w-full gap-1').mark('upload-progress') as progress_box:
            progress_bar = ui.linear_progress(value=0, size='8px', show_value=False, color='blue-6') \
                .props('rounded').classes('w-full')
            progress_label = ui.label(UPLOADING_LABEL).classes('text-slate-500 text-sm')
        progress_box.set_visibility(False)

        upload_error = ui.label('') \
            .classes('text-red-600 text-sm') \
            .props('role=alert aria-live=polite') \
            .mark('upload-error')
        upload_error.set_visibility(False)

        # flex-col-reverse puts Upload first on mobile; on sm+ the row is right-aligned.
        with ui.element('div').classes('w-full flex flex-col-reverse sm:flex-row sm:justify-end gap-2'):
            clear_button = ui.button('Clear all', color=None, on_click=lambda: clear_all()) \
                .classes('w-full sm:w-auto bg-gray-100 text-gray-800 hover:bg-gray-200') \
                .props('unelevated no-caps') \
                .mark('clear-all')
            upload_button = ui.button('Upload', icon='cloud_upload', color=None, on_click=lambda: handle_upload()) \
                .classes('w-full sm:w-auto bg-blue-600 text-white hover:bg-blue-700') \
                .props('unelevated no-caps') \
                .mark('upload-submit')

    progress_timer = ui.timer(PROGRESS_INTERVAL, lambda: show_progress(), active=False)

    # --- rendering helpers -------------------------------------------------------------------

    def render_files() -> None:
        file_list.clear()
        with file_list:
            if not state.files:
                ui.label('No files selected yet.').classes('text-slate-500 text-sm')
            for item in state.files:
                file_row(item, enabled=not state.uploading, on_remove=remove_file)
        totals.set_text(totals_text(state.files))
        totals.set_visibility(bool(state.files))
        refresh_controls()

    def refresh_controls() -> None:
        has_files = bool(state.files)
        upload_button.set_enabled(has_files and not state.uploading)
        clear_button.set_enabled(has_files and not state.uploading)
        picker.set_enabled(not state.uploading)
        if not state.uploading:
            upload_button.set_text(upload_button_label(len(state.files)))

    def show_selection_errors(messages: list[str]) -> None:
        selection_errors.clear()
        with selection_errors:
            for message in messages:
                ui.label(message).classes('text-red-600 text-sm')
        selection_errors.set_visibility(bool(messages))

    def show_upload_error(message: str) -> None:
        upload_error.set_text(message)
        upload_error.set_visibility(True)

    def clear_upload_error() -> None:
        upload_error.set_text('')
        upload_error.set_visibility(False)

    def show_progress() -> None:
        """Timer callback: copy the worker's byte counter into the bar (FR-6.4)."""
        if state.total <= 0:
            fraction = 0.0
        else:
            fraction = min(state.sent / state.total, 1.0)
        progress_bar.set_value(fraction)
        if state.total > 0 and state.sent >= state.total:
            progress_label.set_text(PROCESSING_LABEL)
        else:
            progress_label.set_text(f'{UPLOADING_LABEL} {round(fraction * 100)}%')

    def start_progress() -> None:
        state.sent = 0
        state.total = 0
        progress_bar.set_value(0)
        progress_label.set_text(f'{UPLOADING_LABEL} 0%')
        progress_box.set_visibility(True)
        progress_timer.activate()

    def stop_progress(*, hide: bool) -> None:
        progress_timer.deactivate()
        if hide:
            progress_box.set_visibility(False)
        else:
            show_progress()

    def set_busy(busy: bool) -> None:
        state.uploading = busy
        if busy:
            upload_button.set_text(UPLOADING_LABEL)
            upload_button.props('loading')
        else:
            upload_button.props(remove='loading')
        render_files()  # re-renders the Remove buttons in the right enabled state

    # --- event handlers ----------------------------------------------------------------------

    async def handle_selection(event: MultiUploadEventArguments) -> None:
        """Validate and encode one selection, in order (FR-3.3, FR-3.5, FR-4.1)."""
        async with state.selection_lock:
            if state.uploading:  # the picker is disabled while uploading; ignore a tampered client
                picker.reset()
                return
            messages: list[str] = []
            added = 0
            for upload in event.files:
                message = validate_file(upload.name, upload.size(), state.files)
                if message is not None:
                    if message not in messages:  # e.g. the count message is shown once
                        messages.append(message)
                    continue
                data = await upload.read()
                if len(data) > ENCODE_OFFLOAD_BYTES:
                    encoded = await run.io_bound(encode_file, upload.name, data)
                else:
                    encoded = encode_file(upload.name, data)
                del data
                # The real size may differ from the reported one: re-check before adding.
                message = validate_file(encoded.filename, encoded.size, state.files)
                if message is not None:
                    messages.append(message)
                    continue
                state.files.append(encoded)
                added += 1
            logger.info('Files selected: added=%s rejected=%s', added, len(event.files) - added)
            picker.reset()  # empty Quasar's queue so its count limit applies per selection
            show_selection_errors(messages)
            clear_upload_error()
            render_files()

    def handle_rejected() -> None:
        """The picker refused files on the client (size or count) before they reached Python."""
        show_selection_errors([rejected_by_browser_message()])

    def remove_file(item: EncodedFile) -> None:
        if state.uploading:
            return
        state.files = [f for f in state.files if f is not item]
        clear_upload_error()
        render_files()

    def clear_all() -> None:
        if state.uploading:
            return
        state.files = []
        picker.reset()
        show_selection_errors([])
        clear_upload_error()
        render_files()

    async def handle_upload() -> None:
        if state.uploading or not state.files:  # double-submit guard lives here, not only in the button (FR-6.2)
            return
        token = app.storage.user.get('access_token')
        if not token:
            expire_session()
            return
        files = list(state.files)  # snapshot: the list can't change mid-upload
        set_busy(True)
        clear_upload_error()
        start_progress()
        try:
            result = await run.io_bound(submit_upload, files, token, state.report_progress)
        except Exception as exc:  # pylint: disable=broad-except
            # Type name only: exception text may contain internal URLs (FR-7.5).
            logger.error('Unexpected error while uploading files: %s', type(exc).__name__)
            result = UploadResult(ok=False, error=MSG_GENERIC_FAILURE)

        if result.ok:
            state.sent = state.total = max(state.total, 1)
            stop_progress(hide=False)  # shows 100%
            state.files = []  # release the Base64 data (FR-7.1)
            ui.navigate.to(SUCCESS_ROUTE)  # stay busy so nothing can be resubmitted
            return

        stop_progress(hide=True)
        if result.session_expired:
            expire_session()
            return

        set_busy(False)
        show_upload_error(result.error or MSG_GENERIC_FAILURE)

    def expire_session() -> None:
        """401 or missing token: log the user out and send them to the login page (FR-7.2)."""
        clear_auth_session()
        ui.notify(MSG_SESSION_EXPIRED, type='warning')
        ui.navigate.to(LOGIN_ROUTE)

    show_selection_errors([])
    render_files()
    return card


@ui.page('/upload', title=PAGE_TITLE)
def upload_page() -> RedirectResponse | None:
    """Route handler: access guard, then the standard shell with the upload card (FR-1)."""
    if not app.storage.user.get('access_token'):
        # Redirect before any UI is built, so no upload handler exists for anonymous users (FR-1.4).
        return RedirectResponse(LOGIN_ROUTE)
    content = standard_layout()
    with content:
        with ui.column().classes('w-full items-center'):
            upload_form()
    return None
