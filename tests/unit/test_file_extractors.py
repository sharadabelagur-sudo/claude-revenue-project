"""Unit tests for src/utils/file_extractors.py (spec 06 §7). No database."""

import base64
import io
import zipfile

import pytest

from src.utils import file_extractors as fx
from src.utils.file_extractors import ExtractionError, ExtractionLimitError, check_signature, decode_base64, extract
from tests.upload_samples import SENTINEL, csv_bytes, pdf_bytes, png_bytes, txt_bytes, xls_bytes, xlsx_bytes

# ----------------------------------------------------------------------------- Base64 (FR-5)


def test_decode_base64_round_trip() -> None:
    data = bytes(range(256))
    assert decode_base64(base64.b64encode(data).decode()) == data


@pytest.mark.parametrize("content", [
    "not base64!!",
    "data:application/pdf;base64," + base64.b64encode(b"%PDF-1.4").decode(),
    base64.b64encode(b"hello world").decode()[:-1],         # bad padding
    "aGVs bG8=",                                              # whitespace
    "aGVsbG8\n",                                              # line break
    base64.urlsafe_b64encode(b"\xfb\xff\xfe").decode(),       # URL-safe alphabet
])
def test_decode_base64_strict(content: str) -> None:
    with pytest.raises(ExtractionError, match="invalid Base64 content"):
        decode_base64(content)


# ----------------------------------------------------------------------------- magic bytes (FR-5.4)


@pytest.mark.parametrize(("extension", "data"), [
    (".pdf", png_bytes()),
    (".pdf", b"x" * 2000 + b"%PDF-1.4"),   # signature past the first 1024 bytes
    (".xlsx", pdf_bytes()),
    (".xlsx", xls_bytes()),
    (".xls", xlsx_bytes()),
    (".xls", png_bytes()),
])
def test_signature_mismatch(extension: str, data: bytes) -> None:
    with pytest.raises(ExtractionError, match=rf"content does not match the \{extension} file type"):
        check_signature(extension, data)


@pytest.mark.parametrize(("extension", "data"), [
    (".pdf", pdf_bytes()), (".pdf", b"junk\n%PDF-1.7"), (".xlsx", xlsx_bytes()), (".xls", xls_bytes()),
    (".csv", csv_bytes()), (".txt", txt_bytes()),
])
def test_signature_match(extension: str, data: bytes) -> None:
    check_signature(extension, data)


@pytest.mark.parametrize("extension", [".csv", ".txt"])
def test_binary_renamed_to_text_rejected(extension: str) -> None:
    with pytest.raises(ExtractionError, match="the file is not valid text"):
        extract(extension, png_bytes(), "x" + extension)


# ----------------------------------------------------------------------------- PDF (FR-6.1)


def test_pdf_pages_in_order() -> None:
    result = extract(".pdf", pdf_bytes(["First page", "Second page"]))
    assert result.file_type == "pdf"
    assert result.page_count == 2
    assert [p.strip() for p in result.pages] == ["First page", "Second page"]
    assert result.text == "\n\n".join(result.pages)
    assert result.characters == len(result.text) > 0
    assert result.sheets is None and result.row_count is None


def test_pdf_without_text_is_accepted_with_zero_characters() -> None:
    result = extract(".pdf", pdf_bytes(["", ""]))
    assert result.page_count == 2
    assert result.characters == 0


def test_pdf_password_protected() -> None:
    with pytest.raises(ExtractionError, match="password-protected"):
        extract(".pdf", pdf_bytes(password="secret"))


@pytest.mark.parametrize("cut", [200, 0.5])
def test_pdf_truncated(cut: float) -> None:
    data = pdf_bytes()
    with pytest.raises(ExtractionError, match="corrupt or unreadable"):
        extract(".pdf", data[: int(cut if cut > 1 else len(data) * cut)])


def test_pdf_page_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fx, "MAX_PDF_PAGES", 2)
    with pytest.raises(ExtractionLimitError):
        extract(".pdf", pdf_bytes(["a", "b", "c"]))


def test_pdf_char_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fx, "MAX_EXTRACTED_CHARS", 5)
    with pytest.raises(ExtractionLimitError):
        extract(".pdf", pdf_bytes(["more than five characters"]))


# ----------------------------------------------------------------------------- XLSX (FR-6.2)


def test_xlsx_sheets_headers_formulas_dates() -> None:
    result = extract(".xlsx", xlsx_bytes())
    assert result.file_type == "xlsx"
    assert result.sheet_count == 2
    assert result.row_count == 3  # trailing empty row dropped; headers not counted
    sales, notes = result.sheets
    assert sales.name == "Sales"
    assert sales.columns == ["Region", "Amount", "Total", "column_4", "Amount_2"]
    assert sales.rows[0] == ["North", 10, 20, "2024-01-15T00:00:00", SENTINEL]  # cached formula value
    assert notes.columns == ["Note"] and notes.rows == [["hello"]]
    assert result.text.startswith("## Sales\nRegion\tAmount\tTotal\tcolumn_4\tAmount_2\nNorth\t10\t20\t")
    assert "\n\n## Notes\nNote\nhello" in result.text


def test_xlsx_hidden_sheet_included_and_leading_blank_rows_skipped() -> None:
    import openpyxl
    workbook = openpyxl.Workbook()
    workbook.active.append(["a"])
    hidden = workbook.create_sheet("Hidden")
    hidden.sheet_state = "hidden"
    hidden.append([None, None])
    hidden.append(["h1", "h2", None])
    hidden.append([1, None, None])
    buffer = io.BytesIO()
    workbook.save(buffer)

    result = extract(".xlsx", buffer.getvalue())
    assert [s.name for s in result.sheets] == ["Sheet", "Hidden"]
    assert result.sheets[1].columns == ["h1", "h2"]
    assert result.sheets[1].rows == [[1, None]]


