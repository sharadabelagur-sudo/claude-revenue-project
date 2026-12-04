"""UI-01..UI-21 and UI-level edge cases, using NiceGUI's simulated ``User``."""

import requests
from nicegui import ui
from nicegui.testing import User

from frontend.services.signup_api import MSG_CONNECTION_ERROR, MSG_USERNAME_TAKEN
from tests.conftest import PASSWORD, FakePost, element, fill, make_response

RETRIES = 30  # handlers run in background tasks / worker threads


def submit_enabled(user: User) -> bool:
    return element(user, 'signup-submit').enabled


async def test_ui_01_form_is_rendered(signup_user: User) -> None:
    await signup_user.should_see('Create an account')
    await signup_user.should_see('Decision Intelligence')
    assert element(signup_user, 'username').props['label'] == 'Username'
    assert element(signup_user, 'password').props['label'] == 'Password'
    assert element(signup_user, 'signup-submit').text == 'Sign Up'


async def test_ui_02_page_title(signup_user: User) -> None:
    response = await signup_user.http_client.get('/signup')
    assert '<title>Sign Up | Decision Intelligence</title>' in response.text


async def test_ui_03_button_disabled_when_empty(signup_user: User) -> None:
    assert not submit_enabled(signup_user)


async def test_ui_04_only_username(signup_user: User) -> None:
    signup_user.find(marker='username').type('alice')
    assert not submit_enabled(signup_user)


async def test_ui_05_only_password(signup_user: User) -> None:
    signup_user.find(marker='password').type(PASSWORD)
    assert not submit_enabled(signup_user)


async def test_ui_06_both_fields_enable_button(signup_user: User) -> None:
    fill(signup_user)
    assert submit_enabled(signup_user)


async def test_ui_07_clearing_username_disables_again(signup_user: User) -> None:
    fill(signup_user)
    signup_user.find(marker='username').clear()
    assert not submit_enabled(signup_user)


async def test_ui_08_whitespace_username(signup_user: User) -> None:
    fill(signup_user, username='   ')
    assert not submit_enabled(signup_user)


async def test_ui_09_click_submits_once(signup_user: User, fake_post: FakePost) -> None:
    fill(signup_user)
    signup_user.find(marker='signup-submit').click()
    await signup_user.should_see('Upload stub', retries=RETRIES)
    assert len(fake_post.calls) == 1
    assert fake_post.calls[0][1]['json'] == {'username': 'alice', 'password': PASSWORD}


async def test_ui_10_enter_in_password_submits(signup_user: User, fake_post: FakePost) -> None:
    fill(signup_user)
    signup_user.find(marker='password').trigger('keydown.enter')
    await signup_user.should_see('Upload stub', retries=RETRIES)
    assert len(fake_post.calls) == 1


async def test_enter_in_username_submits(signup_user: User, fake_post: FakePost) -> None:
    fill(signup_user)
    signup_user.find(marker='username').trigger('keydown.enter')
    await signup_user.should_see('Upload stub', retries=RETRIES)
    assert len(fake_post.calls) == 1


async def test_ui_11_enter_with_invalid_fields_sends_nothing(signup_user: User, fake_post: FakePost) -> None:
    signup_user.find(marker='username').type('alice')
    signup_user.find(marker='username').trigger('keydown.enter')
    signup_user.find(marker='password').trigger('keydown.enter')
    await signup_user.should_not_see('Upload stub')
    assert fake_post.calls == []


async def test_ui_12_loading_state_while_in_flight(signup_user: User, fake_post: FakePost) -> None:
    gate = fake_post.hold()
    fake_post.respond(make_response(400, {'message': 'Bad input'}))
    fill(signup_user)
    signup_user.find(marker='signup-submit').click()
    await fake_post.wait_started()

    button = element(signup_user, 'signup-submit')
    assert not button.enabled
    assert button.props.get('loading') is True
    assert button.text == 'Signing up…'
    assert not element(signup_user, 'username').enabled
    assert not element(signup_user, 'password').enabled
    # EDGE-09: typing while in flight is ignored
    signup_user.find(marker='username').type('zzz')
    assert element(signup_user, 'username').value == 'alice'

    gate.set()
    await signup_user.should_see('Bad input', retries=RETRIES)
    assert button.props.get('loading') is not True
    assert button.text == 'Sign Up'


async def test_ui_13_success_redirects(signup_user: User, fake_post: FakePost) -> None:
    fill(signup_user)
    signup_user.find(marker='signup-submit').click()
    await signup_user.should_see('Upload stub', retries=RETRIES)


async def test_ui_14_conflict_shows_error(signup_user: User, fake_post: FakePost) -> None:
    fake_post.respond(make_response(409, {}))
    fill(signup_user)
    signup_user.find(marker='signup-submit').click()
    await signup_user.should_see(MSG_USERNAME_TAKEN, retries=RETRIES)
    await signup_user.should_not_see('Upload stub')


