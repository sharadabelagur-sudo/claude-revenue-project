"""UT-CFG: configuration loading (FR-5.2)."""

from pathlib import Path

import pytest

from frontend.config import CHAT_PATH, SIGNUP_PATH, ConfigError, build_url, load_settings


def signup_url_for(monkeypatch: pytest.MonkeyPatch, api_url: str) -> str:
    monkeypatch.setenv('API_URL', api_url)
    return build_url(load_settings(env_file=None).api_url, SIGNUP_PATH)


def test_ut_cfg_01_plain_base_url(monkeypatch: pytest.MonkeyPatch) -> None:
    assert signup_url_for(monkeypatch, 'http://host:8000') == 'http://host:8000/api/signup'


def test_ut_cfg_02_trailing_slash(monkeypatch: pytest.MonkeyPatch) -> None:
    assert signup_url_for(monkeypatch, 'http://host:8000/') == 'http://host:8000/api/signup'


def test_ut_cfg_03_path_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    assert signup_url_for(monkeypatch, 'http://host:8000/base') == 'http://host:8000/base/api/signup'


def test_ut_cfg_04_loaded_from_env_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv('API_URL', raising=False)
    env_file = tmp_path / '.env'
    env_file.write_text('API_URL=http://from-dotenv:9000/\n', encoding='utf-8')
    assert load_settings(env_file=env_file).api_url == 'http://from-dotenv:9000'


def test_shell_env_takes_precedence_over_env_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv('API_URL', 'http://from-shell:1')
    env_file = tmp_path / '.env'
    env_file.write_text('API_URL=http://from-dotenv:2\n', encoding='utf-8')
    assert load_settings(env_file=env_file).api_url == 'http://from-shell:1'


def test_ut_cfg_05_missing_api_url_fails_fast(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv('API_URL', raising=False)
    with pytest.raises(ConfigError, match='API_URL'):
        load_settings(env_file=tmp_path / 'missing.env')


def test_blank_api_url_fails_fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('API_URL', '   ')
    with pytest.raises(ConfigError, match='API_URL'):
        load_settings(env_file=None)


def test_default_timeout_is_ten_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('API_URL', 'http://host')
    monkeypatch.delenv('REQUEST_TIMEOUT', raising=False)
    assert load_settings(env_file=None).request_timeout == 10


def test_chat_url_with_trailing_slash(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('API_URL', 'http://host:8000/')
    assert build_url(load_settings(env_file=None).api_url, CHAT_PATH) == 'http://host:8000/api/chat'


def test_chat_timeout_default_and_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('API_URL', 'http://host')
    monkeypatch.delenv('CHAT_TIMEOUT', raising=False)
    assert load_settings(env_file=None).chat_timeout == 60
    monkeypatch.setenv('CHAT_TIMEOUT', '90')
    assert load_settings(env_file=None).chat_timeout == 90


@pytest.mark.parametrize('bad', ['abc', '0', '-1'])
def test_invalid_chat_timeout_fails_fast(monkeypatch: pytest.MonkeyPatch, bad: str) -> None:
    monkeypatch.setenv('API_URL', 'http://host')
    monkeypatch.setenv('CHAT_TIMEOUT', bad)
    with pytest.raises(ConfigError, match='CHAT_TIMEOUT'):
        load_settings(env_file=None)


@pytest.mark.parametrize('bad', ['abc', '0', '-1'])
def test_invalid_timeout_fails_fast(monkeypatch: pytest.MonkeyPatch, bad: str) -> None:
    monkeypatch.setenv('API_URL', 'http://host')
    monkeypatch.setenv('REQUEST_TIMEOUT', bad)
    with pytest.raises(ConfigError, match='REQUEST_TIMEOUT'):
        load_settings(env_file=None)
