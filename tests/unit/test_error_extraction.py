"""UT-ERR: extract_error_message (feature spec §2.1)."""

import pytest

from frontend.services.signup_api import (
    MSG_INVALID_INPUT,
    MSG_SERVER_ERROR,
    MSG_USERNAME_TAKEN,
    extract_error_message,
)
from tests.conftest import make_response


@pytest.mark.parametrize(('case_id', 'status', 'body', 'text', 'expected'), [
    ('UT-ERR-01', 400, {'message': 'A'}, None, 'A'),
    ('UT-ERR-02', 400, {'detail': 'B'}, None, 'B'),
    ('UT-ERR-03', 400, {'message': 'A', 'detail': 'B'}, None, 'A'),
    ('UT-ERR-04', 422, {'detail': [{'msg': 'X'}, {'msg': 'Y'}]}, None, 'X'),
    ('UT-ERR-05', 422, {'detail': []}, None, MSG_INVALID_INPUT),
    ('UT-ERR-06', 422, {'detail': [{'loc': ['body']}]}, None, MSG_INVALID_INPUT),
    ('UT-ERR-07', 400, {'message': ''}, None, MSG_INVALID_INPUT),
    ('UT-ERR-08', 400, {'message': None}, None, MSG_INVALID_INPUT),
    ('UT-ERR-09', 400, 'plain string', None, MSG_INVALID_INPUT),
    ('UT-ERR-10', 400, [1, 2], None, MSG_INVALID_INPUT),
    ('UT-ERR-11', 400, None, '<html><body>Bad</body></html>', MSG_INVALID_INPUT),
    ('UT-ERR-12', 409, {}, None, MSG_USERNAME_TAKEN),
    ('UT-ERR-13', 500, {'message': 'Traceback (most recent call last): ...'}, None, MSG_SERVER_ERROR),
    ('UT-ERR-14', 400, {'message': 123}, None, MSG_INVALID_INPUT),
])
def test_extract_error_message(case_id: str, status: int, body, text: str | None, expected: str) -> None:
    response = make_response(status, text=text) if text is not None else make_response(status, body)
    message = extract_error_message(response)
    assert message == expected, case_id
    assert message.strip(), case_id


def test_empty_body_uses_generic_message() -> None:
    assert extract_error_message(make_response(400)) == MSG_INVALID_INPUT


def test_falls_back_to_detail_when_message_is_blank() -> None:
    assert extract_error_message(make_response(400, {'message': '  ', 'detail': 'B'})) == 'B'


def test_message_containing_sensitive_value_is_replaced() -> None:
    response = make_response(400, {'message': 'bad password hunter2'})
    assert extract_error_message(response, sensitive_values=('hunter2',)) == MSG_INVALID_INPUT


def test_empty_sensitive_value_is_ignored() -> None:
    response = make_response(400, {'message': 'Bad input'})
    assert extract_error_message(response, sensitive_values=('',)) == 'Bad input'
