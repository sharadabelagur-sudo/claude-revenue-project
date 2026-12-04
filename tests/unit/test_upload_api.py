"""Test spec 05 §3.4–3.6: submit_upload, ProgressBody, message_for_status, post_body, config."""

import json
import logging

import pytest
import requests

from frontend import config
from frontend.config import UPLOAD_PATH, ConfigError, build_url, load_settings
from frontend.services.api_common import MSG_CONNECTION_ERROR, MSG_SERVER_ERROR
from frontend.services.upload_api import (
    MSG_FORBIDDEN,
    MSG_GENERIC_FAILURE,
    MSG_REJECTED,
    MSG_SESSION_EXPIRED,
    MSG_TOO_LARGE,
    ProgressBody,
    UploadResult,
    message_for_status,
    submit_upload,
)
from frontend.services.upload_files import encode_file
from tests.conftest import SAMPLE_FILES, TOKEN, UPLOAD_URL, FakePost, make_response, upload_ok


def files(*kinds: str):
    return [encode_file(*SAMPLE_FILES[kind]) for kind in kinds or ('txt',)]


def sent_body(fake_post: FakePost) -> dict:
    return json.loads(fake_post.bodies[-1])


# --- 3.4 submit_upload -----------------------------------------------------------------------

def test_ut_uapi_01_url(fake_post: FakePost) -> None:
    fake_post.respond(upload_ok())
    submit_upload(files(), TOKEN)
    assert len(fake_post.calls) == 1
    assert fake_post.calls[0][0] == UPLOAD_URL == config.UPLOAD_URL


def test_ut_uapi_02_body_is_streamed(fake_post: FakePost) -> None:
    fake_post.respond(upload_ok())
    submit_upload(files(), TOKEN)
    kwargs = fake_post.calls[0][1]
    assert isinstance(kwargs['data'], ProgressBody)
    assert not {'json', 'params', 'files', 'auth'} & kwargs.keys()
    assert kwargs['allow_redirects'] is False


def test_ut_uapi_03_headers(fake_post: FakePost) -> None:
    fake_post.respond(upload_ok())
    submit_upload(files(), TOKEN)
    headers = fake_post.calls[0][1]['headers']
    assert headers == {'Content-Type': 'application/json', 'Authorization': f'Bearer {TOKEN}'}


def test_ut_uapi_06_body_shape_and_order(fake_post: FakePost) -> None:
    fake_post.respond(upload_ok())
    selected = files('txt', 'pdf', 'xlsx')
    submit_upload(selected, TOKEN)
    assert sent_body(fake_post) == {'files': [item.to_payload() for item in selected]}


def test_ut_uapi_07_unicode_name(fake_post: FakePost) -> None:
    fake_post.respond(upload_ok())
    submit_upload([encode_file('café – 用户.txt', b'x')], TOKEN)
    assert sent_body(fake_post)['files'][0]['filename'] == 'café – 用户.txt'


def test_ut_uapi_08_upload_timeout(fake_post: FakePost) -> None:
    fake_post.respond(upload_ok())
    submit_upload(files(), TOKEN)
    assert fake_post.calls[0][1]['timeout'] == config.UPLOAD_TIMEOUT


@pytest.mark.parametrize('response', [
    upload_ok(200), upload_ok(201), make_response(204), make_response(200, text='OK'),
], ids=['200', '201', '204-empty', 'non-json'])
def test_ut_uapi_09_11_success(fake_post: FakePost, response: requests.Response) -> None:
    fake_post.respond(response)
    result = submit_upload(files(), TOKEN)
    assert result.ok and result.error is None and result.status_code == response.status_code


@pytest.mark.parametrize(('status', 'message'), [
    (401, MSG_SESSION_EXPIRED), (403, MSG_FORBIDDEN), (413, MSG_TOO_LARGE),
    (400, MSG_REJECTED), (415, MSG_REJECTED), (422, MSG_REJECTED),
    (409, MSG_GENERIC_FAILURE), (429, MSG_GENERIC_FAILURE),
    (500, MSG_SERVER_ERROR), (502, MSG_SERVER_ERROR), (503, MSG_SERVER_ERROR),
])
def test_ut_uapi_12_17_failures(fake_post: FakePost, status: int, message: str) -> None:
    fake_post.respond(make_response(status, {'success': False, 'error': 'File x.pdf is corrupt'}, url=UPLOAD_URL))
    result = submit_upload(files(), TOKEN)
    assert not result.ok and result.error == message and result.status_code == status
    assert result.session_expired is (status == 401)


@pytest.mark.parametrize('exc', [requests.ConnectionError('boom'), requests.Timeout(), requests.RequestException()])
def test_ut_uapi_19_21_network_errors(fake_post: FakePost, exc: Exception) -> None:
    fake_post.respond(exc)
    result = submit_upload(files(), TOKEN)
    assert not result.ok and result.error == MSG_CONNECTION_ERROR and not result.session_expired


def test_ut_uapi_22_progress_callback(fake_post: FakePost) -> None:
    fake_post.respond(upload_ok())
    seen: list[tuple[int, int]] = []
    submit_upload([encode_file('big.pdf', b'x' * 100_000)], TOKEN, lambda s, t: seen.append((s, t)))
    sent = [s for s, _ in seen]
    totals = {t for _, t in seen}
    assert len(seen) > 2 and sent == sorted(sent)
    assert totals == {len(fake_post.bodies[0])} and sent[-1] == len(fake_post.bodies[0])


