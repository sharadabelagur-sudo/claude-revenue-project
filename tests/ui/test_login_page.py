"""UI-L01..UI-L40 and UI-level edge cases for ``/login``, using NiceGUI's simulated ``User``."""

import pytest
import requests
from nicegui import app, ui
from nicegui.testing import User

from frontend.services.login_api import (
    MSG_CONNECTION_ERROR,
    MSG_GENERIC_FAILURE,
    MSG_INVALID_CREDENTIALS,
    MSG_SERVER_ERROR,
)
from tests.conftest import LOGIN_URL, PASSWORD, TOKEN, FakePost, element, fill, login_ok, make_response

RETRIES = 30  # handlers run in background tasks / worker threads


def submit_enabled(user: User) -> bool:
    return element(user, 'login-submit').enabled


def submit(user: User) -> None:
    user.find(marker='login-submit').click()


def error_label(user: User) -> ui.label:
    """The inline error label, found through the card because ``user.find`` skips hidden elements."""
    labels = [c for c in element(user, 'login-card').default_slot.children if 'login-error' in c._markers]
    assert len(labels) == 1
    return labels[0]


# --- 4.1 rendering and layout -------------------------------------------------------------------

async def test_ui_l01_form_is_rendered(login_user: User) -> None:
    await login_user.should_see('Log in')
    await login_user.should_see('Welcome back. Sign in to continue.')
    await login_user.should_see("Don't have an account? Sign up")
    assert element(login_user, 'username').props['label'] == 'Username'
    assert element(login_user, 'password').props['label'] == 'Password'
    assert element(login_user, 'login-submit').text == 'Log In'


async def test_ui_l02_page_title(login_user: User) -> None:
    response = await login_user.http_client.get('/login')
    assert '<title>Log In | Decision Intelligence</title>' in response.text


@pytest.mark.parametrize('marker', ['login-card', 'username', 'password', 'login-submit', 'signup-link'])
async def test_ui_l03_markers_unique(login_user: User, marker: str) -> None:
    element(login_user, marker)  # asserts exactly one
    error_label(login_user)  # the hidden error label, also exactly one


async def test_ui_l04_header_without_drawer(login_user: User) -> None:
    await login_user.should_see('Decision Intelligence')
    await login_user.should_not_see(kind=ui.left_drawer)


async def test_ui_l05_username_props(login_user: User) -> None:
    username = element(login_user, 'username')
    assert username.props.get('autofocus') is True
    assert username.props.get('autocomplete') == 'username'


async def test_ui_l06_password_masked_with_toggle(login_user: User) -> None:
    password = element(login_user, 'password')
    assert password.props['type'] == 'password'
    assert password.props.get('autocomplete') == 'current-password'
    assert any(isinstance(child, ui.icon) for child in password.slots['append'].children)


async def test_ui_l07_error_hidden_initially(login_user: User) -> None:
    assert not error_label(login_user).visible


async def test_ui_l08_design_classes(login_user: User) -> None:
    card = element(login_user, 'login-card')
    for cls in ('bg-white', 'shadow-sm', 'border', 'border-slate-200', 'rounded-lg', 'max-w-sm', 'w-full'):
        assert cls in card.classes
    assert card.props.get('flat') is True
    button = element(login_user, 'login-submit')
    for cls in ('bg-blue-600', 'text-white', 'hover:bg-blue-700', 'w-full'):
        assert cls in button.classes
    assert button.props.get('unelevated') is True


# --- 4.2 validation and button state ------------------------------------------------------------

async def test_ui_l09_disabled_when_empty(login_user: User) -> None:
    assert not submit_enabled(login_user)


async def test_ui_l10_only_username(login_user: User) -> None:
    login_user.find(marker='username').type('alice')
    assert not submit_enabled(login_user)


async def test_ui_l11_only_password(login_user: User) -> None:
    login_user.find(marker='password').type(PASSWORD)
    assert not submit_enabled(login_user)


async def test_ui_l12_whitespace_username(login_user: User) -> None:
    fill(login_user, username='   ')
    assert not submit_enabled(login_user)


