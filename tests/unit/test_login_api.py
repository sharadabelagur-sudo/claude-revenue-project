"""UT-LAPI, UT-MSG, UT-LCFG, UT-REG: login API client, status mapping, config and refactor regression."""

import ast
import dataclasses
from pathlib import Path

import pytest
import requests

from frontend import config
from frontend.config import LOGIN_PATH, ConfigError, build_url, load_settings, require_storage_secret
from frontend.services.login_api import (
    MSG_CONNECTION_ERROR,
    MSG_GENERIC_FAILURE,
    MSG_INVALID_CREDENTIALS,
    MSG_SERVER_ERROR,
    LoginResult,
    message_for_status,
    submit_login,
)
from tests.conftest import LOGIN_URL, PASSWORD, TOKEN, FakePost, login_ok, make_response

SERVICES_DIR = Path(__file__).resolve().parents[2] / 'frontend' / 'services'
PAGES_DIR = Path(__file__).resolve().parents[2] / 'frontend' / 'pages'


def respond(fake_post: FakePost, outcome: requests.Response | BaseException) -> LoginResult:
    fake_post.respond(outcome)
    return submit_login('alice', PASSWORD)


# --- 3.2 submit_login ---------------------------------------------------------------------------

def test_ut_lapi_01_02_05_request_shape(fake_post: FakePost) -> None:
    fake_post.respond(login_ok())
    submit_login('alice', PASSWORD)
    assert len(fake_post.calls) == 1
    url, kwargs = fake_post.calls[0]
    assert url == LOGIN_URL == config.LOGIN_URL
    assert kwargs['json'] == {'username': 'alice', 'password': PASSWORD}
    assert 'data' not in kwargs and 'params' not in kwargs
    assert kwargs['timeout'] == config.REQUEST_TIMEOUT


def test_ut_lapi_03_username_trimmed(fake_post: FakePost) -> None:
    submit_login('  alice  ', PASSWORD)
    assert fake_post.calls[0][1]['json']['username'] == 'alice'


def test_ut_lapi_04_password_not_trimmed(fake_post: FakePost) -> None:
    submit_login('alice', '  pw  ')
    assert fake_post.calls[0][1]['json']['password'] == '  pw  '


def test_ut_lapi_06_success_with_token(fake_post: FakePost) -> None:
    result = respond(fake_post, login_ok())
    assert result == LoginResult(ok=True, status_code=200, access_token=TOKEN, token_type='bearer')
    assert result.error is None


def test_ut_lapi_07_success_201(fake_post: FakePost) -> None:
    assert respond(fake_post, make_response(201, {'access_token': TOKEN}, url=LOGIN_URL)).ok


@pytest.mark.parametrize('response', [
    make_response(200, {}, url=LOGIN_URL),                       # UT-LAPI-08 no token
    make_response(200, text='OK', url=LOGIN_URL),                # UT-LAPI-09 non-JSON
    make_response(204, url=LOGIN_URL),                           # UT-LAPI-10 empty body
    make_response(200, {'access_token': 123}, url=LOGIN_URL),    # UT-LAPI-11 non-string token
    make_response(200, {'access_token': ''}, url=LOGIN_URL),     # UT-LAPI-12 empty token
    make_response(200, [TOKEN], url=LOGIN_URL),                  # EDGE-L16 JSON array
    make_response(200, TOKEN, url=LOGIN_URL),                    # EDGE-L16 JSON string
], ids=['no-token', 'non-json', '204', 'int-token', 'empty-token', 'array', 'string'])
def test_ut_lapi_08_12_success_without_usable_token(fake_post: FakePost, response: requests.Response) -> None:
    result = respond(fake_post, response)
    assert result.ok
    assert result.access_token is None


@pytest.mark.parametrize('status', [400, 401, 403, 404, 422])
def test_ut_lapi_13_17_invalid_credentials_ignore_server_text(fake_post: FakePost, status: int) -> None:
    result = respond(fake_post, make_response(status, {'message': 'User bob not found', 'detail': 'x'}, url=LOGIN_URL))
    assert not result.ok
    assert result.error == MSG_INVALID_CREDENTIALS
    assert result.status_code == status
    assert result.invalid_credentials


def test_ut_lapi_18_too_many_requests(fake_post: FakePost) -> None:
    result = respond(fake_post, make_response(429, url=LOGIN_URL))
    assert result.error == MSG_GENERIC_FAILURE
    assert not result.invalid_credentials


@pytest.mark.parametrize('response', [
    make_response(500, text='<html>Internal Server Error</html>', url=LOGIN_URL),
    make_response(503, url=LOGIN_URL),
])
def test_ut_lapi_19_20_server_errors(fake_post: FakePost, response: requests.Response) -> None:
    result = respond(fake_post, response)
    assert result.error == MSG_SERVER_ERROR
    assert not result.invalid_credentials


