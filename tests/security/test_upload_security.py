"""Test spec 05 §6: security of the upload page (data leakage, token handling, injection)."""

import asyncio
import base64
import json
import logging
import re
from pathlib import Path

import pytest
import requests
from nicegui import app, ui
from nicegui.testing import User

from frontend.services.upload_api import submit_upload
from frontend.services.upload_files import encode_file
from tests.conftest import DOC_SENTINEL, SAMPLE_FILES, TOKEN, UPLOAD_URL, FakePost, make_response, pick_files

RETRIES = 50
ROOT = Path(__file__).resolve().parents[2]
UPLOAD_SOURCES = [
    ROOT / 'frontend' / 'pages' / 'upload.py',
    ROOT / 'frontend' / 'services' / 'upload_api.py',
    ROOT / 'frontend' / 'services' / 'upload_files.py',
]
TXT, PDF = SAMPLE_FILES['txt'], SAMPLE_FILES['pdf']
SECRETS = [TOKEN, DOC_SENTINEL] + [base64.b64encode(data).decode()[:64] for _, data in (TXT, PDF)]

OUTCOMES = {
    'success': make_response(200, {'success': True}, url=UPLOAD_URL),
    '400-echo': make_response(400, {'error': f'bad file {DOC_SENTINEL}'}, url=UPLOAD_URL),
    '401': make_response(401, url=UPLOAD_URL),
    '413': make_response(413, url=UPLOAD_URL),
    '500-traceback': make_response(500, text='Traceback (most recent call last):\n  File "x.py"', url=UPLOAD_URL),
    'connection': requests.ConnectionError("HTTPConnectionPool(host='internal-files', port=8000)"),
    'timeout': requests.Timeout(),
}


def page_dump(user: User) -> str:
    """Text and props of every element on the page, hidden ones included."""
    return '\n'.join(
        f'{getattr(e, "text", "")} {e.props!r}' for e in user.client.elements.values()
    )


# --- 6.1 data leakage ------------------------------------------------------------------------

@pytest.mark.parametrize('outcome', list(OUTCOMES), ids=list(OUTCOMES))
async def test_sec_u01_u03_no_secrets_in_logs_or_page(
    upload_user: User, fake_post: FakePost, caplog: pytest.LogCaptureFixture, outcome: str,
) -> None:
    caplog.set_level(logging.DEBUG)
    fake_post.respond(OUTCOMES[outcome])
    await pick_files(upload_user, TXT, PDF)
    dump_before_result = page_dump(upload_user)
    upload_user.find(marker='upload-submit').click()
    await fake_post.wait_started()
    await asyncio.sleep(0.3)  # let the page process the result

    logs = '\n'.join(
        f'{r.getMessage()} {r.exc_text or ""}' for r in caplog.records
    )
    for secret in SECRETS:
        assert secret not in logs, f'{secret[:12]}… leaked into logs'
        assert secret not in dump_before_result, f'{secret[:12]}… rendered on the page'
        if upload_user.client is not None:
            assert secret not in page_dump(upload_user)
    for text in upload_user.notify.messages:
        assert all(secret not in text for secret in SECRETS)
    assert 'internal-files' not in logs and 'Traceback' not in page_dump(upload_user)


async def test_sec_u04_only_auth_keys_in_storage(upload_user: User, fake_post: FakePost) -> None:
    fake_post.respond(make_response(500, url=UPLOAD_URL))
    await pick_files(upload_user, TXT, PDF)
    upload_user.find(marker='upload-submit').click()
    await upload_user.should_see('Something went wrong', retries=RETRIES)
    assert set(app.storage.user) <= {'access_token', 'token_type', 'username'}
    for store in (app.storage.user, app.storage.general):
        dumped = json.dumps(dict(store), default=str)
        assert DOC_SENTINEL not in dumped and SECRETS[2] not in dumped


def test_sec_u05_no_storage_writes_in_upload_code() -> None:
    for path in UPLOAD_SOURCES:
        source = path.read_text(encoding='utf-8')
        assert 'localStorage' not in source and 'sessionStorage' not in source
        assert 'app.storage.general' not in source and 'app.storage.browser' not in source
        writes = re.findall(r'app\.storage\.user\[[^\]]+\]\s*=|app\.storage\.user\.update', source)
        assert writes == [], f'{path.name} writes to app.storage.user'