async def test_ui_l13_both_fields_enable(login_user: User) -> None:
    fill(login_user)
    assert submit_enabled(login_user)


async def test_ui_l14_clearing_password_disables(login_user: User) -> None:
    fill(login_user)
    login_user.find(marker='password').clear()
    assert not submit_enabled(login_user)


# --- 4.3 submission ------------------------------------------------------------------------------

async def test_ui_l15_click_posts_once(login_user: User, fake_post: FakePost) -> None:
    fill(login_user, username='  alice  ')
    submit(login_user)
    await login_user.should_see('Upload stub', retries=RETRIES)
    assert len(fake_post.calls) == 1
    url, kwargs = fake_post.calls[0]
    assert url == LOGIN_URL
    assert kwargs['json'] == {'username': 'alice', 'password': PASSWORD}


@pytest.mark.parametrize('marker', ['password', 'username'])
async def test_ui_l16_l17_enter_submits(login_user: User, fake_post: FakePost, marker: str) -> None:
    fill(login_user)
    login_user.find(marker=marker).trigger('keydown.enter')
    await login_user.should_see('Upload stub', retries=RETRIES)
    assert len(fake_post.calls) == 1


@pytest.mark.parametrize('field', ['username', 'password'])
async def test_ui_l18_l19_enter_with_invalid_fields_sends_nothing(
    login_user: User, fake_post: FakePost, field: str,
) -> None:
    login_user.find(marker=field).type('alice' if field == 'username' else PASSWORD)
    login_user.find(marker='password').trigger('keydown.enter')
    await login_user.should_not_see('Upload stub')
    assert fake_post.calls == []


async def test_ui_l20_loading_state(login_user: User, fake_post: FakePost) -> None:
    gate = fake_post.hold()
    fake_post.respond(make_response(500, url=LOGIN_URL))
    fill(login_user)
    submit(login_user)
    await fake_post.wait_started()

    button = element(login_user, 'login-submit')
    assert not button.enabled
    assert button.props.get('loading') is True
    assert button.text == 'Logging in…'
    assert not element(login_user, 'username').enabled
    assert not element(login_user, 'password').enabled

    gate.set()
    await login_user.should_see(MSG_SERVER_ERROR, retries=RETRIES)
    assert button.props.get('loading') is not True
    assert button.text == 'Log In'


# --- 4.4 success ---------------------------------------------------------------------------------

async def test_ui_l22_l23_success_redirects_and_stores_token(login_user: User) -> None:
    fill(login_user, username=' alice ')
    submit(login_user)
    await login_user.should_see('Upload stub', retries=RETRIES)
    assert app.storage.user['access_token'] == TOKEN
    assert app.storage.user['token_type'] == 'bearer'
    assert app.storage.user['username'] == 'alice'


async def test_ui_l24_success_without_token(login_user: User, fake_post: FakePost, browser_js: list[str]) -> None:
    fake_post.respond(login_ok(token=None))
    fill(login_user)
    submit(login_user)
    await login_user.should_see('Upload stub', retries=RETRIES)
    assert 'access_token' not in app.storage.user
    assert browser_js == []  # spec 04 FR-6.5


# --- spec 04 FR-6: token in the browser tab's sessionStorage ------------------------------------

async def test_api04_ac13_token_written_to_session_storage(login_user: User, browser_js: list[str]) -> None:
    fill(login_user)
    submit(login_user)
    await login_user.should_see('Upload stub', retries=RETRIES)
    assert len(browser_js) == 1
    assert f'sessionStorage.setItem("access_token", "{TOKEN}")' in browser_js[0]
    assert 'sessionStorage.setItem("token_type", "bearer")' in browser_js[0]


async def test_api04_token_is_escaped_in_javascript(
    login_user: User, fake_post: FakePost, browser_js: list[str],
) -> None:
    fake_post.respond(login_ok(token='a"b</script>\\c'))
    fill(login_user)
    submit(login_user)
    await login_user.should_see('Upload stub', retries=RETRIES)
    assert 'sessionStorage.setItem("access_token", "a\\"b</script>\\\\c")' in browser_js[0]


