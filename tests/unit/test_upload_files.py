"""Test spec 05 §3.1–3.3: validate_file, encode_file / EncodedFile, format_size."""

import base64
import dataclasses
import math
import random
import re
from pathlib import Path

import pytest

from frontend.services import upload_files
from frontend.services.upload_files import (
    ALLOWED_TYPES,
    MAX_FILE_SIZE_BYTES,
    MAX_FILES,
    MAX_TOTAL_SIZE_BYTES,
    EncodedFile,
    encode_file,
    format_size,
    validate_file,
)
from tests.conftest import DOC_SENTINEL, SAMPLE_FILES

KB = 1024
UNSUPPORTED = 'is not a supported file type. Only TXT, PDF, CSV, XLS and XLSX files are allowed.'


def existing(*sizes: int, names: list[str] | None = None) -> list[EncodedFile]:
    names = names or [f'f{i}.txt' for i in range(len(sizes))]
    return [EncodedFile(n, 'text/plain', s, '') for n, s in zip(names, sizes)]


# --- 3.1 validate_file -----------------------------------------------------------------------

@pytest.mark.parametrize('name', ['a.txt', 'a.pdf', 'a.csv', 'a.xls', 'a.xlsx'])
def test_ut_val_01_allowed_extensions(name: str) -> None:
    assert validate_file(name, KB, []) is None


@pytest.mark.parametrize('name', ['REPORT.PDF', 'Sheet.XlSx', 'NOTES.Txt', 'OLD.XLS'])
def test_ut_val_02_case_insensitive(name: str) -> None:
    assert validate_file(name, KB, []) is None


@pytest.mark.parametrize('name', ['notes.docx', 'img.png', 'data.json', 'run.exe', 'page.html', 'README',
                                  'data.pdf.exe', '.pdf', 'report.pdf.', 'report.pdf '])
def test_ut_val_03_to_08_unsupported(name: str) -> None:
    message = validate_file(name, KB, [])
    assert message == f'"{name}" {UNSUPPORTED}'


def test_ut_val_06_only_last_extension_counts() -> None:
    assert validate_file('archive.tar.txt', KB, []) is None


def test_ut_val_09_empty_file() -> None:
    assert validate_file('a.txt', 0, []) == '"a.txt" is empty.'


def test_ut_val_10_exactly_at_file_limit() -> None:
    assert validate_file('a.pdf', MAX_FILE_SIZE_BYTES, []) is None


def test_ut_val_11_over_file_limit() -> None:
    assert validate_file('a.pdf', MAX_FILE_SIZE_BYTES + 1, []) == '"a.pdf" is larger than 10 MB.'


def test_ut_val_12_total_limit_reached_exactly() -> None:
    assert validate_file('b.pdf', 100, existing(MAX_TOTAL_SIZE_BYTES - 100)) is None


def test_ut_val_13_total_limit_exceeded() -> None:
    assert validate_file('b.pdf', 101, existing(MAX_TOTAL_SIZE_BYTES - 100)) == \
        '"b.pdf" would exceed the 25 MB total upload limit.'


def test_ut_val_14_count_limit() -> None:
    assert validate_file('new.pdf', KB, existing(*[1] * MAX_FILES)) == 'You can upload at most 10 files at a time.'


def test_ut_val_15_count_limit_boundary() -> None:
    assert validate_file('new.pdf', KB, existing(*[1] * (MAX_FILES - 1))) is None


def test_ut_val_16_duplicate_name() -> None:
    assert validate_file('a.pdf', KB, existing(1, names=['a.pdf'])) == '"a.pdf" is already selected.'


def test_ut_val_17_names_differing_in_case_are_different_files() -> None:
    assert validate_file('A.PDF', KB, existing(1, names=['a.pdf'])) is None


def test_ut_val_18_type_error_wins() -> None:
    assert validate_file('bad.exe', 0, []) == f'"bad.exe" {UNSUPPORTED}'


def test_ut_val_19_long_name_is_cut_to_80_characters() -> None:
    name = 'x' * 295 + '.docx'
    message = validate_file(name, KB, [])
    quoted = re.match(r'"([^"]*)"', message).group(1)
    assert len(quoted) == 80 and quoted.endswith('…')
    assert name not in message


