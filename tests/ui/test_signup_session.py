"""Signup spec FR-8 / AC-12..AC-16: JWT kept in the browser session (``app.storage.user``)."""

import logging
import re
from pathlib import Path

import pytest
import requests
from nicegui import app, ui
from nicegui.testing import User

from frontend.services.session import clear_auth_session, store_auth_session
from frontend.services.signup_api import submit_signup
from tests.conftest import PASSWORD, TOKEN, FakePost, fill, make_response

RETRIES = 30
ROOT = Path(__file__).resolve().parents[2]
SESSION_FILES = [
    ROOT / 'frontend' / 'pages' / 'signup.py',
    ROOT / 'frontend' / 'services' / 'signup_api.py',
]
SESSION_HELPERS = ROOT / 'frontend' / 'services' / 'session.py'
OLD_SESSION = {'access_token': 'OLD.JWT.token', 'token_type': 'bearer', 'username': 'bob'}


def signup_ok(token: str | None = TOKEN, token_type: str | None = 'bearer') -> requests.Response:
    body = {'id': '1', 'username': 'alice', 'created_at': '2026-11-17T10:15:00Z'}
    if token is not None:
        body['access_token'] = token
    if token_type is not None:
        body['token_type'] = token_type
    return make_response(201, body)


def page_text(user: User) -> str:
    return '\n'.join(f'{getattr(el, "text", "")} {el.props!r}' for el in user.find(kind=ui.element).elements)


def submit(user: User, username: str = 'alice') -> None:
    fill(user, username=username)
    user.find(marker='signup-submit').click()


# --- submit_signup: token parsing ------------------------------------------------------------

def test_token_parsed_from_success_body(fake_post: FakePost) -> None:
    fake_post.respond(signup_ok())
    result = submit_signup('alice', PASSWORD)
    assert result.ok and result.access_token == TOKEN and result.token_type == 'bearer'


@pytest.mark.parametrize('response', [
    signup_ok(token=None),
    make_response(201, {'id': '1', 'access_token': 123}),
    make_response(201, {'id': '1', 'access_token': '   '}),
    make_response(201, text='<html>ok</html>'),
    make_response(201),
], ids=['missing', 'non-string', 'blank', 'non-json', 'empty-body'])
def test_success_without_usable_token(fake_post: FakePost, response: requests.Response) -> None:
    fake_post.respond(response)
    result = submit_signup('alice', PASSWORD)
    assert result.ok and result.access_token is None


def test_repr_hides_token(fake_post: FakePost) -> None:
    fake_post.respond(signup_ok())
    assert TOKEN not in repr(submit_signup('alice', PASSWORD))


# --- session helper --------------------------------------------------------------------------

async def test_store_and_clear_auth_session(signup_user: User) -> None:
    app.storage.user.update(OLD_SESSION)
    store_auth_session(TOKEN, None, ' alice ')
    assert {k: app.storage.user[k] for k in OLD_SESSION} == \
        {'access_token': TOKEN, 'token_type': 'bearer', 'username': 'alice'}
    clear_auth_session()
    assert not any(k in app.storage.user for k in OLD_SESSION)


# --- page behaviour (AC-12..AC-15) -----------------------------------------------------------

async def test_ac12_token_stored_on_success(signup_user: User, fake_post: FakePost) -> None:
    fake_post.respond(signup_ok())
    submit(signup_user, username=' alice ')
    await signup_user.should_see('Upload stub', retries=RETRIES)
    assert app.storage.user['access_token'] == TOKEN
    assert app.storage.user['token_type'] == 'bearer'
    assert app.storage.user['username'] == 'alice'


async def test_missing_token_type_defaults_to_bearer(signup_user: User, fake_post: FakePost) -> None:
    fake_post.respond(signup_ok(token_type=None))
    submit(signup_user)
    await signup_user.should_see('Upload stub', retries=RETRIES)
    assert app.storage.user['token_type'] == 'bearer'


async def test_ac13_success_without_token_still_redirects(signup_user: User, fake_post: FakePost) -> None:
    fake_post.respond(signup_ok(token=None))
    submit(signup_user)
    await signup_user.should_see('Upload stub', retries=RETRIES)
    assert 'access_token' not in app.storage.user


async def test_ac14_new_signup_replaces_old_session(signup_user: User, fake_post: FakePost) -> None:
    app.storage.user.update(OLD_SESSION)
    fake_post.respond(signup_ok())
    submit(signup_user)
    await signup_user.should_see('Upload stub', retries=RETRIES)
    assert app.storage.user['access_token'] == TOKEN
    assert app.storage.user['username'] == 'alice'


async def test_ac14_signup_without_token_clears_old_session(signup_user: User, fake_post: FakePost) -> None:
    app.storage.user.update(OLD_SESSION)
    fake_post.respond(signup_ok(token=None))
    submit(signup_user)
    await signup_user.should_see('Upload stub', retries=RETRIES)
    assert not any(k in app.storage.user for k in OLD_SESSION)


@pytest.mark.parametrize('outcome', [
    make_response(409, {'message': 'Username is already taken.'}),
    make_response(500, text='boom'),
    requests.ConnectionError('refused'),
    requests.Timeout('timed out'),
], ids=['409', '500', 'connection', 'timeout'])
async def test_ac15_failed_signup_keeps_session(
    signup_user: User, fake_post: FakePost, outcome: requests.Response | BaseException,
) -> None:
    app.storage.user.update(OLD_SESSION)
    fake_post.respond(outcome)
    submit(signup_user)
    await signup_user.should_see(marker='signup-error', retries=RETRIES)
    assert {k: app.storage.user[k] for k in OLD_SESSION} == OLD_SESSION


# --- security (AC-16) ------------------------------------------------------------------------

async def test_ac16_token_never_logged_or_rendered(
    signup_user: User, fake_post: FakePost, caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    fake_post.respond(signup_ok())
    submit(signup_user)
    await signup_user.should_see('Upload stub', retries=RETRIES)
    logs = '\n'.join(f'{r.getMessage()} {r.args!r} {r.exc_text or ""}' for r in caplog.records)
    assert TOKEN not in logs
    assert TOKEN not in page_text(signup_user)
    assert all(TOKEN not in m for m in signup_user.notify.messages)
    response = await signup_user.http_client.get('/upload')
    assert TOKEN not in response.text


def test_ac16_no_client_readable_storage_in_code() -> None:
    # Signup keeps the token server-side only. Login's sessionStorage write (spec 04 FR-6)
    # lives in session.store_browser_token, which signup must not call.
    for path in SESSION_FILES:
        text = path.read_text(encoding='utf-8')
        assert not re.search(
            r'localStorage|sessionStorage|storage\.browser|run_javascript|store_browser_token', text,
        ), path
    assert not re.search(r'localStorage|storage\.browser', SESSION_HELPERS.read_text(encoding='utf-8'))
