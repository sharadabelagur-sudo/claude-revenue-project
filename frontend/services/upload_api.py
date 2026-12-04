"""Upload API client (feature spec 05). Pure helpers with no UI code (NFR-5).

Like the login page, the upload page shows **fixed messages only**: the server's error text is never
surfaced (spec §2.1). File contents, Base64 strings and the access token are never logged (NFR-3).

``requests`` is blocking; callers on the NiceGUI event loop must wrap :func:`submit_upload` in
``nicegui.run.io_bound`` (FR-6.5). The progress callback is then called from that worker thread,
so it must not touch UI elements (FR-6.4).
"""

import json
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from frontend import config
from frontend.services.api_common import MSG_CONNECTION_ERROR, MSG_SERVER_ERROR, is_success, post_body
from frontend.services.upload_files import EncodedFile, extension_of

logger = logging.getLogger(__name__)

MSG_SESSION_EXPIRED = 'Your session has expired. Please log in again.'
MSG_FORBIDDEN = 'You do not have permission to upload files.'
MSG_TOO_LARGE = 'The selected files are too large to upload. Remove some files and try again.'
MSG_REJECTED = 'The server could not accept these files. Please check them and try again.'
MSG_GENERIC_FAILURE = 'Upload failed. Please try again.'

__all__ = [
    'MSG_CONNECTION_ERROR',
    'MSG_FORBIDDEN',
    'MSG_GENERIC_FAILURE',
    'MSG_REJECTED',
    'MSG_SERVER_ERROR',
    'MSG_SESSION_EXPIRED',
    'MSG_TOO_LARGE',
    'ProgressBody',
    'UploadResult',
    'authorization_header',
    'build_request_body',
    'message_for_status',
    'submit_upload',
]

REJECTED_STATUSES = frozenset({400, 415, 422})

ProgressCallback = Callable[[int, int], None]


@dataclass(frozen=True)
class UploadResult:
    ok: bool
    error: str | None = None
    status_code: int | None = None

    @property
    def session_expired(self) -> bool:
        """True when the backend rejected the token: the page logs the user out (FR-7.2)."""
        return not self.ok and self.status_code == 401


class ProgressBody:
    """A file-like request body that reports how many bytes have been read (FR-6.4).

    ``requests`` takes ``Content-Length`` from ``__len__`` and ``http.client`` streams the body by
    calling ``read(blocksize)``, so every chunk handed to the socket passes through :meth:`read`.
    """

    def __init__(self, data: bytes, on_progress: ProgressCallback | None = None) -> None:
        self._data = data
        self._position = 0
        self._on_progress = on_progress
        self._callback_failed = False

    def __len__(self) -> int:
        return len(self._data)

    @property
    def sent(self) -> int:
        return self._position

    def read(self, size: int = -1) -> bytes:
        start = self._position
        end = len(self._data) if size is None or size < 0 else min(start + size, len(self._data))
        chunk = self._data[start:end]
        self._position = end
        if chunk or not self._data:
            self._report()
        return chunk

    def _report(self) -> None:
        if self._on_progress is None:
            return
        try:
            self._on_progress(self._position, len(self._data))
        except Exception as exc:  # pylint: disable=broad-except
            # A broken progress update must never break the upload itself.
            if not self._callback_failed:
                self._callback_failed = True
                logger.warning('Upload progress callback failed: %s', type(exc).__name__)


def message_for_status(status_code: int) -> str:
    """Map a non-2xx status code to the fixed user message from spec §2.1."""
    if status_code >= 500:
        return MSG_SERVER_ERROR
    if status_code == 401:
        return MSG_SESSION_EXPIRED
    if status_code == 403:
        return MSG_FORBIDDEN
    if status_code == 413:
        return MSG_TOO_LARGE
    if status_code in REJECTED_STATUSES:
        return MSG_REJECTED
    return MSG_GENERIC_FAILURE


def authorization_header(token: str) -> str:
    """``Bearer <token>`` (FR-6.1).

    The scheme is always ``Bearer``: the stored ``token_type`` is never copied into the header, so
    odd casing or injected characters in storage can't change the request.
    """
    return f'Bearer {token}'


def build_request_body(files: Sequence[EncodedFile]) -> bytes:
    """Serialize ``{"files": [...]}`` once, as UTF-8 JSON bytes (spec §2.1)."""
    return json.dumps({'files': [item.to_payload() for item in files]}, ensure_ascii=False).encode('utf-8')


def submit_upload(
    files: Sequence[EncodedFile],
    token: str,
    on_progress: ProgressCallback | None = None,
) -> UploadResult:
    """POST the selected files to ``config.UPLOAD_URL`` and map the outcome to an :class:`UploadResult`.

    Never raises on network failures: they become a connection-error result.
    """
    body = ProgressBody(build_request_body(files), on_progress)
    headers = {
        'Content-Type': 'application/json',
        'Authorization': authorization_header(token),
    }
    summary = _summary(files)
    response = post_body(config.UPLOAD_URL, body, headers=headers, timeout=config.UPLOAD_TIMEOUT, action='Upload')
    if response is None:
        return UploadResult(ok=False, error=MSG_CONNECTION_ERROR)

    status_code = response.status_code
    if not is_success(status_code):
        logger.warning('Upload failed: status=%s %s', status_code, summary)
        return UploadResult(ok=False, error=message_for_status(status_code), status_code=status_code)

    logger.info('Upload succeeded: status=%s %s', status_code, summary)
    return UploadResult(ok=True, status_code=status_code)


def _summary(files: Sequence[EncodedFile]) -> str:
    """Count, total original size and extensions: never names' contents or file data (NFR-3)."""
    extensions = sorted({extension_of(item.filename) for item in files})
    total = sum(item.size for item in files)
    return f'files={len(files)} bytes={total} types={",".join(extensions)}'