def test_sec_u07_u08_log_records_carry_summary_only(fake_post: FakePost, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    fake_post.respond(make_response(200, url=UPLOAD_URL), make_response(500, text='secret body', url=UPLOAD_URL))
    selected = [encode_file(*TXT), encode_file(*PDF)]
    submit_upload(selected, TOKEN)
    submit_upload(selected, TOKEN)
    upload_records = [r for r in caplog.records if r.name == 'frontend.services.upload_api']
    assert [r.levelname for r in upload_records] == ['INFO', 'WARNING']
    for record in upload_records:
        message = record.getMessage()
        assert 'files=2' in message and '.pdf,.txt' in message
        assert DOC_SENTINEL not in message and TOKEN not in message and 'secret body' not in message


def test_sec_u11_reprs_hide_content() -> None:
    selected = [encode_file(*TXT), encode_file(*PDF)]
    for text in (repr(selected), str(selected[0]), f'{selected[1]}'):
        assert DOC_SENTINEL not in text
        assert all(item.content[:32] not in text for item in selected)


# --- 6.2 token handling and access control ---------------------------------------------------

def test_sec_u13_token_only_in_header(fake_post: FakePost) -> None:
    fake_post.respond(make_response(200, url=UPLOAD_URL))
    submit_upload([encode_file(*TXT)], TOKEN)
    url, kwargs = fake_post.calls[0]
    assert '?' not in url and 'params' not in kwargs
    assert kwargs['headers']['Authorization'] == f'Bearer {TOKEN}'
    assert TOKEN.encode() not in fake_post.bodies[0]


async def test_sec_u14_u15_no_upload_ui_without_session(user: User) -> None:
    response = await user.http_client.get(f'/upload?access_token={TOKEN}', follow_redirects=False)
    assert response.status_code in (302, 303, 307) and response.headers['location'] == '/login'


async def test_sec_u16_401_clears_session_and_guard_applies(upload_user: User, fake_post: FakePost) -> None:
    fake_post.respond(make_response(401, url=UPLOAD_URL))
    await pick_files(upload_user, TXT)
    upload_user.find(marker='upload-submit').click()
    await upload_user.should_see('Log in', retries=RETRIES)
    response = await upload_user.http_client.get('/upload', follow_redirects=False)
    assert response.status_code in (302, 303, 307)


async def test_sec_u20_token_read_at_click_time(upload_user: User, fake_post: FakePost) -> None:
    await pick_files(upload_user, TXT)
    app.storage.user['access_token'] = 'NEWER.TOKEN'
    upload_user.find(marker='upload-submit').click()
    await upload_user.should_see('Chatbot stub', retries=RETRIES)
    assert fake_post.calls[0][1]['headers']['Authorization'] == 'Bearer NEWER.TOKEN'


async def test_sec_u28_stored_token_type_never_reaches_header(upload_user: User, fake_post: FakePost) -> None:
    app.storage.user['token_type'] = 'Bearer\r\nX-Evil: 1'
    await pick_files(upload_user, TXT)
    upload_user.find(marker='upload-submit').click()
    await upload_user.should_see('Chatbot stub', retries=RETRIES)
    headers = fake_post.calls[0][1]['headers']
    assert headers['Authorization'] == f'Bearer {TOKEN}' and 'X-Evil' not in json.dumps(headers)


# --- 6.3 input handling and injection --------------------------------------------------------

@pytest.mark.parametrize('name', ['<img src=x onerror=alert(1)>.pdf', '<script>alert(1)</script>.txt'])
async def test_sec_u21_file_names_render_as_text(upload_user: User, name: str) -> None:
    await pick_files(upload_user, (name, b'%PDF data'))
    await upload_user.should_see(name)
    assert not _any(upload_user, ui.html)
    labels = [e for e in upload_user.client.elements.values() if isinstance(e, ui.label) and e.text == name]
    assert labels, 'file name must be rendered by an escaping ui.label'


async def test_sec_u22_rejected_name_renders_as_text(upload_user: User) -> None:
    name = '"><b>x</b>.docx'
    await pick_files(upload_user, (name, b'PK'))
    await upload_user.should_see(f'"{name}" is not a supported file type')


def test_sec_u23_no_html_rendering() -> None:
    source = UPLOAD_SOURCES[0].read_text(encoding='utf-8')
    assert 'ui.html' not in source and 'ui.markdown' not in source


@pytest.mark.parametrize('content_type', ['application/octet-stream', 'application/pdf'])
async def test_sec_u24_u25_extension_decides(upload_user: User, fake_post: FakePost, content_type: str) -> None:
    await pick_files(upload_user, ('evil.exe', b'MZ\x90\x00'), content_type=content_type)
    await upload_user.should_see('"evil.exe" is not a supported file type')
    assert not [e for e in upload_user.client.elements.values() if 'file-row' in e._markers]
    assert fake_post.calls == []


async def test_sec_u29_double_submit(upload_user: User, fake_post: FakePost) -> None:
    await pick_files(upload_user, TXT)
    gate = fake_post.hold()
    for _ in range(5):
        upload_user.find(marker='upload-submit').click()
    await fake_post.wait_started()
    gate.set()
    await upload_user.should_see('Chatbot stub', retries=RETRIES)
    assert len(fake_post.calls) == 1


async def test_sec_u30_list_cannot_change_mid_upload(upload_user: User, fake_post: FakePost) -> None:
    await pick_files(upload_user, TXT, PDF)
    gate = fake_post.hold()
    upload_user.find(marker='upload-submit').click()
    await fake_post.wait_started()
    for marker in ('file-remove', 'clear-all'):  # tampered client: force-enable and click
        for el in [e for e in upload_user.client.elements.values() if marker in e._markers]:
            el.enable()
    upload_user.find(marker='clear-all').click()
    await pick_files(upload_user, ('late.txt', b'late'))
    gate.set()
    await upload_user.should_see('Chatbot stub', retries=RETRIES)
    sent = [f['filename'] for f in json.loads(fake_post.bodies[0])['files']]
    assert sent == ['notes.txt', 'report.pdf']


def test_sec_u31_no_hard_coded_urls() -> None:
    for path in UPLOAD_SOURCES:
        source = path.read_text(encoding='utf-8')
        for literal in ('localhost', '127.0.0.1', 'http://'):
            assert literal not in source, f'{literal} in {path.name}'


def _any(user: User, kind: type) -> bool:
    return any(isinstance(e, kind) for e in user.client.elements.values())
