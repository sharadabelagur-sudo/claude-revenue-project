"""Chatbot spec 10 §8: the ``/chatbot`` page with the NiceGUI ``User`` fixture."""

import asyncio
import sys

import pytest
import requests
from nicegui import app, ui
from nicegui.testing import User

from frontend.services.api_common import MSG_CONNECTION_ERROR, MSG_SERVER_ERROR
from frontend.services.chat_api import (
    MSG_EMPTY_ANSWER,
    MSG_FORBIDDEN,
    MSG_GENERIC_FAILURE,
    MSG_RATE_LIMITED,
    MSG_REJECTED,
    MSG_SESSION_EXPIRED,
    MSG_TIMEOUT,
    MSG_TOO_LONG,
    MSG_UNAVAILABLE,
)
from tests.conftest import TOKEN, FakePost, make_response

RETRIES = 50
CHAT_URL = 'http://test-backend:8000/api/chat'
ENTER = 'keydown.enter.exact.prevent'


def answer(text: str = 'Two deals were lost.') -> requests.Response:
    return make_response(200, {'success': True, 'answer': text}, url=CHAT_URL)


@pytest.fixture
async def chat_user(user: User, fake_post: FakePost) -> User:
    """A logged-in simulated user on ``/chatbot``; questions are answered by default."""
    await user.open('/login')  # any page, so the browser has a storage cookie
    app.storage.user.update({'access_token': TOKEN, 'token_type': 'bearer', 'username': 'alice'})
    fake_post.default = answer()
    await user.open('/chatbot')
    return user


def marked(user: User, marker: str) -> list:
    """All elements with ``marker``, hidden ones included (``user.find`` skips invisible elements)."""
    found = [e for e in user.client.elements.values() if marker in e._markers]  # pylint: disable=protected-access
    return sorted(found, key=lambda e: e.id)


def element(user: User, marker: str):
    found = marked(user, marker)
    assert len(found) == 1, f'expected exactly one element marked {marker!r}, got {len(found)}'
    return found[0]


def conversation(user: User) -> list[tuple[str, str]]:
    """``(role, text)`` for every bubble, in display order."""
    column = element(user, 'chat-messages').default_slot.children[0]
    result = []
    for child in column.default_slot.children:
        if isinstance(child, ui.chat_message):
            role = 'user' if 'chat-message-user' in child._markers else 'assistant'  # pylint: disable=protected-access
            result.append((role, '\n'.join(child._original_text)))  # pylint: disable=protected-access
    return result


def send_button(user: User):
    return element(user, 'chat-send')


def textarea(user: User):
    return element(user, 'chat-input')


def error_text(user: User) -> str:
    box = element(user, 'chat-error')
    if not box.visible:
        return ''
    return next(c for c in box.default_slot.children if isinstance(c, ui.label)).text


def thinking_shown(user: User) -> bool:
    return bool(marked(user, 'chat-thinking'))


async def wait_for(condition, retries: int = 200) -> None:
    for _ in range(retries):
        if condition():
            return
        await asyncio.sleep(0.02)
    raise AssertionError('condition not met in time')


async def ask(user: User, text: str, *, via: str = 'click') -> None:
    user.find(marker='chat-input').clear().type(text)
    if via == 'click':
        user.find(marker='chat-send').click()
    else:
        user.find(marker='chat-input').trigger(ENTER)


async def settled(user: User) -> None:
    """Wait until no request is pending."""
    await wait_for(lambda: not thinking_shown(user) and 'loading' not in send_button(user).props)


# --- access and rendering --------------------------------------------------------------------

async def test_anonymous_user_is_redirected_to_login(user: User, fake_post: FakePost) -> None:
    response = await user.http_client.get('/chatbot', follow_redirects=False)
    assert response.status_code in (302, 303, 307) and response.headers['location'] == '/login'
    await user.open('/chatbot')
    await user.should_see('Log in')
    await user.should_not_see(marker='chat-card')
    assert fake_post.calls == []