async def test_ui_15_values_kept_and_form_reenabled_after_error(signup_user: User, fake_post: FakePost) -> None:
    fake_post.respond(make_response(400, {'message': 'Bad input'}))
    fill(signup_user)
    signup_user.find(marker='signup-submit').click()
    await signup_user.should_see('Bad input', retries=RETRIES)
    assert element(signup_user, 'username').value == 'alice'
    assert element(signup_user, 'password').value == PASSWORD
    assert element(signup_user, 'username').enabled
    assert element(signup_user, 'password').enabled
    assert submit_enabled(signup_user)


async def test_ui_16_connection_error(signup_user: User, fake_post: FakePost) -> None:
    fake_post.respond(requests.ConnectionError('refused'))
    fill(signup_user)
    signup_user.find(marker='signup-submit').click()
    await signup_user.should_see(MSG_CONNECTION_ERROR, retries=RETRIES)
    await signup_user.should_not_see('Upload stub')
    await signup_user.should_see('Create an account')


async def test_ui_17_editing_clears_error(signup_user: User, fake_post: FakePost) -> None:
    fake_post.respond(make_response(409, {}))
    fill(signup_user)
    signup_user.find(marker='signup-submit').click()
    await signup_user.should_see(MSG_USERNAME_TAKEN, retries=RETRIES)
    signup_user.find(marker='username').type('x')
    await signup_user.should_not_see(MSG_USERNAME_TAKEN)


async def test_ui_18_error_label_position_and_style(signup_user: User, fake_post: FakePost) -> None:
    fake_post.respond(make_response(400, {'message': 'Bad input'}))
    fill(signup_user)
    signup_user.find(marker='signup-submit').click()
    await signup_user.should_see('Bad input', retries=RETRIES)

    card = element(signup_user, 'signup-card')
    error = element(signup_user, 'signup-error')
    button = element(signup_user, 'signup-submit')
    children = list(card.default_slot.children)
    assert error in children and button in children
    assert children.index(error) < children.index(button)
    assert 'text-red-600' in error.classes
    assert error.props.get('role') == 'alert'
    assert error.props.get('aria-live') == 'polite'


async def test_login_link(signup_user: User) -> None:
    link = element(signup_user, 'login-link')
    assert link.props.get('href') == '/login'
    button = element(signup_user, 'signup-submit')
    children = list(element(signup_user, 'signup-card').default_slot.children)
    assert children.index(button) < children.index(link)  # below the submit button
    signup_user.find(marker='login-link').click()
    await signup_user.should_see('Log in', retries=RETRIES)


async def test_ui_19_username_autofocus(signup_user: User) -> None:
    assert element(signup_user, 'username').props.get('autofocus') is True


async def test_ui_20_password_masked_with_toggle(signup_user: User) -> None:
    password = element(signup_user, 'password')
    assert password.props['type'] == 'password'
    assert 'append' in password.slots
    assert any(isinstance(child, ui.icon) for child in password.slots['append'].children)


async def test_ui_21_design_classes(signup_user: User) -> None:
    button_classes = element(signup_user, 'signup-submit').classes
    for cls in ('bg-blue-600', 'text-white', 'hover:bg-blue-700', 'w-full'):
        assert cls in button_classes
    card_classes = element(signup_user, 'signup-card').classes
    for cls in ('bg-white', 'shadow-sm', 'border', 'border-slate-200', 'rounded-lg', 'max-w-sm', 'w-full'):
        assert cls in card_classes


async def test_no_left_drawer_on_signup(signup_user: User) -> None:
    await signup_user.should_not_see(kind=ui.left_drawer)


async def test_edge_07_paste_updates_button(signup_user: User) -> None:
    # a paste arrives as a single value change, exactly like one large `type`
    element(signup_user, 'username').value = 'alice'
    element(signup_user, 'password').value = PASSWORD
    assert submit_enabled(signup_user)


async def test_edge_13_timeout_then_retry(signup_user: User, fake_post: FakePost) -> None:
    fake_post.respond(requests.Timeout('slow'), make_response(201))
    fill(signup_user)
    signup_user.find(marker='signup-submit').click()
    await signup_user.should_see(MSG_CONNECTION_ERROR, retries=RETRIES)
    assert element(signup_user, 'signup-submit').props.get('loading') is not True
    signup_user.find(marker='signup-submit').click()
    await signup_user.should_see('Upload stub', retries=RETRIES)
    assert len(fake_post.calls) == 2


async def test_edge_14_error_then_success(signup_user: User, fake_post: FakePost) -> None:
    fake_post.respond(make_response(409, {}), make_response(201))
    fill(signup_user)
    signup_user.find(marker='signup-submit').click()
    await signup_user.should_see(MSG_USERNAME_TAKEN, retries=RETRIES)
    signup_user.find(marker='signup-submit').click()
    await signup_user.should_see('Upload stub', retries=RETRIES)
    await signup_user.should_not_see(MSG_USERNAME_TAKEN)


async def test_edge_16_back_after_redirect_shows_empty_form(signup_user: User, fake_post: FakePost) -> None:
    fill(signup_user)
    signup_user.find(marker='signup-submit').click()
    await signup_user.should_see('Upload stub', retries=RETRIES)
    signup_user.navigate.back()
    await signup_user.should_see('Create an account', retries=RETRIES)
    assert element(signup_user, 'username').value == ''
    assert element(signup_user, 'password').value == ''
    assert len(fake_post.calls) == 1
