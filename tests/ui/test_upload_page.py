"""Test spec 05 §4: the ``/upload`` page with the NiceGUI ``User`` fixture."""

import asyncio
import base64
import json
import sys
import threading
import time

import pytest
import requests
from nicegui import app, ui
from nicegui.testing import User
from nicegui.testing.user_interaction import UserInteraction

from frontend.services.api_common import MSG_CONNECTION_ERROR, MSG_SERVER_ERROR
from frontend.services.upload_api import (
    MSG_FORBIDDEN,
    MSG_GENERIC_FAILURE,
    MSG_REJECTED,
    MSG_SESSION_EXPIRED,
    MSG_TOO_LARGE,
)
from frontend.services.upload_files import MAX_FILE_SIZE_BYTES, MAX_FILES, format_size, limits_hint
from tests.conftest import (
    SAMPLE_FILES,
    TOKEN,
    UPLOAD_URL,
    FakePost,
    make_blob,
    make_response,
    pick_files,
    upload_ok,
)

RETRIES = 50
TXT, PDF, XLS, XLSX = (SAMPLE_FILES[k] for k in ('txt', 'pdf', 'xls', 'xlsx'))


def marked(user: User, marker: str) -> list:
    """All elements with ``marker``, hidden ones included (``user.find`` skips invisible elements)."""
    found = [e for e in user.client.elements.values() if marker in e._markers]  # pylint: disable=protected-access
    return sorted(found, key=lambda e: e.id)


def element(user: User, marker: str):
    found = marked(user, marker)
    assert len(found) == 1, f'expected exactly one element marked {marker!r}, got {len(found)}'
    return found[0]


def rows(user: User) -> list:
    return marked(user, 'file-row')


def row_names(user: User) -> list[str]:
    names = []
    for row in rows(user):
        labels = [child for child in row.default_slot.children if isinstance(child, ui.label)]
        names.append(labels[0].text)
    return names


def submit_button(user: User):
    return element(user, 'upload-submit')


def error_text(user: User) -> str:
    label = element(user, 'upload-error')
    return label.text if label.visible else ''


def selection_messages(user: User) -> list[str]:
    box = element(user, 'selection-errors')
    return [child.text for child in box.default_slot.children if isinstance(child, ui.label)]


async def click_upload(user: User) -> None:
    user.find(marker='upload-submit').click()


async def wait_for(condition, retries: int = 200) -> None:
    for _ in range(retries):
        if condition():
            return
        await asyncio.sleep(0.02)
    raise AssertionError('condition not met in time')


def page_module():
    """The live page module. Never import it at test-module level (see test_ui_u52)."""
    return sys.modules['frontend.pages.upload']


def progress_parts(user: User) -> tuple[ui.linear_progress, ui.label]:
    box = element(user, 'upload-progress')
    bar = next(c for c in box.default_slot.children if isinstance(c, ui.linear_progress))
    label = next(c for c in box.default_slot.children if isinstance(c, ui.label))
    return bar, label


def progress_timer(user: User) -> ui.timer:
    timers = [e for e in user.client.elements.values() if isinstance(e, ui.timer)]
    assert len(timers) == 1, f'expected one progress timer, got {len(timers)}'
    return timers[0]


def raise_runtime_error(*args, **kwargs):
    raise RuntimeError('boom')


# --- 4.1 access and rendering ----------------------------------------------------------------

async def test_ui_u01_initial_render(upload_user: User) -> None:
    for text in ('Upload documents', 'Add TXT, PDF, CSV or Excel files to start a conversation.',
                 limits_hint(), 'No files selected yet.'):
        await upload_user.should_see(text)
    button = submit_button(upload_user)
    assert button.text == 'Upload' and not button.enabled


async def test_ui_u02_page_title(upload_user: User) -> None:
    assert upload_user.client.resolve_title() == 'Upload Documents | Decision Intelligence'


async def test_ui_u03_anonymous_user_is_redirected_to_login(user: User, fake_post: FakePost) -> None:
    response = await user.http_client.get('/upload', follow_redirects=False)
    assert response.status_code in (302, 303, 307) and response.headers['location'] == '/login'
    await user.open('/upload')
    await user.should_see('Log in')
    await user.should_not_see(marker='upload-card')
    assert fake_post.calls == []


