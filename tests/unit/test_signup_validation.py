"""UT-VAL: is_form_valid (FR-4.1, AC-2, AC-3)."""

import pytest

from frontend.services.validation import is_form_valid


@pytest.mark.parametrize(('case_id', 'username', 'password', 'expected'), [
    ('UT-VAL-01', 'alice', 'pw', True),
    ('UT-VAL-02', '', 'pw', False),
    ('UT-VAL-03', 'alice', '', False),
    ('UT-VAL-04', '', '', False),
    ('UT-VAL-05', '   ', 'pw', False),
    ('UT-VAL-06', '\t\n', 'pw', False),
    ('UT-VAL-07', '  alice  ', 'pw', True),
    ('UT-VAL-08', 'alice', '   ', True),  # password is not trimmed
    ('UT-VAL-09', None, 'pw', False),
    ('UT-VAL-10', 'alice', None, False),
    ('UT-VAL-11', 'alice', 'a', True),  # no strength policy
])
def test_is_form_valid(case_id: str, username: str | None, password: str | None, expected: bool) -> None:
    assert is_form_valid(username, password) is expected, case_id