@pytest.mark.parametrize('status', [401, 500])
async def test_api04_ac15_nothing_written_on_failure(
    login_user: User, fake_post: FakePost, browser_js: list[str], status: int,
) -> None:
    fake_post.respond(make_response(status, {}, url=LOGIN_URL))
    fill(login_user)
    submit(login_user)
    await login_user.should_see(MSG_INVALID_CREDENTIALS if status == 401 else MSG_SERVER_ERROR, retries=RETRIES)
    assert browser_js == []


async def test_api04_fr64_browser_failure_still_redirects(login_user: User) -> None:
    login_user.javascript_rules.clear()  # the browser never answers, so run_javascript times out
    fill(login_user)
    submit(login_user)
    await login_user.should_see('Upload stub', retries=150)
    assert app.storage.user['access_token'] == TOKEN


async def test_edge_l14_missing_token_type_defaults_to_bearer(login_user: User, fake_post: FakePost) -> None:
    fake_post.respond(make_response(200, {'access_token': TOKEN}, url=LOGIN_URL))
    fill(login_user)
    submit(login_user)
    await login_user.should_see('Upload stub', retries=RETRIES)
    assert app.storage.user['token_type'] == 'bearer'


async def test_ui_l26_no_success_toast(login_user: User) -> None:
    fill(login_user)
    submit(login_user)
    await login_user.should_see('Upload stub', retries=RETRIES)
    assert login_user.notify.messages == []


# --- 4.5 errors ----------------------------------------------------------------------------------

@pytest.mark.parametrize('status', [401, 400, 403, 404, 422])
async def test_ui_l27_l29_invalid_credentials(login_user: User, fake_post: FakePost, status: int) -> None:
    fake_post.respond(make_response(status, {'detail': 'User bob does not exist'}, url=LOGIN_URL))
    fill(login_user)
    submit(login_user)
    await login_user.should_see(MSG_INVALID_CREDENTIALS, retries=RETRIES)
    await login_user.should_not_see('Upload stub')
    await login_user.should_not_see('does not exist')  # UI-L34 / AC-12
    assert element(login_user, 'username').value == 'alice'
    assert element(login_user, 'password').value == ''
    assert element(login_user, 'password').enabled
    assert not submit_enabled(login_user)


async def test_ui_l28_password_refocused(login_user: User, fake_post: FakePost, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[int, str]] = []
    original = ui.input.run_method

    def spy(self, name: str, *args, **kwargs):  # noqa: ANN001, ANN202
        calls.append((self.id, name))
        return original(self, name, *args, **kwargs)

    monkeypatch.setattr(ui.input, 'run_method', spy)
    fake_post.respond(make_response(401, url=LOGIN_URL))
    fill(login_user)
    submit(login_user)
    await login_user.should_see(MSG_INVALID_CREDENTIALS, retries=RETRIES)
    assert (element(login_user, 'password').id, 'focus') in calls


@pytest.mark.parametrize(('outcome', 'message'), [
    (make_response(500, text='boom', url=LOGIN_URL), MSG_SERVER_ERROR),                 # UI-L30
    (requests.ConnectionError('refused'), MSG_CONNECTION_ERROR),                       # UI-L31
    (requests.Timeout('slow'), MSG_CONNECTION_ERROR),                                  # UI-L32
    (make_response(429, url=LOGIN_URL), MSG_GENERIC_FAILURE),                          # UI-L33
], ids=['500', 'connection', 'timeout', '429'])
async def test_ui_l30_l33_other_errors_keep_values(
    login_user: User, fake_post: FakePost, outcome: object, message: str,
) -> None:
    fake_post.respond(outcome)
    fill(login_user)
    submit(login_user)
    await login_user.should_see(message, retries=RETRIES)
    await login_user.should_see('Log in')
    assert element(login_user, 'username').value == 'alice'
    assert element(login_user, 'password').value == PASSWORD
    assert element(login_user, 'username').enabled
    assert element(login_user, 'password').enabled
    assert submit_enabled(login_user)


