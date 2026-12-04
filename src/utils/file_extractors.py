"""Base64 decoding, file-type checks and content extraction for uploads (spec 06 FR-5, FR-6).

Pure functions: no database, no HTTP, nothing written to disk. Extractors never log content and never
put library error text in their messages (FR-6.8). Expected problems raise :class:`ExtractionError`;
going over a size limit raises :class:`ExtractionLimitError`. The upload service maps both to HTTP
errors. These are plain ``ValueError`` subclasses, not HTTP exception types (FR-4.7).
"""

import base64
import binascii
import csv
import io
import logging
import struct
import warnings
import zipfile
import zlib
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from xml.etree.ElementTree import ParseError

import openpyxl
import pymupdf
import xlrd
from openpyxl.utils.exceptions import InvalidFileException
from xlrd.compdoc import CompDocError

logger = logging.getLogger(__name__)

# FR-6.7: per-file extraction limits. Read at call time, so tests can patch them.
MAX_PDF_PAGES = 500
MAX_CELLS = 1_000_000
MAX_EXTRACTED_CHARS = 5_000_000
# Zip-bomb guard for XLSX: total uncompressed size of all archive members.
MAX_UNCOMPRESSED_BYTES = 200 * 1024 * 1024

CSV_SNIFF_BYTES = 64 * 1024
CSV_DELIMITERS = ",;\t|"

PDF_SIGNATURE = b"%PDF-"
PDF_SIGNATURE_WINDOW = 1024
ZIP_SIGNATURE = b"PK\x03\x04"
OLE2_SIGNATURE = bytes.fromhex("D0CF11E0A1B11AE1")

CellValue = str | int | float | bool | None


class ExtractionError(ValueError):
    """An expected problem with one file. ``reason`` is safe to show in an API message."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class ExtractionLimitError(ExtractionError):
    """The file is within the upload size limits but expands past an extraction limit (FR-6.7)."""


@dataclass(frozen=True)
class SheetData:
    name: str
    columns: list[str]
    rows: list[list[CellValue]]


@dataclass(frozen=True)
class ExtractionResult:
    file_type: str
    text: str
    pages: list[str] | None = None
    sheets: list[SheetData] | None = None
    page_count: int | None = None
    sheet_count: int | None = None
    row_count: int | None = None

    @property
    def characters(self) -> int:
        return len(self.text)


# --------------------------------------------------------------------------- Base64 and file type


def decode_base64(content: str) -> bytes:
    """Strict standard Base64 (FR-5.1, FR-5.2): no ``data:`` prefix, whitespace or URL-safe alphabet."""
    try:
        return base64.b64decode(content, validate=True)
    except (binascii.Error, ValueError):
        raise ExtractionError("invalid Base64 content") from None


def check_signature(extension: str, data: bytes) -> None:
    """Check the decoded bytes against the extension's magic bytes (FR-5.4).

    CSV and TXT have no signature; their text check happens during extraction (FR-6.4).
    """
    if extension == ".pdf":
        ok = PDF_SIGNATURE in data[:PDF_SIGNATURE_WINDOW]
    elif extension == ".xlsx":
        ok = data.startswith(ZIP_SIGNATURE)
    elif extension == ".xls":
        ok = data.startswith(OLE2_SIGNATURE)
    else:
        ok = True
    if not ok:
        raise ExtractionError(f"content does not match the {extension} file type")


# --------------------------------------------------------------------------- shared helpers


class _CharBudget:
    """Counts extracted characters and stops as soon as the per-file limit is passed (FR-6.7)."""

    def __init__(self) -> None:
        self.used = 0

    def add(self, text: str) -> str:
        self.used += len(text)
        if self.used > MAX_EXTRACTED_CHARS:
            raise ExtractionLimitError("extracted text exceeds the size limit")
        return text


class _CellBudget:
    def __init__(self) -> None:
        self.used = 0

    def add(self, count: int) -> None:
        self.used += count
        if self.used > MAX_CELLS:
            raise ExtractionLimitError("too many cells")


def _is_empty(value: CellValue) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def _column_names(header: Sequence[CellValue]) -> list[str]:
    """Header row -> unique column names. Blank -> ``column_<n>``; duplicates -> ``name_2``, ``name_3``."""
    names: list[str] = []
    seen: set[str] = set()
    for index, value in enumerate(header, start=1):
        base = "" if value is None else str(value).strip()
        base = base or f"column_{index}"
        name, suffix = base, 2
        while name in seen:
            name, suffix = f"{base}_{suffix}", suffix + 1
        seen.add(name)
        names.append(name)
    return names


def _build_sheet(name: str, raw_rows: Iterable[list[CellValue]], trim_columns: bool) -> SheetData:
    """First non-empty row -> header; trailing empty rows (and, for spreadsheets, columns) dropped."""
    rows = [row for row in raw_rows]
    while rows and all(_is_empty(v) for v in rows[-1]):
        rows.pop()
    start = next((i for i, row in enumerate(rows) if not all(_is_empty(v) for v in row)), len(rows))
    rows = rows[start:]
    if not rows:
        return SheetData(name=name, columns=[], rows=[])
    if trim_columns:
        width = max((i + 1 for row in rows for i, v in enumerate(row) if not _is_empty(v)), default=0)
        rows = [row[:width] + [None] * (width - len(row)) for row in rows]
    return SheetData(name=name, columns=_column_names(rows[0]), rows=rows[1:])


def _tabular_text(sheets: Sequence[SheetData]) -> str:
    """Plain-text form of tabular data (FR-6.6): ``## <sheet>``, then tab-separated lines."""
    budget = _CharBudget()
    blocks = []
    for sheet in sheets:
        lines = [budget.add(f"## {sheet.name}")]
        if sheet.columns:
            lines.append(budget.add("\t".join(sheet.columns)))
        for row in sheet.rows:
            lines.append(budget.add("\t".join("" if v is None else str(v) for v in row)))
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def _tabular_result(file_type: str, sheets: list[SheetData]) -> ExtractionResult:
    return ExtractionResult(
        file_type=file_type,
        text=_tabular_text(sheets),
        sheets=sheets,
        sheet_count=len(sheets),
        row_count=sum(len(sheet.rows) for sheet in sheets),
    )


