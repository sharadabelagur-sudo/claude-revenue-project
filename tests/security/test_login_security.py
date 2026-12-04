"""SEC-L01..SEC-L22: credential and token handling, enumeration, XSS, double submit, isolation."""

import asyncio
import logging
import re
from pathlib import Path

import pytest
import requests
from nicegui import app, ui
from nicegui.testing import User

from frontend.services.login_api import MSG_CONNECTION_ERROR, MSG_INVALID_CREDENTIALS, submit_login
from tests.conftest import LOGIN_URL, PASSWORD, TOKEN, FakePost, element, fill, login_ok, make_response

RETRIES = 30
ROOT = Path(__file__).resolve().parents[2]
LOGIN_FILES = [ROOT / 'frontend' / 'pages' / 'login.py', ROOT / 'frontend' / 'services' / 'login_api.py']

FLOWS = {
    'success': login_ok(),
    '401': make_response(401, {'detail': f'Wrong password {PASSWORD}'}, url=LOGIN_URL),
    '422': make_response(422, {'detail': [{'msg': 'field required'}]}, url=LOGIN_URL),
    '500': make_response(500, text=f'Traceback ... password={PASSWORD} token={TOKEN}', url=LOGIN_URL),
    'connection': requests.ConnectionError("HTTPConnectionPool(host='internal-db', port=8000)"),
    'timeout': requests.Timeout('read timed out'),
}


def all_log_text(caplog: pytest.LogCaptureFixture) -> str:
    return '\n'.join(f'{r.getMessage()} {r.args!r} {r.exc_text or ""}' for r in caplog.records)


def page_text(user: User) -> str:
    """Every text, value and prop of every element currently on the page."""
    parts = []
    for el in user.find(kind=ui.element).elements:
        parts.append(str(getattr(el, 'text', '')))
        parts.append(repr(el.props))
    return '\n'.join(parts)


@pytest.mark.parametrize('flow', list(FLOWS))
async def test_sec_l01_l03_secrets_never_logged_or_shown(
    login_user: User, fake_post: FakePost, caplog: pytest.LogCaptureFixture, flow: str,
) -> None:
    caplog.set_level(logging.DEBUG)
    fake_post.respond(FLOWS[flow])
    fill(login_user)
    login_user.find(marker='login-submit').click()
    if flow == 'success':
        await login_user.should_see('Upload stub', retries=RETRIES)
    else:
        await login_user.should_see(marker='login-error', retries=RETRIES)
        text = page_text(login_user)
        assert TOKEN not in text
        assert 'internal-db' not in text
        if flow != 'connection' and flow != 'timeout' and flow != '500':
            assert PASSWORD not in text  # cleared after invalid credentials
    logs = all_log_text(caplog)
    assert PASSWORD not in logs
    assert TOKEN not in logs
    assert 'internal-db' not in logs  # SEC-L12: exception logged by type name only
    assert all(PASSWORD not in m and TOKEN not in m for m in login_user.notify.messages)


def test_sec_l04_server_message_echoing_password_not_shown(fake_post: FakePost) -> None:
    fake_post.respond(make_response(401, {'message': f'Wrong password {PASSWORD} for alice'}, url=LOGIN_URL))
    assert submit_login('alice', PASSWORD).error == MSG_INVALID_CREDENTIALS


@pytest.mark.parametrize(('first', 'second'), [
    (make_response(401, {'detail': 'User not found'}, url=LOGIN_URL),
     make_response(401, {'detail': 'Wrong password'}, url=LOGIN_URL)),
    (make_response(404, {'detail': 'User not found'}, url=LOGIN_URL),
     make_response(401, {'detail': 'Wrong password'}, url=LOGIN_URL)),
], ids=['401-vs-401', '404-vs-401'])
async def test_sec_l05_no_user_enumeration(
    login_user: User, fake_post: FakePost, first: requests.Response, second: requests.Response,
) -> None:
    states = []
    fill(login_user)
    for response in (first, second):
        fake_post.respond(response)
        if not element(login_user, 'password').value:  # cleared by the previous 401: re-enter it
            login_user.find(marker='password').type(PASSWORD)
        login_user.find(marker='login-submit').click()
        await login_user.should_see(MSG_INVALID_CREDENTIALS, retries=RETRIES)
        states.append((
            element(login_user, 'login-error').text,
            element(login_user, 'username').value,
            element(login_user, 'password').value,
            element(login_user, 'login-submit').enabled,
        ))
    assert states[0] == states[1]


def test_sec_l06_credentials_only_in_json_body(fake_post: FakePost) -> None:
    submit_login('alice', PASSWORD)
    url, kwargs = fake_post.calls[0]
    assert url == LOGIN_URL and '?' not in url
    assert set(kwargs) == {'json', 'timeout'}
    assert kwargs['json']['password'] == PASSWORD


async def test_sec_l07_token_not_sent_to_browser(login_user: User) -> None:
    fill(login_user)
    login_user.find(marker='login-submit').click()
    await login_user.should_see('Upload stub', retries=RETRIES)
    assert app.storage.user['access_token'] == TOKEN  # kept server-side ...
    assert TOKEN not in page_text(login_user)          # ... and never rendered
    response = await login_user.http_client.get('/upload')
    assert TOKEN not in response.text                  # nor in the HTML a browser would receive