def test_xlsx_corrupt() -> None:
    data = xlsx_bytes()
    with pytest.raises(ExtractionError, match="spreadsheet is corrupt or unreadable"):
        extract(".xlsx", data[: len(data) // 2])


def test_xlsx_zip_that_is_not_a_workbook() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("hello.txt", "not a workbook")
    with pytest.raises(ExtractionError, match="spreadsheet is corrupt or unreadable"):
        extract(".xlsx", buffer.getvalue())


def test_xlsx_cell_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fx, "MAX_CELLS", 5)
    with pytest.raises(ExtractionLimitError):
        extract(".xlsx", xlsx_bytes())


def test_xlsx_uncompressed_size_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fx, "MAX_UNCOMPRESSED_BYTES", 100)
    with pytest.raises(ExtractionLimitError):
        extract(".xlsx", xlsx_bytes())


def test_xlsx_char_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fx, "MAX_EXTRACTED_CHARS", 20)
    with pytest.raises(ExtractionLimitError):
        extract(".xlsx", xlsx_bytes())


# ----------------------------------------------------------------------------- XLS (FR-6.3)


def test_xls_fixture() -> None:
    result = extract(".xls", xls_bytes())
    assert result.file_type == "xls"
    assert result.sheet_count == 2
    assert result.row_count == 4
    sales = result.sheets[0]
    assert sales.columns == ["Region", "Amount", "Closed", "Won"]
    assert sales.rows[0] == ["North", 1200, "2024-01-15T00:00:00", True]
    assert sales.rows[1][1] == 950.5
    assert sales.rows[1][3] is False


def test_xls_corrupt() -> None:
    data = xls_bytes()
    with pytest.raises(ExtractionError, match="spreadsheet is corrupt or unreadable"):
        extract(".xls", data[:600])


def test_xls_cell_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fx, "MAX_CELLS", 5)
    with pytest.raises(ExtractionLimitError):
        extract(".xls", xls_bytes())


# ----------------------------------------------------------------------------- CSV (FR-6.4)


def test_csv_basic() -> None:
    result = extract(".csv", csv_bytes(), "leads.csv")
    assert result.file_type == "csv"
    assert result.sheet_count == 1 and result.row_count == 3
    sheet = result.sheets[0]
    assert sheet.name == "leads"
    assert sheet.columns == ["name", "email", "score"]
    assert sheet.rows[0] == ["Ada", "ada@example.com", "90"]  # values stay strings
    assert result.text.startswith("## leads\nname\temail\tscore\nAda\tada@example.com\t90")


def test_csv_excel_bom_and_semicolon() -> None:
    result = extract(".csv", "﻿Name;City\nAda;Paris\n".encode("utf-8"), "x.csv")
    assert result.sheets[0].columns == ["Name", "City"]
    assert result.sheets[0].rows == [["Ada", "Paris"]]


def test_csv_cp1252() -> None:
    result = extract(".csv", "caf\xe9,prix\nlatte,3\n".encode("cp1252"), "x.csv")
    assert result.sheets[0].columns == ["caf\xe9", "prix"]


@pytest.mark.parametrize("data", [b"a\tb\n1\t2\n", b"a\tb\n1\t2\t3\n4\n"])
def test_csv_tab_delimiter_and_ragged_rows(data: bytes) -> None:
    sheet = extract(".csv", data, "x.csv").sheets[0]
    assert sheet.columns == ["a", "b"]
    assert sheet.rows[0][:2] == ["1", "2"]


def test_csv_ragged_rows_kept_as_is() -> None:
    sheet = extract(".csv", b"a,b,c\n1,2\n3,4,5,6\n", "x.csv").sheets[0]
    assert sheet.rows == [["1", "2"], ["3", "4", "5", "6"]]


def test_csv_nul_rejected() -> None:
    with pytest.raises(ExtractionError, match="not valid text"):
        extract(".csv", b"a,b\n1,\x002\n", "x.csv")


def test_csv_neither_utf8_nor_cp1252() -> None:
    with pytest.raises(ExtractionError, match="not valid text"):
        extract(".csv", b"a,b\n\x81\x8d\x8f\n", "x.csv")


def test_csv_field_too_large_is_malformed() -> None:
    with pytest.raises(ExtractionError, match="CSV is malformed"):
        extract(".csv", b'a\n"' + b"x" * 200_000 + b'"\n', "x.csv")


def test_csv_cell_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fx, "MAX_CELLS", 5)
    with pytest.raises(ExtractionLimitError):
        extract(".csv", csv_bytes(), "x.csv")


# ----------------------------------------------------------------------------- TXT (FR-6.5)


def test_txt_line_endings_normalised() -> None:
    result = extract(".txt", txt_bytes())
    assert result.file_type == "txt"
    assert result.text == f"Hello\nWorld {SENTINEL}\ncaf\xe9\n"
    assert result.pages is None and result.sheets is None


def test_txt_char_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fx, "MAX_EXTRACTED_CHARS", 3)
    with pytest.raises(ExtractionLimitError):
        extract(".txt", txt_bytes())


def test_limit_error_is_an_extraction_error() -> None:
    assert issubclass(ExtractionLimitError, ExtractionError)
    assert issubclass(ExtractionError, ValueError)