def test_ut_uapi_24_callback_errors_do_not_break_upload(fake_post: FakePost, caplog: pytest.LogCaptureFixture) -> None:
    fake_post.respond(upload_ok())

    def broken(sent: int, total: int) -> None:
        raise RuntimeError('progress boom')

    with caplog.at_level(logging.WARNING):
        result = submit_upload(files('pdf'), TOKEN, broken)
    assert result.ok
    failures = [r for r in caplog.records if 'progress callback failed' in r.getMessage()]
    assert len(failures) == 1 and 'progress boom' not in failures[0].getMessage()


def test_ut_uapi_25_result_is_frozen() -> None:
    result = UploadResult(ok=False, status_code=401)
    assert result.session_expired
    assert not UploadResult(ok=True, status_code=401).session_expired
    with pytest.raises(AttributeError):
        result.ok = True  # type: ignore[misc]


# --- ProgressBody ----------------------------------------------------------------------------

DATA = bytes(range(256)) * 100


def test_ut_pb_01_len() -> None:
    assert len(ProgressBody(DATA)) == len(DATA)


@pytest.mark.parametrize('size', [1, 7, 8192, 1024 * 1024])
def test_ut_pb_02_chunked_reads(size: int) -> None:
    body = ProgressBody(DATA)
    chunks = []
    while chunk := body.read(size):
        chunks.append(chunk)
    assert b''.join(chunks) == DATA


@pytest.mark.parametrize('size', [-1, None])
def test_ut_pb_03_read_rest(size: int | None) -> None:
    body = ProgressBody(DATA)
    body.read(10)
    assert body.read(size) == DATA[10:]


def test_ut_pb_04_05_counter_and_eof() -> None:
    body = ProgressBody(DATA)
    body.read(100)
    assert body.sent == 100
    body.read()
    assert body.read(10) == b'' and body.sent == len(DATA)


def test_ut_pb_06_empty_body_reports_complete() -> None:
    seen = []
    body = ProgressBody(b'', lambda s, t: seen.append((s, t)))
    assert len(body) == 0 and body.read(10) == b''
    assert seen == [(0, 0)]


def test_ut_pb_07_requests_sets_content_length() -> None:
    prepared = requests.Request('POST', UPLOAD_URL, data=ProgressBody(DATA)).prepare()
    assert prepared.headers['Content-Length'] == str(len(DATA))
    assert 'Transfer-Encoding' not in prepared.headers


# --- 3.5 message_for_status ------------------------------------------------------------------

@pytest.mark.parametrize(('statuses', 'message'), [
    ([401], MSG_SESSION_EXPIRED), ([403], MSG_FORBIDDEN), ([413], MSG_TOO_LARGE),
    ([400, 415, 422], MSG_REJECTED),
    ([302, 404, 405, 409, 418, 429], MSG_GENERIC_FAILURE),
    ([500, 502, 503, 504, 599], MSG_SERVER_ERROR),
])
def test_ut_msg(statuses: list[int], message: str) -> None:
    for status in statuses:
        assert message_for_status(status) == message


# --- 3.6 shared helper and configuration -----------------------------------------------------

def test_ut_com_02_03_helper_logs_type_only(fake_post: FakePost, caplog: pytest.LogCaptureFixture) -> None:
    fake_post.respond(requests.ConnectionError("HTTPConnectionPool(host='internal-files', port=8000)"))
    with caplog.at_level(logging.DEBUG):
        submit_upload(files('txt'), TOKEN)
    text = caplog.text
    assert 'ConnectionError' in text
    assert 'internal-files' not in text and TOKEN not in text and 'Authorization' not in text


@pytest.mark.parametrize(('api_url', 'expected'), [
    ('http://host:8000', 'http://host:8000/api/upload'),
    ('http://host:8000/', 'http://host:8000/api/upload'),
    ('http://host:8000/base', 'http://host:8000/base/api/upload'),
])
def test_ut_cfg_01_03_upload_url(monkeypatch: pytest.MonkeyPatch, api_url: str, expected: str) -> None:
    monkeypatch.setenv('API_URL', api_url)
    assert build_url(load_settings(env_file=None).api_url, UPLOAD_PATH) == expected


def test_ut_cfg_04_default_upload_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('API_URL', 'http://host')
    monkeypatch.delenv('UPLOAD_TIMEOUT', raising=False)
    assert load_settings(env_file=None).upload_timeout == 60.0


def test_ut_cfg_05_07_upload_timeout_override_is_independent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('API_URL', 'http://host')
    monkeypatch.setenv('UPLOAD_TIMEOUT', '120')
    monkeypatch.setenv('REQUEST_TIMEOUT', '5')
    settings = load_settings(env_file=None)
    assert settings.upload_timeout == 120.0 and settings.request_timeout == 5.0


@pytest.mark.parametrize('bad', ['abc', '0', '-5'])
def test_ut_cfg_06_invalid_upload_timeout(monkeypatch: pytest.MonkeyPatch, bad: str) -> None:
    monkeypatch.setenv('API_URL', 'http://host')
    monkeypatch.setenv('UPLOAD_TIMEOUT', bad)
    with pytest.raises(ConfigError, match='UPLOAD_TIMEOUT'):
        load_settings(env_file=None)