@pytest.mark.parametrize('marker', ['username', 'password'])
async def test_ui_l35_l36_editing_clears_error(login_user: User, fake_post: FakePost, marker: str) -> None:
    fake_post.respond(make_response(401, url=LOGIN_URL))
    fill(login_user)
    submit(login_user)
    await login_user.should_see(MSG_INVALID_CREDENTIALS, retries=RETRIES)
    login_user.find(marker=marker).type('x')
    await login_user.should_not_see(MSG_INVALID_CREDENTIALS)
    if marker == 'password':
        assert submit_enabled(login_user)


async def test_ui_l37_error_label_position_and_style(login_user: User, fake_post: FakePost) -> None:
    fake_post.respond(make_response(500, url=LOGIN_URL))
    fill(login_user)
    submit(login_user)
    await login_user.should_see(MSG_SERVER_ERROR, retries=RETRIES)

    children = list(element(login_user, 'login-card').default_slot.children)
    error = element(login_user, 'login-error')
    button = element(login_user, 'login-submit')
    assert children.index(error) < children.index(button)
    assert 'text-red-600' in error.classes
    assert error.props.get('role') == 'alert'
    assert error.props.get('aria-live') == 'polite'


async def test_ui_l38_unexpected_exception(
    login_user: User, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    from frontend.pages import login  # noqa: PLC0415  # imported after the simulation loaded it

    def explode(*_args: object) -> None:
        raise RuntimeError('boom at internal-host')

    monkeypatch.setattr(login, 'submit_login', explode)
    fill(login_user)
    submit(login_user)
    await login_user.should_see(MSG_GENERIC_FAILURE, retries=RETRIES)
    await login_user.should_not_see('boom')
    assert submit_enabled(login_user)

    errors = [r for r in caplog.records if r.levelname == 'ERROR']
    assert [r.getMessage() for r in errors] == ['Unexpected error while submitting login: RuntimeError']
    assert errors[0].exc_info is None  # type name only: no traceback text with internal hosts
    caplog.clear()  # this ERROR is the expected outcome; the user fixture fails on any leftover ERROR


async def test_ui_l39_error_then_success(login_user: User, fake_post: FakePost) -> None:
    fake_post.respond(make_response(500, url=LOGIN_URL), login_ok())
    fill(login_user)
    submit(login_user)
    await login_user.should_see(MSG_SERVER_ERROR, retries=RETRIES)
    submit(login_user)
    await login_user.should_see('Upload stub', retries=RETRIES)
    await login_user.should_not_see(MSG_SERVER_ERROR)
    assert len(fake_post.calls) == 2


async def test_edge_l12_retype_password_after_401(login_user: User, fake_post: FakePost) -> None:
    fake_post.respond(make_response(401, url=LOGIN_URL), login_ok())
    fill(login_user)
    submit(login_user)
    await login_user.should_see(MSG_INVALID_CREDENTIALS, retries=RETRIES)
    login_user.find(marker='password').type('correct-password')
    submit(login_user)
    await login_user.should_see('Upload stub', retries=RETRIES)
    assert fake_post.calls[1][1]['json']['password'] == 'correct-password'


# --- 4.6 navigation ------------------------------------------------------------------------------

async def test_ui_l40_signup_link(login_user: User) -> None:
    link = element(login_user, 'signup-link')
    assert link.props.get('href') == '/signup'
    login_user.find(marker='signup-link').click()
    await login_user.should_see('Create an account', retries=RETRIES)


async def test_edge_l20_back_after_redirect_shows_empty_form(login_user: User, fake_post: FakePost) -> None:
    fill(login_user)
    submit(login_user)
    await login_user.should_see('Upload stub', retries=RETRIES)
    login_user.navigate.back()
    await login_user.should_see('Welcome back. Sign in to continue.', retries=RETRIES)
    assert element(login_user, 'password').value == ''
    assert len(fake_post.calls) == 1
