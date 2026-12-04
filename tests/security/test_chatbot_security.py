"""Chatbot spec 10 NFR-3 / AC-14, AC-16, AC-18: secrets, escaping and storage on ``/chatbot``."""

import asyncio
import html
import logging
import sys

import pytest
import requests
from nicegui import app, ui
from nicegui.testing import User

from tests.conftest import TOKEN, FakePost, make_response

CHAT_URL = 'http://test-backend:8000/api/chat'
QUESTION = 'QUESTION-SENTINEL-c41d about the Acme deal'
ANSWER = 'ANSWER-SENTINEL-9b2e: the Acme deal was lost'
XSS = ['<script>alert(1)</script>', '<img src=x onerror=alert(1)>', '**bold** [link](javascript:alert(1))']


@pytest.fixture
async def chat_user(user: User, fake_post: FakePost) -> User:
    await user.open('/login')
    app.storage.user.update({'access_token': TOKEN, 'token_type': 'bearer', 'username': 'alice'})
    fake_post.default = make_response(200, {'success': True, 'answer': ANSWER}, url=CHAT_URL)
    await user.open('/chatbot')
    return user


def bubbles(user: User) -> list[ui.chat_message]:
    return sorted((e for e in user.client.elements.values() if isinstance(e, ui.chat_message)), key=lambda e: e.id)


async def wait_for(condition, retries: int = 200) -> None:
    for _ in range(retries):
        if condition():
            return
        await asyncio.sleep(0.02)
    raise AssertionError('condition not met in time')


async def ask(user: User, text: str) -> None:
    user.find(marker='chat-input').clear().type(text)
    user.find(marker='chat-send').click()


async def settle(user: User) -> None:
    await wait_for(lambda: not any('chat-thinking' in e._markers  # pylint: disable=protected-access
                                   for e in user.client.elements.values()))
    await asyncio.sleep(0.05)


def raise_runtime_error(*args, **kwargs):
    raise RuntimeError(f'failed with {QUESTION} {TOKEN}')


@pytest.mark.parametrize('outcome', [
    'success', '500', '503', '429', '401', 'empty', 'timeout', 'connection', 'exception',
])
async def test_question_answer_and_token_never_logged(
    chat_user: User, fake_post: FakePost, monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture, outcome: str,
) -> None:
    caplog.set_level(logging.DEBUG)
    echo = {'success': False, 'error': f'{QUESTION} {ANSWER} {TOKEN}'}
    outcomes = {
        '500': make_response(500, echo, url=CHAT_URL),
        '503': make_response(503, echo, url=CHAT_URL),
        '429': make_response(429, echo, url=CHAT_URL),
        '401': make_response(401, echo, url=CHAT_URL),
        'empty': make_response(200, {'success': True, 'note': ANSWER}, url=CHAT_URL),
        'timeout': requests.Timeout(f'{CHAT_URL} {TOKEN}'),
        'connection': requests.ConnectionError(f'{CHAT_URL} {TOKEN}'),
    }
    if outcome in outcomes:
        fake_post.respond(outcomes[outcome])
    if outcome == 'exception':
        monkeypatch.setattr(sys.modules['frontend.pages.chatbot'], 'send_question', raise_runtime_error)

    await ask(chat_user, QUESTION)
    await settle(chat_user)

    logged = '\n'.join(f'{r.getMessage()} {r.exc_text or ""}' for r in caplog.records)
    for secret in (QUESTION, 'QUESTION-SENTINEL', ANSWER, 'ANSWER-SENTINEL', TOKEN):
        assert secret not in logged
    for message in chat_user.notify.messages:
        assert TOKEN not in message and 'SENTINEL' not in message
    caplog.clear()  # the 'exception' case logs an expected ERROR


async def test_server_error_text_is_not_shown(chat_user: User, fake_post: FakePost) -> None:
    fake_post.respond(make_response(500, {'success': False, 'error': 'pymongo at mongodb://10.0.0.5:27017',
                                          'message': 'Traceback (most recent call last)'}, url=CHAT_URL))
    await ask(chat_user, 'Question')
    await settle(chat_user)
    await chat_user.should_not_see('mongodb://')
    await chat_user.should_not_see('Traceback')


async def test_token_only_in_header(chat_user: User, fake_post: FakePost) -> None:
    await ask(chat_user, QUESTION)
    await settle(chat_user)
    url, kwargs = fake_post.calls[0]
    assert TOKEN not in url
    assert TOKEN not in repr(kwargs['json'])
    assert kwargs['headers']['Authorization'] == f'Bearer {TOKEN}'


@pytest.mark.parametrize('payload', XSS)
async def test_markup_renders_as_text(chat_user: User, fake_post: FakePost, payload: str) -> None:
    fake_post.respond(make_response(200, {'success': True, 'answer': payload}, url=CHAT_URL))
    await ask(chat_user, payload)
    await wait_for(lambda: len(bubbles(chat_user)) == 2)
    for bubble in bubbles(chat_user):
        assert bubble.props.get('text-html') is None
        parts = [child for child in bubble.default_slot.children if isinstance(child, ui.html)]
        assert parts, 'message text should be rendered as escaped parts'
        for part in parts:
            assert part.content == html.escape(payload)  # escaped: shown literally, never parsed
    assert not any(isinstance(e, ui.markdown) for e in chat_user.client.elements.values())


async def test_conversation_never_stored(chat_user: User, fake_post: FakePost) -> None:
    before = dict(app.storage.user)
    general_before = dict(app.storage.general)
    await ask(chat_user, QUESTION)
    await settle(chat_user)
    assert set(app.storage.user) == {'access_token', 'token_type', 'username'}
    assert dict(app.storage.user) == before and dict(app.storage.general) == general_before
    assert QUESTION not in repr(dict(app.storage.user)) and ANSWER not in repr(dict(app.storage.general))
