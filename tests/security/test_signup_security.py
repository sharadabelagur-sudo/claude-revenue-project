"""SEC-01..SEC-15: password handling, safe error output, XSS, double submit, event loop."""

import asyncio
import logging
import re
from pathlib import Path

import pytest
import requests
from nicegui import ui
from nicegui.testing import User

from frontend.services.signup_api import (
    MSG_CONNECTION_ERROR,
    MSG_INVALID_INPUT,
    MSG_SERVER_ERROR,
    submit_signup,
)
from tests.conftest import PASSWORD, SIGNUP_URL, FakePost, element, fill, make_response

RETRIES = 30
FRONTEND_DIR = Path(__file__).resolve().parents[2] / 'frontend'

FLOWS = {
    'success': make_response(201, {'id': '1'}),
    '4xx': make_response(400, {'message': f'Invalid password {PASSWORD}'}),
    '409': make_response(409, {'message': 'Username already exists'}),
    '5xx': make_response(500, text=f'Traceback ... password={PASSWORD}'),
    'connection': requests.ConnectionError('http://internal-host:8000 refused'),
    'timeout': requests.Timeout('read timed out'),
}


def visible_error_text(user: User) -> str:
    return element(user, 'signup-error').text


def all_log_text(caplog: pytest.LogCaptureFixture) -> str:
    return '\n'.join(f'{r.getMessage()} {r.args!r} {r.exc_text or ""}' for r in caplog.records)


@pytest.mark.parametrize('flow', list(FLOWS))
async def test_sec_01_02_password_never_in_logs_notifications_or_ui(
    signup_user: User, fake_post: FakePost, caplog: pytest.LogCaptureFixture, flow: str,
) -> None:
    caplog.set_level(logging.DEBUG)
    fake_post.respond(FLOWS[flow])
    fill(signup_user)
    signup_user.find(marker='signup-submit').click()
    if flow == 'success':
        await signup_user.should_see('Upload stub', retries=RETRIES)
    else:
        await signup_user.should_see(marker='signup-error', retries=RETRIES)
        assert PASSWORD not in visible_error_text(signup_user)
    assert PASSWORD not in all_log_text(caplog)
    assert all(PASSWORD not in message for message in signup_user.notify.messages)


def test_sec_03_server_message_echoing_password_is_replaced(fake_post: FakePost) -> None:
    fake_post.respond(make_response(400, {'message': f'Invalid password {PASSWORD}'}))
    result = submit_signup('alice', PASSWORD)
    assert result.error == MSG_INVALID_INPUT
    assert PASSWORD not in result.error


def test_sec_04_password_only_in_json_body(fake_post: FakePost) -> None:
    submit_signup('alice', PASSWORD)
    url, kwargs = fake_post.calls[0]
    assert url == SIGNUP_URL
    assert PASSWORD not in url
    assert 'params' not in kwargs and 'data' not in kwargs
    assert kwargs['json']['password'] == PASSWORD


async def test_sec_05_password_masked_by_default(signup_user: User) -> None:
    assert element(signup_user, 'password').props['type'] == 'password'


async def test_sec_06_autocomplete_hints(signup_user: User) -> None:
    assert element(signup_user, 'username').props.get('autocomplete') == 'username'
    assert element(signup_user, 'password').props.get('autocomplete') == 'new-password'


async def test_sec_07_connection_error_hides_exception_text(signup_user: User, fake_post: FakePost) -> None:
    fake_post.respond(requests.ConnectionError('http://internal-host:8000 refused'))
    fill(signup_user)
    signup_user.find(marker='signup-submit').click()
    await signup_user.should_see(MSG_CONNECTION_ERROR, retries=RETRIES)
    await signup_user.should_not_see('internal-host')
    assert visible_error_text(signup_user) == MSG_CONNECTION_ERROR


async def test_sec_08_stack_trace_not_displayed(signup_user: User, fake_post: FakePost) -> None:
    fake_post.respond(make_response(500, {'message': 'Traceback (most recent call last): File "x.py"'}))
    fill(signup_user)
    signup_user.find(marker='signup-submit').click()
    await signup_user.should_see(MSG_SERVER_ERROR, retries=RETRIES)
    await signup_user.should_not_see('Traceback')


async def test_sec_09_script_in_server_message_rendered_as_text(signup_user: User, fake_post: FakePost) -> None:
    payload = '<script>alert(1)</script>'
    fake_post.respond(make_response(400, {'message': payload}))
    fill(signup_user)
    signup_user.find(marker='signup-submit').click()
    await signup_user.should_see(marker='signup-error', retries=RETRIES)
    error = element(signup_user, 'signup-error')
    assert type(error) is ui.label  # a plain label is rendered as text, never as HTML
    assert error.text == payload
    await signup_user.should_not_see(kind=ui.html)


async def test_sec_10_markup_in_username_not_interpreted(signup_user: User, fake_post: FakePost) -> None:
    fake_post.respond(make_response(409, text='conflict'))
    fill(signup_user, username='<img src=x onerror=alert(1)>')
    signup_user.find(marker='signup-submit').click()
    await signup_user.should_see(marker='signup-error', retries=RETRIES)
    await signup_user.should_not_see(kind=ui.html)
    await signup_user.should_not_see(kind=ui.image)


async def test_sec_11_rapid_clicks_post_once(signup_user: User, fake_post: FakePost) -> None:
    gate = fake_post.hold()
    fill(signup_user)
    for _ in range(5):
        signup_user.find(marker='signup-submit').click()
    await fake_post.wait_started()
    for _ in range(5):  # and again while the request is in flight
        signup_user.find(marker='signup-submit').click()
        signup_user.find(marker='password').trigger('keydown.enter')
    await asyncio.sleep(0.1)
    gate.set()
    await signup_user.should_see('Upload stub', retries=RETRIES)
    assert len(fake_post.calls) == 1


async def test_sec_12_timeout_recovers(signup_user: User, fake_post: FakePost) -> None:
    fake_post.respond(requests.Timeout('read timed out'))
    fill(signup_user)
    signup_user.find(marker='signup-submit').click()
    await signup_user.should_see(MSG_CONNECTION_ERROR, retries=RETRIES)
    assert element(signup_user, 'signup-submit').enabled
    assert element(signup_user, 'username').enabled


def test_sec_13_no_hard_coded_backend_url() -> None:
    offenders = []
    for path in FRONTEND_DIR.rglob('*.py'):
        text = path.read_text(encoding='utf-8')
        if re.search(r'localhost:8000|https?://', text):
            offenders.append(str(path))
    assert offenders == []


def test_sec_14_failed_signup_logs_only_status_and_username(
    fake_post: FakePost, caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG, logger='frontend')
    fake_post.respond(make_response(409, {'message': 'taken'}))
    submit_signup('alice', PASSWORD)
    records = [r for r in caplog.records if r.name.startswith('frontend')]
    assert [r.getMessage() for r in records] == ["Signup failed: status=409 username='alice'"]
    assert PASSWORD not in all_log_text(caplog)
    assert 'json' not in all_log_text(caplog)


async def test_sec_15_event_loop_not_blocked(signup_user: User, fake_post: FakePost) -> None:
    gate = fake_post.hold()
    fill(signup_user)
    signup_user.find(marker='signup-submit').click()
    await fake_post.wait_started()

    response = await asyncio.wait_for(signup_user.http_client.get('/signup'), timeout=3)
    still_in_flight = fake_post.in_flight  # the signup POST has not finished yet

    gate.set()
    assert response.status_code == 200
    assert still_in_flight, 'the second request was only served after the blocking POST finished'
    await signup_user.should_see('Upload stub', retries=RETRIES)