async def test_ui_u04_empty_token_counts_as_missing(user: User) -> None:
    await user.open('/login')
    app.storage.user['access_token'] = ''
    await user.open('/upload')
    await user.should_see('Log in')
    await user.should_not_see(marker='upload-card')


async def test_ui_u05_markers_are_unique(upload_user: User) -> None:
    for marker in ('upload-card', 'file-picker', 'selection-errors', 'file-list', 'file-totals',
                   'upload-progress', 'upload-error', 'clear-all', 'upload-submit'):
        element(upload_user, marker)


async def test_ui_u06_header_and_drawer(upload_user: User) -> None:
    await upload_user.should_see('Decision Intelligence')
    assert upload_user.find(kind=ui.left_drawer).elements


async def test_ui_u07_picker_configuration(upload_user: User) -> None:
    picker = element(upload_user, 'file-picker')
    assert picker.props['multiple'] is True and picker.props['auto-upload'] is True
    assert picker.props['accept'] == '.txt,.pdf,.csv,.xls,.xlsx'
    assert picker.props['hide-upload-btn'] is True
    assert picker.props['max-file-size'] == MAX_FILE_SIZE_BYTES and picker.props['max-files'] == MAX_FILES


async def test_ui_u08_hint_follows_the_constants(upload_user: User, monkeypatch: pytest.MonkeyPatch) -> None:
    files_module = sys.modules['frontend.services.upload_files']
    monkeypatch.setattr(files_module, 'MAX_FILES', 5)
    monkeypatch.setattr(files_module, 'MAX_FILE_SIZE_BYTES', 4 * 1024 * 1024)
    monkeypatch.setattr(files_module, 'MAX_TOTAL_SIZE_BYTES', 12 * 1024 * 1024)
    await upload_user.open('/upload')
    await upload_user.should_see('Accepted: .txt, .pdf, .csv, .xls, .xlsx · up to 4 MB per file, 12 MB total, 5 files')


async def test_ui_u09_progress_and_errors_hidden(upload_user: User) -> None:
    assert not element(upload_user, 'upload-progress').visible
    assert not element(upload_user, 'upload-error').visible
    assert selection_messages(upload_user) == []


async def test_ui_u10_design_classes(upload_user: User) -> None:
    card = element(upload_user, 'upload-card')
    assert {'bg-white', 'shadow-sm', 'border-slate-200', 'rounded-lg', 'max-w-2xl'} <= set(card.classes)
    assert 'flat' in card.props
    upload = submit_button(upload_user)
    assert {'bg-blue-600', 'w-full', 'sm:w-auto'} <= set(upload.classes) and 'unelevated' in upload.props
    assert {'bg-gray-100', 'text-gray-800'} <= set(element(upload_user, 'clear-all').classes)


# --- 4.2 selecting files and button state ----------------------------------------------------

async def test_ui_u11_three_files_in_one_selection(upload_user: User) -> None:
    await pick_files(upload_user, TXT, PDF, XLSX)
    assert row_names(upload_user) == ['notes.txt', 'report.pdf', 'sheet.xlsx']
    button = submit_button(upload_user)
    assert button.text == 'Upload 3 files' and button.enabled


async def test_ui_u12_singular_label(upload_user: User) -> None:
    await pick_files(upload_user, PDF)
    assert submit_button(upload_user).text == 'Upload 1 file'


async def test_ui_u13_row_contents(upload_user: User) -> None:
    await pick_files(upload_user, TXT, PDF, XLS, XLSX)
    icons = [next(c for c in row.default_slot.children if isinstance(c, ui.icon)).name for row in rows(upload_user)]
    assert icons == ['description', 'picture_as_pdf', 'table_chart', 'table_chart']
    await upload_user.should_see(format_size(len(PDF[1])))


async def test_ui_u14_totals(upload_user: User) -> None:
    await pick_files(upload_user, TXT, PDF)
    total = format_size(len(TXT[1]) + len(PDF[1]))
    assert element(upload_user, 'file-totals').text == f'2 files · {total}'