def _decode_text(data: bytes) -> str:
    """UTF-8 (BOM removed) first, then cp1252 (FR-6.4). NUL bytes mean it is not text."""
    if b"\x00" in data:
        raise ExtractionError("the file is not valid text")
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ExtractionError("the file is not valid text")


# --------------------------------------------------------------------------- extractors


def extract_pdf(data: bytes) -> ExtractionResult:
    """Text per page with PyMuPDF (FR-6.1). A PDF without a text layer gives empty text."""
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except RuntimeError:  # pymupdf.FileDataError is a RuntimeError
        raise ExtractionError("the PDF is corrupt or unreadable") from None
    with doc:
        if doc.needs_pass:
            raise ExtractionError("the PDF is password-protected")
        if doc.page_count > MAX_PDF_PAGES:
            raise ExtractionLimitError("too many pages")
        budget = _CharBudget()
        try:
            pages = [budget.add(page.get_text("text")) for page in doc]
        except RuntimeError:
            raise ExtractionError("the PDF is corrupt or unreadable") from None
    # No text layer at all (e.g. a scan) -> empty text, so ``characters`` is 0 (FR-6.1).
    text = "\n\n".join(pages) if any(page.strip() for page in pages) else ""
    return ExtractionResult(file_type="pdf", text=text, pages=pages, page_count=len(pages))


def _xlsx_value(value: object) -> CellValue:
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, timedelta):
        return str(value)
    return str(value)  # Decimal and anything else openpyxl may return


def _xlsx_rows(worksheet, cells: _CellBudget) -> Iterator[list[CellValue]]:
    for row in worksheet.iter_rows(values_only=True):
        cells.add(len(row))  # counted while streaming, so a huge sheet stops early
        yield [_xlsx_value(v) for v in row]


_XLSX_ERRORS = (
    InvalidFileException, zipfile.BadZipFile, zipfile.LargeZipFile, KeyError, ParseError,
    zlib.error, EOFError, ValueError, TypeError, IndexError, AttributeError, OSError,
)