@pytest.mark.parametrize('exc', [
    requests.ConnectionError('refused'),
    requests.Timeout('slow'),
    requests.RequestException('other'),
], ids=['connection', 'timeout', 'other'])
def test_ut_lapi_21_23_network_failures(fake_post: FakePost, exc: BaseException) -> None:
    result = respond(fake_post, exc)
    assert result == LoginResult(ok=False, error=MSG_CONNECTION_ERROR)
    assert not result.invalid_credentials


def test_ut_lapi_24_failure_never_carries_token(fake_post: FakePost) -> None:
    result = respond(fake_post, make_response(401, {'access_token': TOKEN}, url=LOGIN_URL))
    assert result.access_token is None


def test_ut_lapi_25_result_frozen_and_repr_hides_token() -> None:
    result = LoginResult(ok=True, access_token=TOKEN)
    with pytest.raises(dataclasses.FrozenInstanceError):
        result.ok = False  # type: ignore[misc]
    assert TOKEN not in repr(result)
    assert TOKEN not in str(result)
    assert TOKEN not in f'{result}'


# --- 3.3 message_for_status ---------------------------------------------------------------------

@pytest.mark.parametrize(('status', 'expected'), [
    *[(s, MSG_INVALID_CREDENTIALS) for s in (400, 401, 403, 404, 422)],
    *[(s, MSG_GENERIC_FAILURE) for s in (302, 405, 409, 418, 429)],
    *[(s, MSG_SERVER_ERROR) for s in (500, 502, 503, 504, 599)],
])
def test_ut_msg_01_08_status_mapping(status: int, expected: str) -> None:
    assert message_for_status(status) == expected


def test_ut_msg_09_exact_wording() -> None:
    assert MSG_INVALID_CREDENTIALS == 'Invalid username or password.'


# --- 3.4 configuration --------------------------------------------------------------------------

@pytest.mark.parametrize(('api_url', 'expected'), [
    ('http://host:8000', 'http://host:8000/api/login'),
    ('http://host:8000/', 'http://host:8000/api/login'),
    ('http://host:8000/base', 'http://host:8000/base/api/login'),
])
def test_ut_lcfg_01_03_login_url(monkeypatch: pytest.MonkeyPatch, api_url: str, expected: str) -> None:
    monkeypatch.setenv('API_URL', api_url)
    assert build_url(load_settings(env_file=None).api_url, LOGIN_PATH) == expected


def test_ut_lcfg_04_login_path() -> None:
    assert LOGIN_PATH == '/api/login'


def test_ut_lcfg_06_storage_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('API_URL', 'http://host')
    monkeypatch.setenv('STORAGE_SECRET', 'abc')
    assert require_storage_secret(load_settings(env_file=None).storage_secret) == 'abc'

    monkeypatch.delenv('STORAGE_SECRET')
    assert load_settings(env_file=None).storage_secret is None  # optional for plain config loading
    with pytest.raises(ConfigError, match='STORAGE_SECRET'):
        require_storage_secret(None)


# --- 3.1 / 3.5 reuse and refactor regression ----------------------------------------------------

def test_ut_lval_01_login_page_reuses_shared_validator() -> None:
    source = (PAGES_DIR / 'login.py').read_text(encoding='utf-8')
    assert 'from frontend.services.validation import is_form_valid' in source


def test_ut_reg_02_signup_public_names_still_import() -> None:
    from frontend.services import signup_api  # noqa: PLC0415

    for name in ('submit_signup', 'extract_error_message', 'SignupResult',
                 'MSG_SERVER_ERROR', 'MSG_CONNECTION_ERROR', 'MSG_INVALID_INPUT', 'MSG_USERNAME_TAKEN'):
        assert hasattr(signup_api, name), name


def test_ut_reg_03_no_duplicated_functions_between_clients() -> None:
    def function_bodies(path: Path) -> dict[str, str]:
        tree = ast.parse(path.read_text(encoding='utf-8'))
        return {node.name: ast.dump(node) for node in tree.body if isinstance(node, ast.FunctionDef)}

    signup = function_bodies(SERVICES_DIR / 'signup_api.py')
    login = function_bodies(SERVICES_DIR / 'login_api.py')
    assert not set(signup) & set(login), 'shared helpers belong in api_common.py'
    assert 'requests.post' not in (SERVICES_DIR / 'login_api.py').read_text(encoding='utf-8')
    assert 'requests.post' not in (SERVICES_DIR / 'signup_api.py').read_text(encoding='utf-8')
