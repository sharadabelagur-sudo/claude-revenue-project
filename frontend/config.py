"""Frontend configuration.

The backend base URL and request timeout live here and nowhere else (NFR-5).
Values come from the process environment first, then from the project-root ``.env``.
"""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENV_FILE = PROJECT_ROOT / '.env'

DEFAULT_REQUEST_TIMEOUT = 10  # seconds (FR-5.5)
DEFAULT_UPLOAD_TIMEOUT = 60  # seconds (upload spec FR-6.6): a 25 MB selection is ~34 MB after Base64
DEFAULT_CHAT_TIMEOUT = 60  # seconds (chatbot spec FR-5.5): retrieval + knowledge graph + LLM call
SIGNUP_PATH = '/api/signup'
LOGIN_PATH = '/api/login'
UPLOAD_PATH = '/api/upload'
CHAT_PATH = '/api/chat'


class ConfigError(RuntimeError):
    """Raised at startup when required configuration is missing or invalid."""


@dataclass(frozen=True)
class Settings:
    api_url: str
    request_timeout: float
    # Optional at import time so config can be loaded in isolation; the app entry point
    # requires it, because ``app.storage.user`` needs a storage secret (login spec FR-6.2).
    storage_secret: str | None = None
    upload_timeout: float = DEFAULT_UPLOAD_TIMEOUT
    chat_timeout: float = DEFAULT_CHAT_TIMEOUT


def normalize_base_url(url: str) -> str:
    """Strip whitespace and any trailing slashes from a base URL (FR-5.2)."""
    return url.strip().rstrip('/')


def build_url(base_url: str, path: str) -> str:
    """Join a base URL and an absolute API path without producing a double slash."""
    return f'{normalize_base_url(base_url)}/{path.lstrip("/")}'


def load_settings(env_file: Path | None = DEFAULT_ENV_FILE) -> Settings:
    """Load settings from the environment, falling back to ``env_file``.

    Fails fast with :class:`ConfigError` when ``API_URL`` is missing, rather than
    silently falling back to a hard-coded URL.
    """
    file_values = dotenv_values(env_file) if env_file is not None and env_file.is_file() else {}

    def get(name: str) -> str | None:
        value = os.environ.get(name)
        if value is None or not value.strip():
            value = file_values.get(name)
        return value.strip() if value and value.strip() else None

    api_url = get('API_URL')
    if api_url is None:
        raise ConfigError(
            'API_URL is not set. Add API_URL=<backend base URL> to the project-root .env file '
            'or export it in the environment.'
        )

    return Settings(
        api_url=normalize_base_url(api_url),
        request_timeout=_parse_timeout('REQUEST_TIMEOUT', get('REQUEST_TIMEOUT'), DEFAULT_REQUEST_TIMEOUT),
        storage_secret=get('STORAGE_SECRET'),
        upload_timeout=_parse_timeout('UPLOAD_TIMEOUT', get('UPLOAD_TIMEOUT'), DEFAULT_UPLOAD_TIMEOUT),
        chat_timeout=_parse_timeout('CHAT_TIMEOUT', get('CHAT_TIMEOUT'), DEFAULT_CHAT_TIMEOUT),
    )


def _parse_timeout(name: str, raw: str | None, default: float) -> float:
    """Parse a positive number of seconds, failing fast with :class:`ConfigError` naming ``name``."""
    if raw is None:
        return float(default)
    try:
        value = float(raw)
    except ValueError as exc:
        raise ConfigError(f'{name} must be a number of seconds, got {raw!r}.') from exc
    if value <= 0:
        raise ConfigError(f'{name} must be greater than zero.')
    return value


def require_storage_secret(storage_secret: str | None) -> str:
    """Return the storage secret, or fail fast with :class:`ConfigError` when it is missing."""
    if storage_secret is None:
        raise ConfigError(
            'STORAGE_SECRET is not set. Add STORAGE_SECRET=<long random string> to the project-root '
            '.env file or export it in the environment.'
        )
    return storage_secret


_settings = load_settings()

API_URL: str = _settings.api_url
REQUEST_TIMEOUT: float = _settings.request_timeout
UPLOAD_TIMEOUT: float = _settings.upload_timeout
CHAT_TIMEOUT: float = _settings.chat_timeout
STORAGE_SECRET: str | None = _settings.storage_secret
SIGNUP_URL: str = build_url(API_URL, SIGNUP_PATH)
LOGIN_URL: str = build_url(API_URL, LOGIN_PATH)
UPLOAD_URL: str = build_url(API_URL, UPLOAD_PATH)
CHAT_URL: str = build_url(API_URL, CHAT_PATH)
