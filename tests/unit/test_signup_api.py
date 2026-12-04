"""UT-API: submit_signup (FR-5, FR-6, FR-7) plus payload edge cases (EDGE-03..06, EDGE-10, EDGE-11)."""

import json
from unittest.mock import MagicMock

import pytest
import requests

from frontend.services import signup_api
from frontend.services.signup_api import (
    MSG_CONNECTION_ERROR,
    MSG_SERVER_ERROR,
    MSG_USERNAME_TAKEN,
    submit_signup,
)
from tests.conftest import PASSWORD, SIGNUP_URL, FakePost, make_response


def body_of(fake: FakePost) -> dict:
    return fake.calls[0][1]['json']


def test_ut_api_01_request_url(fake_post: FakePost) -> None:
    submit_signup('alice', PASSWORD)
    assert len(fake_post.calls) == 1
    assert fake_post.calls[0][0] == SIGNUP_URL


def test_ut_api_02_request_body_is_json(fake_post: FakePost) -> None:
    submit_signup('alice', PASSWORD)
    _, kwargs = fake_post.calls[0]
    assert kwargs['json'] == {'username': 'alice', 'password': PASSWORD}
    assert 'data' not in kwargs
    assert 'params' not in kwargs


def test_ut_api_03_username_is_trimmed(fake_post: FakePost) -> None:
    submit_signup('  alice  ', PASSWORD)
    assert body_of(fake_post)['username'] == 'alice'


def test_ut_api_04_password_is_not_trimmed(fake_post: FakePost) -> None:
    submit_signup('alice', '  pw  ')
    assert body_of(fake_post)['password'] == '  pw  '


def test_ut_api_05_timeout_is_set(fake_post: FakePost) -> None:
    submit_signup('alice', PASSWORD)
    assert fake_post.calls[0][1]['timeout'] == signup_api.config.REQUEST_TIMEOUT == 10


@pytest.mark.parametrize(('case_id', 'status'), [('UT-API-06', 200), ('UT-API-07', 201)])
def test_success_statuses(fake_post: FakePost, case_id: str, status: int) -> None:
    fake_post.respond(make_response(status, {'id': 'x'}))
    result = submit_signup('alice', PASSWORD)
    assert result.ok is True, case_id
    assert result.error is None, case_id


def test_ut_api_08_204_body_is_never_parsed(monkeypatch: pytest.MonkeyPatch) -> None:
    response = MagicMock(spec=requests.Response)
    response.status_code = 204
    response.content = b''
    response.json.side_effect = AssertionError('empty body must not be parsed')
    monkeypatch.setattr(requests, 'post', MagicMock(return_value=response))
    assert submit_signup('alice', PASSWORD).ok is True
    response.json.assert_not_called()


@pytest.mark.parametrize(('case_id', 'response', 'expected'), [
    ('UT-API-09', make_response(400, {'message': 'Bad input'}), 'Bad input'),
    ('UT-API-10', make_response(409, {'message': 'Username already exists'}), 'Username already exists'),
    ('UT-API-11', make_response(409, text='conflict'), MSG_USERNAME_TAKEN),
    ('UT-API-12', make_response(422, {'detail': [{'msg': 'field required'}]}), 'field required'),
    ('UT-API-13', make_response(500, text='<html><body>Internal Server Error</body></html>'), MSG_SERVER_ERROR),
    ('UT-API-14', make_response(503), MSG_SERVER_ERROR),
])
def test_error_statuses(fake_post: FakePost, case_id: str, response: requests.Response, expected: str) -> None:
    fake_post.respond(response)
    result = submit_signup('alice', PASSWORD)
    assert result.ok is False, case_id
    assert result.error == expected, case_id
    assert result.status_code == response.status_code, case_id


@pytest.mark.parametrize(('case_id', 'exc'), [
    ('UT-API-15', requests.ConnectionError('Connection refused')),
    ('UT-API-16', requests.Timeout('timed out')),
    ('UT-API-17', requests.RequestException('boom')),
])
def test_request_exceptions_become_connection_error(fake_post: FakePost, case_id: str, exc: Exception) -> None:
    fake_post.respond(exc)
    result = submit_signup('alice', PASSWORD)  # must not raise
    assert result.ok is False, case_id
    assert result.error == MSG_CONNECTION_ERROR, case_id


def test_ut_api_18_unexpected_status_has_non_empty_error(fake_post: FakePost) -> None:
    fake_post.respond(make_response(418))
    result = submit_signup('alice', PASSWORD)
    assert result.ok is False
    assert result.error and result.error.strip()


def test_edge_10_success_with_unexpected_body_still_succeeds(fake_post: FakePost) -> None:
    fake_post.respond(make_response(201, text='not json at all'))
    assert submit_signup('alice', PASSWORD).ok is True


@pytest.mark.parametrize(('status', 'ok'), [(302, False), (301, False), (200, True)])
def test_edge_11_final_status_decides(fake_post: FakePost, status: int, ok: bool) -> None:
    fake_post.respond(make_response(status))
    assert submit_signup('alice', PASSWORD).ok is ok


@pytest.mark.parametrize(('case_id', 'username', 'password'), [
    ('EDGE-03', '用户', PASSWORD),
    ('EDGE-03', 'josé', PASSWORD),
    ('EDGE-04', 'alice', 'pw🔒'),
    ('EDGE-05', 'u' * 10_000, 'p' * 10_000),
    ('EDGE-06', 'a"b\\c\nd', PASSWORD),
])
def test_payload_edge_cases_are_sent_unchanged(fake_post: FakePost, case_id: str, username: str, password: str) -> None:
    assert submit_signup(username, password).ok is True, case_id
    payload = body_of(fake_post)
    assert payload == {'username': username.strip(), 'password': password}, case_id
    # requests serialises json= to valid UTF-8 JSON that round-trips exactly
    prepared = requests.Request('POST', SIGNUP_URL, json=payload).prepare()
    body = prepared.body.decode('utf-8') if isinstance(prepared.body, bytes) else prepared.body
    assert json.loads(body) == payload, case_id