def test_ut_val_20_messages_follow_the_constants(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(upload_files, 'MAX_FILE_SIZE_BYTES', 2 * 1024 * 1024)
    monkeypatch.setattr(upload_files, 'MAX_FILES', 3)
    assert upload_files.validate_file('a.pdf', 3 * 1024 * 1024, []) == '"a.pdf" is larger than 2 MB.'
    assert upload_files.validate_file('n.pdf', 1, existing(1, 1, 1)) == 'You can upload at most 3 files at a time.'
    assert 'up to 2 MB per file' in upload_files.limits_hint()


def test_ut_val_21_allow_list_defined_once() -> None:
    page = (Path(__file__).resolve().parents[2] / 'frontend' / 'pages' / 'upload.py').read_text(encoding='utf-8')
    assert '.xlsx' not in page and 'ACCEPT_ATTRIBUTE' in page
    assert upload_files.ACCEPT_ATTRIBUTE == '.txt,.pdf,.csv,.xls,.xlsx'


# --- 3.2 encode_file / EncodedFile -----------------------------------------------------------

@pytest.mark.parametrize('kind', list(SAMPLE_FILES))
def test_ut_enc_01_02_round_trip(kind: str) -> None:
    name, data = SAMPLE_FILES[kind]
    assert base64.b64decode(encode_file(name, data).content, validate=True) == data


def test_ut_enc_03_all_byte_values() -> None:
    data = bytes(range(256)) * 4
    assert base64.b64decode(encode_file('a.pdf', data).content) == data


@pytest.mark.parametrize('size', [1024 * 1024, MAX_FILE_SIZE_BYTES])
def test_ut_enc_04_large_blob(size: int) -> None:
    data = random.Random(size).randbytes(size)
    result = encode_file('big.pdf', data)
    assert len(result.content) == 4 * math.ceil(size / 3)
    assert base64.b64decode(result.content) == data


@pytest.mark.parametrize(('size', 'padding'), [(1, '=='), (2, '='), (3, '')])
def test_ut_enc_05_padding(size: int, padding: str) -> None:
    content = encode_file('a.txt', b'x' * size).content
    assert content.endswith(padding) and not content.endswith(padding + '=')
    assert base64.b64decode(content) == b'x' * size


def test_ut_enc_06_format() -> None:
    content = encode_file(*SAMPLE_FILES['pdf']).content
    assert re.fullmatch(r'[A-Za-z0-9+/]*={0,2}', content)
    assert '\n' not in content and not content.startswith('data:')


def test_ut_enc_07_size_is_original_size() -> None:
    assert encode_file('a.txt', b'x' * 1000).size == 1000


@pytest.mark.parametrize(('name', 'extension'), [
    ('a.txt', '.txt'), ('a.pdf', '.pdf'), ('a.csv', '.csv'), ('a.xls', '.xls'), ('a.xlsx', '.xlsx'), ('A.XLSX', '.xlsx'),
])
def test_ut_enc_08_content_type_from_extension(name: str, extension: str) -> None:
    assert encode_file(name, b'x').content_type == ALLOWED_TYPES[extension]


def test_ut_enc_10_name_preserved() -> None:
    name = 'Q3 report (final) – v2.pdf'
    assert encode_file(name, b'x').filename == name


def test_ut_enc_11_payload_shape() -> None:
    payload = encode_file('a.pdf', b'abc').to_payload()
    assert payload == {'filename': 'a.pdf', 'content_type': 'application/pdf', 'size': 3, 'content': 'YWJj'}


def test_ut_enc_12_frozen() -> None:
    with pytest.raises(dataclasses.FrozenInstanceError):
        encode_file('a.txt', b'x').content = 'y'  # type: ignore[misc]


def test_ut_enc_13_repr_hides_content() -> None:
    result = encode_file(*SAMPLE_FILES['txt'])
    for text in (repr(result), str(result), f'{result}', repr([result])):
        assert result.content not in text and DOC_SENTINEL not in text


def test_ut_enc_14_input_not_changed() -> None:
    data = bytearray(b'hello')
    encode_file('a.txt', data)
    assert data == bytearray(b'hello')


# --- 3.3 format_size -------------------------------------------------------------------------

@pytest.mark.parametrize(('size', 'text'), [
    (0, '0 B'), (1023, '1023 B'), (1024, '1.0 KB'), (49_357, '48.2 KB'),
    (10 * 1024 * 1024, '10.0 MB'), (4_299_161, '4.1 MB'), (1024 ** 3, '1.0 GB'),
])
def test_ut_fmt(size: int, text: str) -> None:
    assert format_size(size) == text