async def test_initial_render(chat_user: User) -> None:
    assert chat_user.client.resolve_title() == 'Assistant | Decision Intelligence'
    for text in ('Assistant', 'Ask questions about your uploaded documents.', 'No messages yet',
                 'Ask a question about your uploaded documents to get started.'):
        await chat_user.should_see(text)
    assert textarea(chat_user).props['placeholder'] == 'Ask a question…'
    assert not send_button(chat_user).enabled
    assert not element(chat_user, 'chat-error').visible
    assert not thinking_shown(chat_user)
    assert chat_user.find(kind=ui.left_drawer).elements


async def test_markers_design_and_accessibility(chat_user: User) -> None:
    for marker in ('chat-card', 'chat-messages', 'chat-empty', 'chat-error', 'chat-input', 'chat-send'):
        element(chat_user, marker)
    card = element(chat_user, 'chat-card')
    assert {'bg-white', 'shadow-sm', 'border-slate-200', 'rounded-lg', 'max-w-3xl',
            'h-[calc(100vh-8rem)]', 'min-h-[420px]'} <= set(card.classes)
    assert 'flat' in card.props
    messages = element(chat_user, 'chat-messages')
    assert messages.props['role'] == 'log' and messages.props['aria-live'] == 'polite'
    box = element(chat_user, 'chat-error')
    assert box.props['role'] == 'alert' and box.props['aria-live'] == 'polite'
    area = textarea(chat_user)
    assert area.props['aria-label'] == 'Your question'
    assert str(area.props['maxlength']) == '2000' and 'counter' in area.props and 'autogrow' in area.props
    button = send_button(chat_user)
    assert button.props['aria-label'] == 'Send' and button.props['icon'] == 'send'
    assert {'bg-blue-600', 'text-white'} <= set(button.classes) and 'unelevated' in button.props


async def test_send_follows_input_text(chat_user: User) -> None:
    chat_user.find(marker='chat-input').type('Hello')
    assert send_button(chat_user).enabled
    chat_user.find(marker='chat-input').clear()
    assert not send_button(chat_user).enabled
    chat_user.find(marker='chat-input').type('   \n ')
    assert not send_button(chat_user).enabled


# --- sending ---------------------------------------------------------------------------------

@pytest.mark.parametrize('via', ['click', 'enter'])
async def test_send_posts_one_request(chat_user: User, fake_post: FakePost, via: str) -> None:
    await ask(chat_user, '  Which deals did we lose?  \n', via=via)
    await wait_for(lambda: len(conversation(chat_user)) == 2)
    assert len(fake_post.calls) == 1
    url, kwargs = fake_post.calls[0]
    assert url == CHAT_URL
    assert kwargs['json'] == {'question': 'Which deals did we lose?'}
    assert kwargs['headers']['Authorization'] == f'Bearer {TOKEN}'


async def test_enter_listener_ignores_shift(chat_user: User) -> None:
    """Shift+Enter is filtered in the browser by Vue's ``.exact`` modifier, so only plain Enter sends."""
    listeners = [lis for lis in textarea(chat_user)._event_listeners.values()  # pylint: disable=protected-access
                 if lis.to_dict()['type'] == 'keydown']
    assert len(listeners) == 1
    spec = listeners[0].to_dict()
    assert spec['keys'] == ['enter'] and {'exact', 'prevent'} <= set(spec['modifiers'])


async def test_blank_input_sends_nothing(chat_user: User, fake_post: FakePost) -> None:
    chat_user.find(marker='chat-input').type('   ')
    chat_user.find(marker='chat-input').trigger(ENTER)
    await asyncio.sleep(0.1)
    assert fake_post.calls == [] and conversation(chat_user) == []


