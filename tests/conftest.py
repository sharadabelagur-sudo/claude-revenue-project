"""Shared fixtures for the signup and login test suites (test specs 01 and 02, §2.3)."""

import asyncio
import json
import os
import re
import threading
import time
from typing import Any

# Must be set before any ``frontend`` module is imported: config is read at import time.
os.environ['API_URL'] = 'http://test-backend:8000'
os.environ['REQUEST_TIMEOUT'] = '10'
os.environ['STORAGE_SECRET'] = 'test-storage-secret'  # app.storage.user (login spec FR-6.2)
# Backend JWT settings (signup API spec 03 FR-4.10). Forced, so a developer's .env can't leak in.
os.environ['JWT_SECRET'] = 'test-jwt-secret-not-for-production'
os.environ['JWT_ALGORITHM'] = 'HS256'
os.environ['JWT_EXPIRES_IN'] = '3600'
# Chunking spec 07 FR-11.1: a developer's real OpenAI key must never be used by the test suite.
os.environ['OPENAI_API_KEY'] = 'test-openai-key-not-real'
os.environ['OPENAI_EMBEDDINGS_MODEL'] = 'text-embedding-3-small'

import pytest  # noqa: E402
import requests  # noqa: E402
from nicegui import ui  # noqa: E402
from nicegui.testing import User  # noqa: E402

pytest_plugins = ['nicegui.testing.user_plugin']

PASSWORD = 'S3cr3t-P@ss!'
TEST_API_URL = 'http://test-backend:8000'
SIGNUP_URL = f'{TEST_API_URL}/api/signup'
LOGIN_URL = f'{TEST_API_URL}/api/login'
UPLOAD_URL = f'{TEST_API_URL}/api/upload'
TOKEN = 'TEST.JWT.t0k3n-SENTINEL'
DOC_SENTINEL = 'CONFIDENTIAL-DOC-SENTINEL-7f3a'  # planted in every sample upload file (test spec 05)

_NO_BODY = object()


def make_response(
    status: int, body: Any = _NO_BODY, *, text: str | None = None, url: str = SIGNUP_URL,
) -> requests.Response:
    """Build a real ``requests.Response`` with a JSON body, a raw text body or no body."""
    response = requests.Response()
    response.status_code = status
    response.encoding = 'utf-8'
    response.url = url
    if text is not None:
        response._content = text.encode()
        response.headers['Content-Type'] = 'text/html'
    elif body is _NO_BODY:
        response._content = b''
    else:
        response._content = json.dumps(body).encode()
        response.headers['Content-Type'] = 'application/json'
    return response