def extract_xlsx(data: bytes) -> ExtractionResult:
    """Every worksheet, cached formula values only, chart sheets skipped (FR-6.2)."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if sum(info.file_size for info in archive.infolist()) > MAX_UNCOMPRESSED_BYTES:
                raise ExtractionLimitError("the spreadsheet expands beyond the size limit")
    except ExtractionError:
        raise
    except (zipfile.BadZipFile, zipfile.LargeZipFile, EOFError, OSError):
        raise ExtractionError("the spreadsheet is corrupt or unreadable") from None

    workbook = None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # openpyxl warns about styles/extensions it doesn't support
            workbook = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
            cells = _CellBudget()
            sheets = [_build_sheet(ws.title, _xlsx_rows(ws, cells), trim_columns=True)
                      for ws in workbook.worksheets]
    except ExtractionError:
        raise
    except _XLSX_ERRORS:
        raise ExtractionError("the spreadsheet is corrupt or unreadable") from None
    finally:
        if workbook is not None:
            workbook.close()  # read-only mode keeps the zip open
    return _tabular_result("xlsx", sheets)


def _xls_value(cell, datemode: int) -> CellValue:
    kind = cell.ctype
    if kind in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK, xlrd.XL_CELL_ERROR):
        return None
    if kind == xlrd.XL_CELL_BOOLEAN:
        return bool(cell.value)
    if kind == xlrd.XL_CELL_DATE:
        try:
            return xlrd.xldate_as_datetime(cell.value, datemode).isoformat()
        except (xlrd.xldate.XLDateError, ValueError, OverflowError):
            return cell.value
    if kind == xlrd.XL_CELL_NUMBER:
        value = cell.value
        return int(value) if isinstance(value, float) and value.is_integer() else value
    return cell.value


_XLS_ERRORS = (
    xlrd.XLRDError, CompDocError, struct.error, EOFError, AssertionError, IndexError, KeyError,
    UnicodeDecodeError, ValueError, TypeError, OverflowError,
)


def extract_xls(data: bytes) -> ExtractionResult:
    """Legacy BIFF workbooks with xlrd 2.x (FR-6.3)."""
    book = None
    try:
        # logfile: xlrd prints parser warnings; discard them rather than write to stdout.
        book = xlrd.open_workbook(file_contents=data, on_demand=True, logfile=io.StringIO())
        cells = _CellBudget()
        sheets = []
        for index in range(book.nsheets):
            sheet = book.sheet_by_index(index)
            cells.add(sheet.nrows * sheet.ncols)
            rows = ([_xls_value(cell, book.datemode) for cell in sheet.row(r)] for r in range(sheet.nrows))
            sheets.append(_build_sheet(sheet.name, rows, trim_columns=True))
            book.unload_sheet(index)
    except ExtractionError:
        raise
    except _XLS_ERRORS:
        raise ExtractionError("the spreadsheet is corrupt or unreadable") from None
    finally:
        if book is not None:
            book.release_resources()
    return _tabular_result("xls", sheets)


def _csv_dialect(sample: str) -> type[csv.Dialect] | csv.Dialect:
    """Sniff the delimiter. The Sniffer gives up on ragged files; then use the delimiter that is most
    common in the header line, and ``,`` if there is none."""
    try:
        return csv.Sniffer().sniff(sample, delimiters=CSV_DELIMITERS)
    except csv.Error:
        pass
    header = sample.split("\n", 1)[0]
    counts = {d: header.count(d) for d in CSV_DELIMITERS}
    best = max(counts, key=counts.get)
    if counts[best] == 0 or best == ",":
        return csv.excel

    class _Detected(csv.excel):
        delimiter = best

    return _Detected


def _csv_rows(text: str, dialect, cells: _CellBudget) -> Iterator[list[CellValue]]:
    for row in csv.reader(io.StringIO(text), dialect):
        cells.add(max(len(row), 1))
        yield list(row)


def extract_csv(data: bytes, sheet_name: str = "Sheet1") -> ExtractionResult:
    """Delimiter detected from the first 64 KB; values stay strings; ragged rows kept (FR-6.4)."""
    text = _decode_text(data)
    dialect = _csv_dialect(text[:CSV_SNIFF_BYTES])
    try:
        sheet = _build_sheet(sheet_name, _csv_rows(text, dialect, _CellBudget()), trim_columns=False)
    except csv.Error:
        raise ExtractionError("the CSV is malformed") from None
    return _tabular_result("csv", [sheet])


def extract_txt(data: bytes) -> ExtractionResult:
    """Decoded text with line endings normalised to ``\\n`` (FR-6.5)."""
    text = _decode_text(data).replace("\r\n", "\n").replace("\r", "\n")
    _CharBudget().add(text)
    return ExtractionResult(file_type="txt", text=text)


def extract(extension: str, data: bytes, filename: str = "") -> ExtractionResult:
    """Pick the extractor for ``extension`` (``".pdf"``, ...). ``filename`` names the CSV sheet."""
    if extension == ".pdf":
        return extract_pdf(data)
    if extension == ".xlsx":
        return extract_xlsx(data)
    if extension == ".xls":
        return extract_xls(data)
    if extension == ".csv":
        stem = filename.rsplit(".", 1)[0] if "." in filename else filename
        return extract_csv(data, sheet_name=stem or "Sheet1")
    if extension == ".txt":
        return extract_txt(data)
    raise ExtractionError(f"no extractor for {extension}")