async def test_busy_state_while_pending(chat_user: User, fake_post: FakePost) -> None:
    gate = fake_post.hold()
    await ask(chat_user, 'First question')
    await fake_post.wait_started()

    assert conversation(chat_user) == [('user', 'First question')]
    assert textarea(chat_user).value == ''
    assert thinking_shown(chat_user)
    await chat_user.should_see('Assistant is thinking…')
    await chat_user.should_not_see(marker='chat-empty')
    button = send_button(chat_user)
    assert not button.enabled and 'loading' in button.props

    # A draft can be typed, but neither Send nor Enter sends while pending.
    chat_user.find(marker='chat-input').type('Second question')
    assert textarea(chat_user).enabled and not send_button(chat_user).enabled
    chat_user.find(marker='chat-input').trigger(ENTER)
    send_button(chat_user).enable()  # simulate a tampered client: the guard is in the handler
    chat_user.find(marker='chat-send').click()
    await asyncio.sleep(0.1)
    assert len(fake_post.calls) == 1

    gate.set()
    await settled(chat_user)
    assert len(fake_post.calls) == 1
    assert conversation(chat_user) == [('user', 'First question'), ('assistant', 'Two deals were lost.')]
    assert textarea(chat_user).value == 'Second question' and send_button(chat_user).enabled


async def test_answer_appears_and_turns_stay_in_order(chat_user: User, fake_post: FakePost) -> None:
    fake_post.respond(answer('  Answer one  '), answer('Answer two'))
    await ask(chat_user, 'Question one')
    await wait_for(lambda: len(conversation(chat_user)) == 2)
    await ask(chat_user, 'Question two', via='enter')
    await wait_for(lambda: len(conversation(chat_user)) == 4)
    assert conversation(chat_user) == [
        ('user', 'Question one'), ('assistant', 'Answer one'),
        ('user', 'Question two'), ('assistant', 'Answer two'),
    ]
    await settled(chat_user)
    assert not thinking_shown(chat_user)
    assert not send_button(chat_user).enabled  # input is empty again
    users = marked(chat_user, 'chat-message-user')
    bots = marked(chat_user, 'chat-message-assistant')
    assert all(b.props['sent'] for b in users) and not any(b.props['sent'] for b in bots)
    assert {b.props['name'] for b in users} == {'You'} and {b.props['name'] for b in bots} == {'Assistant'}
    assert all(len(b.props['stamp']) == 5 and b.props['stamp'][2] == ':' for b in users + bots)


async def test_multiline_question_keeps_line_breaks(chat_user: User, fake_post: FakePost) -> None:
    await ask(chat_user, 'line one\nline two')
    await wait_for(lambda: len(conversation(chat_user)) == 2)
    assert fake_post.calls[0][1]['json'] == {'question': 'line one\nline two'}
    assert conversation(chat_user)[0] == ('user', 'line one\nline two')


# --- errors ----------------------------------------------------------------------------------

@pytest.mark.parametrize(('outcome', 'message'), [
    (make_response(500, text='<h1>Internal Server Error</h1>', url=CHAT_URL), MSG_SERVER_ERROR),
    (make_response(503, {'success': False, 'error': 'Neo4j down at bolt://10.0.0.5'}, url=CHAT_URL), MSG_UNAVAILABLE),
    (make_response(429, url=CHAT_URL), MSG_RATE_LIMITED),
    (make_response(400, {'success': False, 'error': 'bad'}, url=CHAT_URL), MSG_REJECTED),
    (make_response(422, {'detail': []}, url=CHAT_URL), MSG_REJECTED),
    (make_response(403, url=CHAT_URL), MSG_FORBIDDEN),
    (make_response(200, {'success': True}, url=CHAT_URL), MSG_EMPTY_ANSWER),
    (requests.ConnectionError('refused'), MSG_CONNECTION_ERROR),
    (requests.Timeout(), MSG_TIMEOUT),
], ids=['500', '503', '429', '400', '422', '403', 'no-answer', 'connection', 'timeout'])
async def test_errors_restore_the_question(chat_user: User, fake_post: FakePost, outcome, message: str) -> None:
    fake_post.respond(answer('First answer'), outcome)
    await ask(chat_user, 'First question')
    await wait_for(lambda: len(conversation(chat_user)) == 2)

    await ask(chat_user, 'Failing question')
    await wait_for(lambda: error_text(chat_user) != '')
    assert error_text(chat_user) == message
    await chat_user.should_not_see('Neo4j down')
    await chat_user.should_not_see('Internal Server Error')
    assert conversation(chat_user) == [('user', 'First question'), ('assistant', 'First answer')]
    assert textarea(chat_user).value == 'Failing question'
    button = send_button(chat_user)
    assert button.enabled and 'loading' not in button.props
    assert not thinking_shown(chat_user)
    assert app.storage.user['access_token'] == TOKEN  # only a 401 logs out