async def test_ui_u15_unsupported_type(upload_user: User) -> None:
    await pick_files(upload_user, ('notes.docx', b'PK\x03\x04'))
    assert rows(upload_user) == []
    assert selection_messages(upload_user) == [
        '"notes.docx" is not a supported file type. Only TXT, PDF, CSV, XLS and XLSX files are allowed.']
    assert not submit_button(upload_user).enabled


async def test_ui_u16_mixed_selection(upload_user: User) -> None:
    await pick_files(upload_user, ('a.pdf', b'%PDF'), ('b.png', b'\x89PNG'))
    assert row_names(upload_user) == ['a.pdf']
    messages = selection_messages(upload_user)
    assert len(messages) == 1 and '"b.png"' in messages[0]
    assert submit_button(upload_user).enabled


async def test_ui_u17_upper_case_extension(upload_user: User) -> None:
    await pick_files(upload_user, ('REPORT.XLSX', XLSX[1]))
    assert row_names(upload_user) == ['REPORT.XLSX']


async def test_ui_u18_empty_and_oversized(upload_user: User) -> None:
    await pick_files(upload_user, ('empty.txt', b''), ('huge.pdf', b'x' * (MAX_FILE_SIZE_BYTES + 1)))
    assert rows(upload_user) == []
    assert selection_messages(upload_user) == ['"empty.txt" is empty.', '"huge.pdf" is larger than 10 MB.']


async def test_ui_u19_count_limit(upload_user: User) -> None:
    await pick_files(upload_user, *[(f'f{i}.txt', b'x') for i in range(MAX_FILES)])
    await pick_files(upload_user, ('extra.txt', b'x'))
    assert len(rows(upload_user)) == MAX_FILES
    assert selection_messages(upload_user) == ['You can upload at most 10 files at a time.']


async def test_ui_u20_duplicate(upload_user: User) -> None:
    await pick_files(upload_user, PDF)
    await pick_files(upload_user, PDF)
    assert row_names(upload_user) == ['report.pdf']
    assert selection_messages(upload_user) == ['"report.pdf" is already selected.']


async def test_ui_u21_several_invalid_files_are_grouped(upload_user: User) -> None:
    await pick_files(upload_user, ('a.exe', b'MZ'), ('b.png', b'\x89PNG'), ('c.docx', b'PK'))
    messages = selection_messages(upload_user)  # every label is a child of the one selection-errors box
    assert len(messages) == 3
    for name, message in zip(('a.exe', 'b.png', 'c.docx'), messages):
        assert f'"{name}"' in message
    assert rows(upload_user) == []


async def test_ui_u22_new_selection_replaces_errors(upload_user: User) -> None:
    await pick_files(upload_user, ('bad.exe', b'MZ'))
    await pick_files(upload_user, TXT)
    assert selection_messages(upload_user) == []


async def test_ui_u23_client_side_rejection(upload_user: User) -> None:
    await pick_files(upload_user, TXT)
    picker = element(upload_user, 'file-picker')
    with upload_user:  # what Quasar does when a file breaks max-file-size or max-files
        for listener in list(picker._event_listeners.values()):  # pylint: disable=protected-access
            if listener.type == 'rejected':
                listener.handler()
    await wait_for(lambda: bool(selection_messages(upload_user)))
    assert 'Some files were not added' in selection_messages(upload_user)[0]
    assert row_names(upload_user) == ['notes.txt']


async def test_ui_u24_remove_last_file(upload_user: User) -> None:
    await pick_files(upload_user, PDF)
    upload_user.find(marker='file-remove').click()
    await upload_user.should_see('No files selected yet.')
    assert not submit_button(upload_user).enabled
    assert not element(upload_user, 'file-totals').visible


async def test_ui_u25_pick_again_after_remove(upload_user: User) -> None:
    await pick_files(upload_user, PDF)
    upload_user.find(marker='file-remove').click()
    await pick_files(upload_user, PDF)
    assert row_names(upload_user) == ['report.pdf'] and selection_messages(upload_user) == []


