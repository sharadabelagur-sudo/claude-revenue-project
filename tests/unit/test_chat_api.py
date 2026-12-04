"""Chatbot spec 10 §8: the chat API client (``frontend.services.chat_api``)."""

import pytest
import requests

from frontend import config
from frontend.services.chat_api import (
    MAX_QUESTION_LENGTH,
    MSG_CONNECTION_ERROR,
    MSG_EMPTY_ANSWER,
    MSG_EMPTY_QUESTION,
    MSG_FORBIDDEN,
    MSG_GENERIC_FAILURE,
    MSG_RATE_LIMITED,
    MSG_REJECTED,
    MSG_SERVER_ERROR,
    MSG_SESSION_EXPIRED,
    MSG_TIMEOUT,
    MSG_TOO_LONG,
    MSG_UNAVAILABLE,
    ChatResult,
    extract_answer,
    message_for_status,
    send_question,
    validate_question,
)
from tests.conftest import TOKEN, FakePost, make_response

CHAT_URL = 'http://test-backend:8000/api/chat'


def chat_response(status: int, body: dict) -> requests.Response:
    return make_response(status, body, url=CHAT_URL)


# --- request ---------------------------------------------------------------------------------

def test_request_uses_config_and_bearer_token(fake_post: FakePost) -> None:
    fake_post.respond(chat_response(200, {'success': True, 'answer': 'Hi'}))
    send_question('What changed?', TOKEN)
    assert len(fake_post.calls) == 1
    url, kwargs = fake_post.calls[0]
    assert url == config.CHAT_URL == CHAT_URL
    assert kwargs['json'] == {'question': 'What changed?'}
    assert kwargs['headers']['Authorization'] == f'Bearer {TOKEN}'
    assert kwargs['timeout'] == config.CHAT_TIMEOUT
    assert kwargs['allow_redirects'] is False
    assert TOKEN not in url and TOKEN not in str(kwargs['json'])


# --- validate_question -----------------------------------------------------------------------

@pytest.mark.parametrize('text', ['', '   ', '\n\t ', None])
def test_validate_blank(text) -> None:
    assert validate_question(text) == MSG_EMPTY_QUESTION


def test_validate_length_limit() -> None:
    assert MAX_QUESTION_LENGTH == 2000
    assert validate_question('x' * 2000) is None
    assert validate_question('x' * 2001) == MSG_TOO_LONG


def test_validate_trims_before_length_check() -> None:
    assert validate_question('  ' + 'x' * 2000 + '\n  ') is None
    assert validate_question('  hello  ') is None


# --- extract_answer --------------------------------------------------------------------------

def test_extract_answer_valid() -> None:
    assert extract_answer({'answer': '  Two deals.  '}) == 'Two deals.'


@pytest.mark.parametrize('body', [
    {}, {'answer': None}, {'answer': ''}, {'answer': '   '}, {'answer': 123}, {'answer': ['a']},
    None, [], 'answer', 42,
])
def test_extract_answer_invalid(body) -> None:
    assert extract_answer(body) is None


# --- send_question outcomes ------------------------------------------------------------------

def test_200_with_answer(fake_post: FakePost) -> None:
    fake_post.respond(chat_response(200, {'success': True, 'answer': '\n Two deals were lost. \n', 'sources': []}))
    result = send_question('q', TOKEN)
    assert result.ok and result.answer == 'Two deals were lost.' and result.status_code == 200
    assert not result.session_expired


@pytest.mark.parametrize('response', [
    make_response(200, url=CHAT_URL),
    make_response(200, text='<html>not json</html>', url=CHAT_URL),
    make_response(200, {'success': True}, url=CHAT_URL),
    make_response(200, {'answer': '  '}, url=CHAT_URL),
    make_response(200, ['answer'], url=CHAT_URL),
], ids=['empty', 'non-json', 'no-answer', 'blank-answer', 'list-body'])
def test_2xx_without_usable_answer(fake_post: FakePost, response) -> None:
    fake_post.respond(response)
    result = send_question('q', TOKEN)
    assert not result.ok and result.error == MSG_EMPTY_ANSWER and result.answer is None


def test_401_is_session_expired(fake_post: FakePost) -> None:
    fake_post.respond(chat_response(401, {'success': False, 'error': 'Token expired'}))
    result = send_question('q', TOKEN)
    assert not result.ok and result.session_expired and result.error == MSG_SESSION_EXPIRED


@pytest.mark.parametrize(('status', 'message'), [
    (403, MSG_FORBIDDEN), (400, MSG_REJECTED), (422, MSG_REJECTED), (429, MSG_RATE_LIMITED),
    (404, MSG_GENERIC_FAILURE), (302, MSG_GENERIC_FAILURE),
    (500, MSG_SERVER_ERROR), (502, MSG_SERVER_ERROR), (503, MSG_UNAVAILABLE),
])
def test_error_statuses(fake_post: FakePost, status: int, message: str) -> None:
    fake_post.respond(chat_response(status, {'success': False, 'error': 'internal: db at 10.0.0.5'}))
    result = send_question('q', TOKEN)
    assert not result.ok and result.error == message and result.status_code == status
    assert not result.session_expired
    assert message_for_status(status) == message


def test_timeout(fake_post: FakePost) -> None:
    fake_post.respond(requests.Timeout('read timed out'))
    result = send_question('q', TOKEN)
    assert not result.ok and result.error == MSG_TIMEOUT and result.status_code is None


@pytest.mark.parametrize('exc', [requests.ConnectionError('refused'), requests.RequestException('x')])
def test_network_error(fake_post: FakePost, exc) -> None:
    fake_post.respond(exc)
    result = send_question('q', TOKEN)
    assert not result.ok and result.error == MSG_CONNECTION_ERROR


def test_result_repr_hides_answer() -> None:
    result = ChatResult(ok=True, answer='SECRET-ANSWER-TEXT', status_code=200)
    assert 'SECRET-ANSWER-TEXT' not in repr(result)