def test_sec_l08_browser_storage_only_through_session_helper() -> None:
    # Spec 04 FR-6: the only browser storage is sessionStorage, written by session.store_browser_token.
    for path in LOGIN_FILES:
        text = path.read_text(encoding='utf-8')
        assert not re.search(r'localStorage|sessionStorage|storage\.browser|run_javascript', text), path
    helpers = (ROOT / 'frontend' / 'services' / 'session.py').read_text(encoding='utf-8')
    assert not re.search(r'localStorage|storage\.browser', helpers)
    assert 'json.dumps(access_token)' in helpers  # the token is an escaped JS literal, never raw-interpolated


def test_sec_l11_success_log_has_username_not_token(fake_post: FakePost, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger='frontend')
    fake_post.respond(login_ok())
    submit_login('alice', PASSWORD)
    records = [r for r in caplog.records if r.name.startswith('frontend')]
    assert [(r.levelname, r.getMessage()) for r in records] == [('INFO', "Login succeeded: status=200 username='alice'")]


def test_sec_l10_failure_log_has_status_and_username_only(fake_post: FakePost, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger='frontend')
    fake_post.respond(make_response(401, {'detail': 'nope'}, url=LOGIN_URL))
    submit_login('  alice ', PASSWORD)
    records = [r for r in caplog.records if r.name.startswith('frontend')]
    assert [(r.levelname, r.getMessage()) for r in records] == [('WARNING', "Login failed: status=401 username='alice'")]
    assert 'json' not in all_log_text(caplog)


async def test_sec_l14_markup_in_username_not_interpreted(login_user: User, fake_post: FakePost) -> None:
    fake_post.respond(make_response(401, url=LOGIN_URL))
    fill(login_user, username='<img src=x onerror=alert(1)>')
    login_user.find(marker='login-submit').click()
    await login_user.should_see(MSG_INVALID_CREDENTIALS, retries=RETRIES)
    assert type(element(login_user, 'login-error')) is ui.label
    await login_user.should_not_see(kind=ui.html)
    await login_user.should_not_see(kind=ui.image)


def test_sec_l15_no_html_rendering_in_login_page() -> None:
    assert not re.search(r'ui\.(html|markdown)\(', LOGIN_FILES[0].read_text(encoding='utf-8'))


async def test_sec_l16_rapid_clicks_and_enter_post_once(login_user: User, fake_post: FakePost) -> None:
    gate = fake_post.hold()
    fill(login_user)
    for _ in range(5):
        login_user.find(marker='login-submit').click()
    await fake_post.wait_started()
    for _ in range(5):
        login_user.find(marker='login-submit').click()
        login_user.find(marker='password').trigger('keydown.enter')
    await asyncio.sleep(0.1)
    gate.set()
    await login_user.should_see('Upload stub', retries=RETRIES)
    assert len(fake_post.calls) == 1


async def test_sec_l17_guard_survives_tampered_button(login_user: User, fake_post: FakePost) -> None:
    gate = fake_post.hold()
    fill(login_user)
    login_user.find(marker='login-submit').click()
    await fake_post.wait_started()
    button = element(login_user, 'login-submit')
    button.enable()  # simulate a client that re-enables the button
    button.props(remove='loading')
    login_user.find(marker='login-submit').click()
    await asyncio.sleep(0.1)
    gate.set()
    await login_user.should_see('Upload stub', retries=RETRIES)
    assert len(fake_post.calls) == 1


def test_sec_l18_l19_no_hard_coded_urls_or_secrets() -> None:
    for path in LOGIN_FILES:
        assert not re.search(r'localhost|127\.0\.0\.1|https?://', path.read_text(encoding='utf-8')), path
    main = (ROOT / 'frontend' / 'main.py').read_text(encoding='utf-8')
    assert re.search(r"storage_secret=config\.require_storage_secret\(config\.STORAGE_SECRET\)", main)
    assert not re.search(r"storage_secret\s*=\s*['\"]", main)


async def test_sec_l20_password_masked_and_empty_on_load(login_user: User) -> None:
    password = element(login_user, 'password')
    assert password.props['type'] == 'password'
    assert password.value == ''


async def test_sec_l21_session_isolation(login_user: User, create_user) -> None:  # noqa: ANN001
    fill(login_user)
    login_user.find(marker='login-submit').click()
    await login_user.should_see('Upload stub', retries=RETRIES)

    other: User = create_user()
    await other.open('/login')
    assert 'access_token' not in app.storage.user


async def test_connection_error_hides_internal_host(login_user: User, fake_post: FakePost) -> None:
    fake_post.respond(requests.ConnectionError("HTTPConnectionPool(host='internal-db', port=8000)"))
    fill(login_user)
    login_user.find(marker='login-submit').click()
    await login_user.should_see(MSG_CONNECTION_ERROR, retries=RETRIES)
    await login_user.should_not_see('internal-db')