async def test_failed_first_question_brings_back_the_empty_state(chat_user: User, fake_post: FakePost) -> None:
    fake_post.respond(make_response(500, url=CHAT_URL))
    await ask(chat_user, 'Only question')
    await wait_for(lambda: error_text(chat_user) != '')
    assert conversation(chat_user) == []
    await chat_user.should_see('No messages yet')


async def test_new_draft_is_kept_on_failure(chat_user: User, fake_post: FakePost) -> None:
    fake_post.respond(make_response(500, url=CHAT_URL))
    gate = fake_post.hold()
    await ask(chat_user, 'Failing question')
    await fake_post.wait_started()
    chat_user.find(marker='chat-input').type('New draft')
    gate.set()
    await wait_for(lambda: error_text(chat_user) != '')
    assert textarea(chat_user).value == 'New draft'
    assert conversation(chat_user) == [('user', 'Failing question')]


async def test_401_logs_out(chat_user: User, fake_post: FakePost) -> None:
    fake_post.respond(make_response(401, {'success': False, 'error': 'expired'}, url=CHAT_URL))
    await ask(chat_user, 'Question')
    await chat_user.should_see('Log in', retries=RETRIES)
    assert not any(k in app.storage.user for k in ('access_token', 'token_type', 'username'))
    assert MSG_SESSION_EXPIRED in chat_user.notify.messages


async def test_error_clears_on_next_send(chat_user: User, fake_post: FakePost) -> None:
    fake_post.respond(make_response(500, url=CHAT_URL))
    await ask(chat_user, 'Question')
    await wait_for(lambda: error_text(chat_user) != '')
    chat_user.find(marker='chat-input').type(' more')  # typing alone keeps the error (FR-6.4)
    assert error_text(chat_user) == MSG_SERVER_ERROR

    fake_post.started.clear()
    gate = fake_post.hold()
    chat_user.find(marker='chat-send').click()
    await fake_post.wait_started()
    assert error_text(chat_user) == ''
    gate.set()
    await wait_for(lambda: len(conversation(chat_user)) == 2)
    assert conversation(chat_user)[0] == ('user', 'Question more')


async def test_too_long_question_is_not_sent(chat_user: User, fake_post: FakePost) -> None:
    await ask(chat_user, 'x' * 2001)
    await wait_for(lambda: error_text(chat_user) != '')
    assert error_text(chat_user) == MSG_TOO_LONG == 'Questions can be at most 2,000 characters.'
    assert fake_post.calls == [] and conversation(chat_user) == []
    assert textarea(chat_user).value == 'x' * 2001


async def test_unexpected_exception(
    chat_user: User, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    def boom(*args, **kwargs):
        raise RuntimeError('boom at http://internal')

    # Look the page module up at runtime: NiceGUI's per-test reset reloads it.
    monkeypatch.setattr(sys.modules['frontend.pages.chatbot'], 'send_question', boom)
    await ask(chat_user, 'Question')
    await wait_for(lambda: error_text(chat_user) != '')
    assert error_text(chat_user) == MSG_GENERIC_FAILURE
    await chat_user.should_not_see('boom')
    assert send_button(chat_user).enabled and not thinking_shown(chat_user)
    errors = [r.getMessage() for r in caplog.records if r.levelname == 'ERROR']
    assert errors == ['Unexpected error while asking the assistant: RuntimeError']
    caplog.clear()  # this ERROR is expected; the user fixture fails on any leftover ERROR