async def test_ui_u26_remove_middle_file(upload_user: User) -> None:
    await pick_files(upload_user, TXT, PDF, XLSX)
    middle = rows(upload_user)[1]
    remove = next(c for c in middle.default_slot.children if isinstance(c, ui.button))
    UserInteraction(upload_user, {remove}, None).click()
    await wait_for(lambda: len(rows(upload_user)) == 2)
    assert row_names(upload_user) == ['notes.txt', 'sheet.xlsx']


async def test_ui_u27_u28_clear_all(upload_user: User) -> None:
    assert not element(upload_user, 'clear-all').enabled
    await pick_files(upload_user, TXT, ('bad.exe', b'MZ'))
    upload_user.find(marker='clear-all').click()
    await upload_user.should_see('No files selected yet.')
    assert selection_messages(upload_user) == []
    assert not submit_button(upload_user).enabled and not element(upload_user, 'clear-all').enabled


async def test_ui_u29_remove_button_aria_label(upload_user: User) -> None:
    await pick_files(upload_user, PDF)
    assert element(upload_user, 'file-remove').props['aria-label'] == 'Remove report.pdf'


async def test_ui_u30_encoding_does_not_block_the_event_loop(
    upload_user: User, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A slow encode of a 5 MB file must run off the event loop, so a concurrent ticker keeps ticking."""
    page = page_module()
    real_encode = page.encode_file
    ticks = 0
    ticks_during_encode: list[int] = []

    def slow_encode(name: str, data: bytes):
        start = ticks
        time.sleep(0.3)  # would freeze the whole UI if this ran on the event loop
        ticks_during_encode.append(ticks - start)
        return real_encode(name, data)

    monkeypatch.setattr(page, 'encode_file', slow_encode)
    stop = asyncio.Event()

    async def ticker() -> None:
        nonlocal ticks
        while not stop.is_set():
            ticks += 1
            await asyncio.sleep(0.01)

    task = asyncio.create_task(ticker())
    try:
        await pick_files(upload_user, ('big.pdf', make_blob(5 * 1024 * 1024)))
    finally:
        stop.set()
        await task
    assert ticks_during_encode and ticks_during_encode[0] >= 5
    assert row_names(upload_user) == ['big.pdf']


# --- 4.3 upload, busy state and progress -----------------------------------------------------

async def test_ui_u31_upload_sends_all_files_in_order(upload_user: User, fake_post: FakePost) -> None:
    await pick_files(upload_user, TXT, PDF, XLSX)
    await click_upload(upload_user)
    await upload_user.should_see('Chatbot stub', retries=RETRIES)
    assert len(fake_post.calls) == 1
    url, kwargs = fake_post.calls[0]
    assert url == UPLOAD_URL and kwargs['headers']['Authorization'] == f'Bearer {TOKEN}'
    sent = json.loads(fake_post.bodies[0])['files']
    assert [f['filename'] for f in sent] == ['notes.txt', 'report.pdf', 'sheet.xlsx']
    for item, (_, data) in zip(sent, (TXT, PDF, XLSX)):
        assert base64.b64decode(item['content']) == data and item['size'] == len(data)


async def test_ui_u32_u33_busy_state_and_double_click(upload_user: User, fake_post: FakePost) -> None:
    await pick_files(upload_user, TXT, PDF)
    gate = fake_post.hold()
    await click_upload(upload_user)
    await fake_post.wait_started()
    button = submit_button(upload_user)
    assert not button.enabled and 'loading' in button.props and button.text == 'Uploading…'
    assert not element(upload_user, 'file-picker').enabled
    assert not element(upload_user, 'clear-all').enabled
    assert all(not b.enabled for b in upload_user.find(marker='file-remove').elements)
    assert element(upload_user, 'upload-progress').visible
    for _ in range(3):
        await click_upload(upload_user)
    gate.set()
    await upload_user.should_see('Chatbot stub', retries=RETRIES)
    assert len(fake_post.calls) == 1


async def test_ui_u34_guard_is_in_the_handler(upload_user: User, fake_post: FakePost) -> None:
    await pick_files(upload_user, TXT)
    gate = fake_post.hold()
    await click_upload(upload_user)
    await fake_post.wait_started()
    submit_button(upload_user).enable()  # simulate a tampered client
    await click_upload(upload_user)
    gate.set()
    await upload_user.should_see('Chatbot stub', retries=RETRIES)
    assert len(fake_post.calls) == 1


async def test_ui_u35_u36_progress_moves_then_processing(upload_user: User, fake_post: FakePost) -> None:
    await pick_files(upload_user, ('big.pdf', b'x' * 200_000))
    fake_post.chunk_size = 8192
    fake_post.chunk_delay = 0.01
    gate = fake_post.hold()  # held *after* the body has been drained
    await click_upload(upload_user)
    box = element(upload_user, 'upload-progress')
    bar = next(c for c in box.default_slot.children if isinstance(c, ui.linear_progress))
    label = next(c for c in box.default_slot.children if isinstance(c, ui.label))
    values = []
    for _ in range(300):
        values.append(bar.value)
        if label.text == 'Processing…':
            break
        await asyncio.sleep(0.02)
    assert label.text == 'Processing…' and bar.value == 1.0
    assert values == sorted(values) and len(set(values)) >= 3
    gate.set()
    await upload_user.should_see('Chatbot stub', retries=RETRIES)


@pytest.mark.parametrize('outcome', ['success', '500', 'connection', 'exception'])
async def test_ui_u37_timer_always_stops(
    upload_user: User, fake_post: FakePost, monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture, outcome: str,
) -> None:
    if outcome == '500':
        fake_post.respond(make_response(500, url=UPLOAD_URL))
    elif outcome == 'connection':
        fake_post.respond(requests.ConnectionError('refused'))
    elif outcome == 'exception':
        monkeypatch.setattr(page_module(), 'submit_upload', raise_runtime_error)
    await pick_files(upload_user, TXT)
    timer = progress_timer(upload_user)
    bar, label = progress_parts(upload_user)
    await click_upload(upload_user)

    if outcome == 'success':
        await upload_user.should_see('Chatbot stub', retries=RETRIES)
        assert not timer.active
        return

    await wait_for(lambda: error_text(upload_user) != '')
    assert not timer.active
    snapshot = (bar.value, label.text)
    await asyncio.sleep(5 * page_module().PROGRESS_INTERVAL)  # several timer intervals
    assert (bar.value, label.text) == snapshot, 'a timer callback ran after the outcome'
    assert not element(upload_user, 'upload-progress').visible
    caplog.clear()  # the 'exception' case logs an expected ERROR


async def test_ui_u38_worker_thread_never_touches_the_ui(
    upload_user: User, fake_post: FakePost, monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = page_module()
    real_submit = page.submit_upload
    progress_threads: set[int] = set()
    update_threads: set[int] = set()

    def spy_submit(files, token, on_progress=None):
        def spy_progress(sent: int, total: int) -> None:
            progress_threads.add(threading.get_ident())
            on_progress(sent, total)
        return real_submit(files, token, spy_progress)

    outbox = upload_user.client.outbox
    real_enqueue = outbox.enqueue_update

    def spy_enqueue(element_) -> None:
        update_threads.add(threading.get_ident())
        real_enqueue(element_)

    monkeypatch.setattr(page, 'submit_upload', spy_submit)
    monkeypatch.setattr(outbox, 'enqueue_update', spy_enqueue)
    fake_post.chunk_size = 4096
    await pick_files(upload_user, ('big.pdf', make_blob(100_000)))
    await click_upload(upload_user)
    await upload_user.should_see('Chatbot stub', retries=RETRIES)

    main_thread = threading.get_ident()
    assert progress_threads and main_thread not in progress_threads  # progress came from a worker
    assert update_threads.isdisjoint(progress_threads), 'a UI element was updated from the worker thread'


# --- 4.4 success -----------------------------------------------------------------------------

async def test_ui_u39_200_redirects_to_chatbot(upload_user: User, fake_post: FakePost) -> None:
    fake_post.respond(upload_ok(200))
    await pick_files(upload_user, TXT)
    await click_upload(upload_user)
    await upload_user.should_see('Chatbot stub', retries=RETRIES)
    assert len(fake_post.calls) == 1


async def test_ui_u41_u42_state_just_before_navigation(
    upload_user: User, fake_post: FakePost, monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = page_module()
    states = []

    class RecordingState(page._UploadState):  # pylint: disable=protected-access
        def __init__(self, *args, **kwargs) -> None:
            super().__init__(*args, **kwargs)
            states.append(self)

    monkeypatch.setattr(page, '_UploadState', RecordingState)
    await upload_user.open('/upload')  # rebuild the page so it uses the recording state
    snapshots: list[dict] = []

    def fake_navigate(target, *args, **kwargs) -> None:
        bar, label = progress_parts(upload_user)
        button = submit_button(upload_user)
        snapshots.append({
            'target': target, 'enabled': button.enabled, 'loading': 'loading' in button.props,
            'bar': bar.value, 'label': label.text, 'files': list(states[-1].files),
        })

    monkeypatch.setattr(ui.navigate, 'to', fake_navigate)
    await pick_files(upload_user, TXT, PDF)
    gate = fake_post.hold()
    await click_upload(upload_user)
    await fake_post.wait_started()
    gate.set()
    await wait_for(lambda: bool(snapshots))

    snap = snapshots[0]
    assert snap['target'] == '/chatbot'
    assert not snap['enabled'] and snap['loading']  # UI-U41: still busy, nothing can be resubmitted
    assert snap['bar'] == 1.0
    assert snap['files'] == []  # UI-U42: the Base64 data is released

@pytest.mark.parametrize('response', [make_response(201, url=UPLOAD_URL), make_response(204, url=UPLOAD_URL)],
                         ids=['201', '204'])
async def test_ui_u40_other_success_codes(upload_user: User, fake_post: FakePost, response) -> None:
    fake_post.respond(response)
    await pick_files(upload_user, TXT)
    await click_upload(upload_user)
    await upload_user.should_see('Chatbot stub', retries=RETRIES)


async def test_ui_u43_no_toast_on_success(upload_user: User) -> None:
    await pick_files(upload_user, TXT)
    await click_upload(upload_user)
    await upload_user.should_see('Chatbot stub', retries=RETRIES)
    assert upload_user.notify.messages == []


# --- 4.5 errors ------------------------------------------------------------------------------

@pytest.mark.parametrize(('outcome', 'message'), [
    (make_response(500, text='<h1>Internal Server Error</h1>', url=UPLOAD_URL), MSG_SERVER_ERROR),
    (make_response(413, url=UPLOAD_URL), MSG_TOO_LARGE),
    (make_response(400, {'error': 'Virus found in report.pdf'}, url=UPLOAD_URL), MSG_REJECTED),
    (make_response(415, url=UPLOAD_URL), MSG_REJECTED),
    (make_response(422, {'detail': []}, url=UPLOAD_URL), MSG_REJECTED),
    (make_response(403, url=UPLOAD_URL), MSG_FORBIDDEN),
    (make_response(429, url=UPLOAD_URL), MSG_GENERIC_FAILURE),
    (requests.ConnectionError('refused'), MSG_CONNECTION_ERROR),
    (requests.Timeout(), MSG_CONNECTION_ERROR),
], ids=['500', '413', '400', '415', '422', '403', '429', 'connection', 'timeout'])
async def test_ui_u44_u51_errors_keep_files(upload_user: User, fake_post: FakePost, outcome, message: str) -> None:
    fake_post.respond(outcome)
    await pick_files(upload_user, TXT, PDF)
    await click_upload(upload_user)
    await upload_user.should_see(message, retries=RETRIES)
    await upload_user.should_not_see('Chatbot stub')
    await upload_user.should_not_see('Virus found')
    assert row_names(upload_user) == ['notes.txt', 'report.pdf']
    button = submit_button(upload_user)
    assert button.enabled and button.text == 'Upload 2 files' and 'loading' not in button.props
    assert not element(upload_user, 'upload-progress').visible
    assert element(upload_user, 'file-picker').enabled and element(upload_user, 'clear-all').enabled
    assert app.storage.user['access_token'] == TOKEN  # only a 401 logs out


async def test_ui_u50_401_logs_out(upload_user: User, fake_post: FakePost) -> None:
    fake_post.respond(make_response(401, url=UPLOAD_URL))
    await pick_files(upload_user, TXT)
    await click_upload(upload_user)
    await upload_user.should_see('Log in', retries=RETRIES)
    assert not any(k in app.storage.user for k in ('access_token', 'token_type', 'username'))
    assert MSG_SESSION_EXPIRED in upload_user.notify.messages


async def test_ui_u52_unexpected_exception(
    upload_user: User, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    def boom(*args, **kwargs):
        raise RuntimeError('boom')

    # The page module must not be imported at test-module level: NiceGUI's per-test reset re-registers
    # pages only for modules loaded by the simulated app, so look it up at runtime instead.
    monkeypatch.setattr(sys.modules['frontend.pages.upload'], 'submit_upload', boom)
    await pick_files(upload_user, TXT)
    await click_upload(upload_user)
    await upload_user.should_see(MSG_GENERIC_FAILURE, retries=RETRIES)
    await upload_user.should_not_see('boom')
    assert submit_button(upload_user).enabled
    assert not element(upload_user, 'upload-progress').visible

    errors = [r for r in caplog.records if r.levelname == 'ERROR']
    assert [r.getMessage() for r in errors] == ['Unexpected error while uploading files: RuntimeError']
    caplog.clear()  # this ERROR is the expected outcome; the user fixture fails on any leftover ERROR


async def test_ui_u53_u54_error_clears_on_selection_change(upload_user: User, fake_post: FakePost) -> None:
    fake_post.respond(make_response(500, url=UPLOAD_URL), make_response(500, url=UPLOAD_URL))
    await pick_files(upload_user, TXT)
    await click_upload(upload_user)
    await upload_user.should_see(MSG_SERVER_ERROR, retries=RETRIES)
    await pick_files(upload_user, PDF)
    assert error_text(upload_user) == ''

    await click_upload(upload_user)
    await upload_user.should_see(MSG_SERVER_ERROR, retries=RETRIES)
    upload_user.find(marker='clear-all').click()
    await wait_for(lambda: error_text(upload_user) == '')


async def test_ui_u54_error_clears_on_remove(upload_user: User, fake_post: FakePost) -> None:
    fake_post.respond(make_response(500, url=UPLOAD_URL))
    await pick_files(upload_user, TXT, PDF)
    await click_upload(upload_user)
    await upload_user.should_see(MSG_SERVER_ERROR, retries=RETRIES)
    first_remove = next(c for c in rows(upload_user)[0].default_slot.children if isinstance(c, ui.button))
    UserInteraction(upload_user, {first_remove}, None).click()
    await wait_for(lambda: error_text(upload_user) == '')
    assert row_names(upload_user) == ['report.pdf']


async def test_ui_u55_error_hidden_during_retry(upload_user: User, fake_post: FakePost) -> None:
    fake_post.respond(make_response(500, url=UPLOAD_URL))
    await pick_files(upload_user, TXT)
    await click_upload(upload_user)
    await upload_user.should_see(MSG_SERVER_ERROR, retries=RETRIES)

    fake_post.started.clear()
    gate = fake_post.hold()
    await click_upload(upload_user)
    await fake_post.wait_started()
    assert error_text(upload_user) == ''  # the old error is gone while the new attempt is in flight
    gate.set()
    await upload_user.should_see('Chatbot stub', retries=RETRIES)


async def test_ui_u56_error_label_accessibility(upload_user: User, fake_post: FakePost) -> None:
    fake_post.respond(make_response(500, url=UPLOAD_URL))
    await pick_files(upload_user, TXT)
    await click_upload(upload_user)
    await upload_user.should_see(MSG_SERVER_ERROR, retries=RETRIES)
    label = element(upload_user, 'upload-error')
    assert 'text-red-600' in label.classes
    assert label.props['role'] == 'alert' and label.props['aria-live'] == 'polite'


async def test_ui_u57_retry_after_failure(upload_user: User, fake_post: FakePost) -> None:
    fake_post.respond(make_response(500, url=UPLOAD_URL))
    await pick_files(upload_user, TXT)
    await click_upload(upload_user)
    await upload_user.should_see(MSG_SERVER_ERROR, retries=RETRIES)
    await click_upload(upload_user)
    await upload_user.should_see('Chatbot stub', retries=RETRIES)
    assert len(fake_post.bodies) == 2 and fake_post.bodies[0] == fake_post.bodies[1]
