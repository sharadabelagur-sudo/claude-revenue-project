"""File helpers for the upload page (feature spec 05). Pure functions with no UI code (NFR-5).

The allow-list and the limits live here and nowhere else. The extension check in
:func:`validate_file` is the authoritative one; the browser's ``accept`` filter is only a convenience
(FR-3.3). The backend must still validate type and size itself (NFR-3).
"""

import base64
import os
from collections.abc import Sequence
from dataclasses import dataclass, field

# FR-3.1: extension -> content type sent to the backend (never the browser's guess).
ALLOWED_TYPES: dict[str, str] = {
    '.txt': 'text/plain',
    '.pdf': 'application/pdf',
    '.csv': 'text/csv',
    '.xls': 'application/vnd.ms-excel',
    '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
}
ACCEPT_ATTRIBUTE = ','.join(ALLOWED_TYPES)  # value for the picker's ``accept`` prop

# FR-4.5: Material icon per extension.
FILE_ICONS: dict[str, str] = {
    '.txt': 'description',
    '.pdf': 'picture_as_pdf',
    '.csv': 'table_chart',
    '.xls': 'table_chart',
    '.xlsx': 'table_chart',
}

# FR-3.4: limits, measured on the original bytes (before Base64).
MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024
MAX_TOTAL_SIZE_BYTES = 25 * 1024 * 1024
MAX_FILES = 10

# FR-4.2: files above this size are encoded off the event loop.
ENCODE_OFFLOAD_BYTES = 1024 * 1024

MAX_NAME_IN_MESSAGE = 80  # FR-3.6


@dataclass(frozen=True)
class EncodedFile:
    """One selected file, already Base64-encoded (FR-4.3)."""

    filename: str
    content_type: str
    size: int  # original size in bytes, not the Base64 length
    # repr=False keeps document contents out of repr()/str() and therefore out of logs and tracebacks.
    content: str = field(repr=False)

    def to_payload(self) -> dict[str, str | int]:
        """The per-file object of the upload request body (spec §2.1)."""
        return {
            'filename': self.filename,
            'content_type': self.content_type,
            'size': self.size,
            'content': self.content,
        }


def extension_of(name: str) -> str:
    """Return the lower-cased last extension (``'.pdf'``), or ``''`` when there is none.

    A name that is only an extension (``'.pdf'``) has no extension, as with ``os.path.splitext``.
    """
    return os.path.splitext(name)[1].lower()


def is_allowed(name: str) -> bool:
    return extension_of(name) in ALLOWED_TYPES


def format_megabytes(size: int) -> str:
    """``10485760`` -> ``'10 MB'`` (used in hint and limit messages so they follow the constants)."""
    megabytes = size / (1024 * 1024)
    return f'{megabytes:g} MB'


def format_size(size: int) -> str:
    """Human-readable size: ``0 B``, ``1023 B``, ``48.2 KB``, ``4.1 MB``, ``1.0 GB`` (FR-4.5)."""
    if size < 1024:
        return f'{size} B'
    value = float(size)
    for unit in ('KB', 'MB', 'GB'):
        value /= 1024
        if value < 1024 or unit == 'GB':
            return f'{value:.1f} {unit}'
    raise AssertionError('unreachable')  # pragma: no cover


def shorten_name(name: str, limit: int = MAX_NAME_IN_MESSAGE) -> str:
    """Cut ``name`` to ``limit`` characters with an ellipsis, for messages (FR-3.6)."""
    return name if len(name) <= limit else name[:limit - 1] + '…'


def unsupported_type_message(name: str) -> str:
    return f'"{shorten_name(name)}" is not a supported file type. Only TXT, PDF, CSV, XLS and XLSX files are allowed.'


def count_limit_message() -> str:
    return f'You can upload at most {MAX_FILES} files at a time.'


def rejected_by_browser_message() -> str:
    """Shown when the picker itself rejects files (size or count) before they reach Python."""
    return (
        f'Some files were not added: each file must be {format_megabytes(MAX_FILE_SIZE_BYTES)} or smaller, '
        f'and you can select at most {MAX_FILES} files at a time.'
    )


def limits_hint() -> str:
    """The accepted-types hint under the picker (FR-2.3), built from the constants."""
    return (
        f'Accepted: {", ".join(ALLOWED_TYPES)} · up to {format_megabytes(MAX_FILE_SIZE_BYTES)} per file, '
        f'{format_megabytes(MAX_TOTAL_SIZE_BYTES)} total, {MAX_FILES} files'
    )


def validate_file(name: str, size: int, existing: Sequence[EncodedFile]) -> str | None:
    """Return the rejection message for a new file, or ``None`` when it may be added (FR-3.5).

    Exactly one message is returned. Checks run in this order: type, empty, per-file size,
    duplicate name, file count, total size.
    """
    shown = shorten_name(name)
    if not is_allowed(name):
        return unsupported_type_message(name)
    if size <= 0:
        return f'"{shown}" is empty.'
    if size > MAX_FILE_SIZE_BYTES:
        return f'"{shown}" is larger than {format_megabytes(MAX_FILE_SIZE_BYTES)}.'
    if any(item.filename == name for item in existing):
        return f'"{shown}" is already selected.'
    if len(existing) >= MAX_FILES:
        return count_limit_message()
    if sum(item.size for item in existing) + size > MAX_TOTAL_SIZE_BYTES:
        return f'"{shown}" would exceed the {format_megabytes(MAX_TOTAL_SIZE_BYTES)} total upload limit.'
    return None


def encode_file(name: str, data: bytes) -> EncodedFile:
    """Base64-encode ``data`` (standard alphabet, padded, no line breaks, no ``data:`` prefix; FR-4.1).

    The content type comes from the extension mapping, never from the browser (spec §2.1).
    """
    return EncodedFile(
        filename=name,
        content_type=ALLOWED_TYPES[extension_of(name)],
        size=len(data),
        content=base64.b64encode(bytes(data)).decode('ascii'),
    )
