"""Real sample files for the upload API tests (spec 06 §7), built in memory.

XLS can't be written by xlrd, so ``tests/fixtures/sample.xls`` is checked in (sheets ``Sales`` with
a header + 3 rows including dates and booleans, and ``Notes`` with 1 row).
"""

import base64
import io
from datetime import datetime
from pathlib import Path

import openpyxl
import pymupdf

XLS_FIXTURE = Path(__file__).parent / "fixtures" / "sample.xls"
SENTINEL = "UPLOAD-CONTENT-SENTINEL-91c2"  # planted in sample content; must never reach logs


def pdf_bytes(pages: list[str] | None = None, *, password: str | None = None) -> bytes:
    pages = [f"Page one {SENTINEL}", "Page two text"] if pages is None else pages
    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page()
        if text:
            page.insert_text((72, 72), text)
    if password:
        data = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw=password, owner_pw=password + "o")
    else:
        data = doc.tobytes()
    doc.close()
    return data


def xlsx_bytes(sheets: dict[str, list[list]] | None = None) -> bytes:
    """Two sheets: a formula with a cached value, a date, blank and duplicate headers, trailing blanks.

    With ``sheets`` (name -> rows, header first), a plain workbook with exactly those sheets instead.
    """
    if sheets is not None:
        workbook = openpyxl.Workbook()
        workbook.remove(workbook.active)
        for name, rows in sheets.items():
            worksheet = workbook.create_sheet(name)
            for row in rows:
                worksheet.append(row)
        buffer = io.BytesIO()
        workbook.save(buffer)
        return buffer.getvalue()
    workbook = openpyxl.Workbook()
    sales = workbook.active
    sales.title = "Sales"
    sales.append(["Region", "Amount", "Total", None, "Amount"])
    sales.append(["North", 10, "=B2*2", datetime(2024, 1, 15), SENTINEL])
    sales.append(["South", 5, "=B3*2", datetime(2024, 2, 1), "x"])
    sales.append([None, None, None, None, None])  # trailing empty row
    notes = workbook.create_sheet("Notes")
    notes.append(["Note"])
    notes.append(["hello"])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return _with_cached_formula_values(buffer.getvalue(), {"C2": 20, "C3": 10})


def _with_cached_formula_values(data: bytes, values: dict[str, int]) -> bytes:
    """openpyxl writes formulas without cached results (Excel computes them). Add them, as Excel would."""
    import re
    import zipfile

    source = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        for info in source.infolist():
            content = source.read(info.filename)
            if info.filename == "xl/worksheets/sheet1.xml":
                text = content.decode()
                for ref, value in values.items():
                    text = re.sub(rf'(<c r="{ref}"[^>]*>)(<f>[^<]*</f>)(<v>\s*</v>|<v/>)?',
                                  rf"\1\2<v>{value}</v>", text)
                content = text.encode()
            target.writestr(info, content)
    return out.getvalue()


def xls_bytes() -> bytes:
    return XLS_FIXTURE.read_bytes()


def csv_bytes(rows: list[list] | None = None, header: list[str] | None = None) -> bytes:
    """The default 3-row sample, or ``header`` (default ``name,email,score``) followed by ``rows``."""
    if rows is None and header is None:
        return (f"name,email,score\nAda,ada@example.com,90\nBob,bob@example.com,{SENTINEL}\n"
                "Cy,cy@example.com,70\n").encode()
    import csv
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(header or ["name", "email", "score"])
    writer.writerows(rows or [])
    return buffer.getvalue().encode()


def numbered_rows(count: int, start: int = 1) -> list[list]:
    """``count`` rows for the ``name,email,score`` header: ``user<n>``, ``user<n>@example.com``, ``n``."""
    return [[f"user{n}", f"user{n}@example.com", n] for n in range(start, start + count)]


def txt_bytes() -> bytes:
    return f"Hello\r\nWorld {SENTINEL}\r\ncafé\n".encode()


def png_bytes() -> bytes:
    return b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + b"\x00" * 32


def file_item(filename: str, data: bytes, *, content_type: str = "", size: int | None = None) -> dict:
    """One ``files[]`` entry of the request body (spec 06 §3.1)."""
    return {
        "filename": filename,
        "content_type": content_type,
        "size": len(data) if size is None else size,
        "content": base64.b64encode(data).decode("ascii"),
    }