class FakePost:
    """Stand-in for ``requests.post``: records calls, returns queued outcomes, can be held open."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.outcomes: list[requests.Response | BaseException] = []
        self.default: requests.Response | BaseException = make_response(201, {'id': '1'})
        self.gate: threading.Event | None = None
        self.started = threading.Event()
        self.in_flight = False
        self.bodies: list[bytes] = []  # streamed ``data=`` bodies, read to the end like http.client does
        self.chunk_size = 8192
        self.chunk_delay = 0.0  # seconds per chunk, so UI tests can watch upload progress move

    def respond(self, *outcomes: requests.Response | BaseException) -> 'FakePost':
        self.outcomes.extend(outcomes)
        return self

    def hold(self) -> threading.Event:
        """Make the next calls block until the returned event is set (max 5 s)."""
        self.gate = threading.Event()
        return self.gate

    def __call__(self, url: str, **kwargs: Any) -> requests.Response:
        self.calls.append((url, kwargs))
        self.started.set()
        body = kwargs.get('data')
        if hasattr(body, 'read'):
            chunks = []
            while chunk := body.read(self.chunk_size):
                chunks.append(chunk)
                if self.chunk_delay:
                    time.sleep(self.chunk_delay)
            self.bodies.append(b''.join(chunks))
        if self.gate is not None:
            self.in_flight = True
            self.gate.wait(timeout=5)
            self.in_flight = False
        outcome = self.outcomes.pop(0) if self.outcomes else self.default
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    async def wait_started(self, timeout: float = 2.0) -> None:
        for _ in range(int(timeout / 0.01)):
            if self.started.is_set():
                return
            await asyncio.sleep(0.01)
        raise AssertionError('requests.post was never called')


@pytest.fixture(autouse=True)
def _no_real_openai(monkeypatch: pytest.MonkeyPatch) -> None:
    """Chunking spec 07 FR-11.2: no test may reach OpenAI. Tests that need a client patch their own."""
    from src.utils import embeddings

    def blocked(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError('a test tried to create a real OpenAI client; use tests.chunking_fakes')

    monkeypatch.setattr(embeddings.openai, 'OpenAI', blocked)


@pytest.fixture
def fake_post(monkeypatch: pytest.MonkeyPatch) -> FakePost:
    """Patch ``requests.post`` as looked up by ``frontend.services.signup_api`` (``requests.post``).

    The ``requests`` module object is patched directly instead of via a dotted string, because
    NiceGUI's per-test reset unloads the ``frontend`` package, which breaks dotted-path lookup.
    """
    fake = FakePost()
    monkeypatch.setattr(requests, 'post', fake)
    yield fake
    if fake.gate is not None:
        fake.gate.set()  # never leave a worker thread hanging


@pytest.fixture
async def signup_user(user: User, fake_post: FakePost) -> User:
    """A simulated user on a fresh app with a stub ``/upload`` page; ``requests.post`` is faked."""

    @ui.page('/upload')
    def upload_stub() -> None:
        ui.label('Upload stub')

    await user.open('/signup')
    return user


def login_ok(token: str | None = TOKEN) -> requests.Response:
    """A successful login response, with the standard token body unless ``token`` is None."""
    body = {'access_token': token, 'token_type': 'bearer'} if token is not None else {}
    return make_response(200, body, url=LOGIN_URL)


@pytest.fixture
def browser_js() -> list[str]:
    """JavaScript the simulated browser ran for ``sessionStorage`` writes (spec 04 FR-6)."""
    return []


@pytest.fixture
async def login_user(user: User, fake_post: FakePost, browser_js: list[str]) -> User:
    """A simulated user on ``/login`` with a stub ``/upload`` page; ``requests.post`` succeeds by default.

    The simulated browser answers ``sessionStorage`` writes at once and records them in ``browser_js``.
    """

    @ui.page('/upload')
    def upload_stub() -> None:
        ui.label('Upload stub')

    def answer_storage_write(match: re.Match) -> bool:
        browser_js.append(match.string)
        return True

    user.javascript_rules[re.compile(r'.*sessionStorage\.setItem', re.S)] = answer_storage_write
    fake_post.default = login_ok()
    await user.open('/login')
    return user


def element(user: User, marker: str) -> Any:
    """Return the single element carrying ``marker``."""
    elements = user.find(marker=marker).elements
    assert len(elements) == 1, f'expected exactly one element marked {marker!r}, got {len(elements)}'
    return next(iter(elements))


def upload_ok(status: int = 200) -> requests.Response:
    """A successful upload response (upload spec §2.1)."""
    return make_response(status, {'success': True, 'message': 'uploaded', 'files': []}, url=UPLOAD_URL)


def _xlsx_bytes() -> bytes:
    import io
    import zipfile
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        archive.writestr('[Content_Types].xml', '<Types/>')
        archive.writestr('xl/worksheets/sheet1.xml', f'<sheetData><c>{DOC_SENTINEL}</c></sheetData>')
    return buffer.getvalue()


# Realistic binary content so Base64 round-trips mean something; every file carries DOC_SENTINEL.
SAMPLE_FILES: dict[str, tuple[str, bytes]] = {
    'txt': ('notes.txt', f'{DOC_SENTINEL}\ncafé – 用户\n'.encode()),
    'pdf': ('report.pdf', b'%PDF-1.4\n' + DOC_SENTINEL.encode() + bytes(range(256)) + b'\n%%EOF\n'),
    'xls': ('legacy.xls', bytes.fromhex('D0CF11E0A1B11AE1') + b'\x00' * 64 + DOC_SENTINEL.encode()),
    'xlsx': ('sheet.xlsx', _xlsx_bytes()),
}


def make_blob(size: int, seed: int = 0) -> bytes:
    """Deterministic pseudo-random bytes of any size (test spec 05 §2.3)."""
    import random
    return random.Random(seed).randbytes(size)


@pytest.fixture
async def upload_user(user: User, fake_post: FakePost) -> User:
    """A logged-in simulated user on ``/upload`` with a stub ``/chatbot`` page; uploads succeed by default."""
    from nicegui import app

    @ui.page('/chatbot')
    def chatbot_stub() -> None:
        ui.label('Chatbot stub')

    await user.open('/login')  # any page, so the browser has a storage cookie
    app.storage.user.update({'access_token': TOKEN, 'token_type': 'bearer', 'username': 'alice'})
    fake_post.default = upload_ok()
    await user.open('/upload')
    return user


async def pick_files(user: User, *files: tuple[str, bytes], content_type: str = 'application/octet-stream') -> None:
    """Simulate one multi-file selection in the picker (NiceGUI 4 ``Upload.handle_uploads``)."""
    from nicegui.elements.upload_files import SmallFileUpload
    picker = element(user, 'file-picker')
    before = asyncio.all_tasks()
    with user:
        await picker.handle_uploads([SmallFileUpload(name, content_type, data) for name, data in files])
    # The async selection handler runs as a background task: wait for the tasks this call created.
    created = asyncio.all_tasks() - before - {asyncio.current_task()}
    if created:
        await asyncio.wait(created, timeout=10)


def fill(user: User, username: str = 'alice', password: str = PASSWORD) -> None:
    if username:
        user.find(marker='username').type(username)
    if password:
        user.find(marker='password').type(password)
