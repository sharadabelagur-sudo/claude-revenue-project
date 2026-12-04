"""Unit tests for row formatting and grouping (spec 08 FR-3). Pure functions, no I/O."""

import pytest

from src.utils.row_chunker import RowGroup, chunk_header, chunk_text, format_row, format_value, group_rows

COLUMNS = ["Name", "Email", "Amount"]


# ----------------------------------------------------------------------------- format_value


@pytest.mark.parametrize(("value", "expected"), [
    (None, ""),
    ("", ""),
    ("   \t\n", ""),
    (True, "true"),
    (False, "false"),
    (120.0, "120"),
    (-3.0, "-3"),
    (0.5, "0.5"),
    (455.25, "455.25"),
    (0, "0"),
    (42, "42"),
    ("2024-01-15T00:00:00", "2024-01-15T00:00:00"),
    ("  line one\n\nline\ttwo \r\n three ", "line one line two three"),
    (float("nan"), "nan"),
    (float("inf"), "inf"),
])
def test_format_value(value, expected: str) -> None:
    assert format_value(value) == expected


# ----------------------------------------------------------------------------- format_row


def test_format_row_in_column_order() -> None:
    assert format_row(COLUMNS, ["Alice Smith", "alice@example.com", 1200], 1) == \
        "Row 1: Name: Alice Smith | Email: alice@example.com | Amount: 1200"


def test_format_row_skips_empty_cells() -> None:
    assert format_row(COLUMNS, ["Bob", None, "  "], 2) == "Row 2: Name: Bob"
    assert format_row(COLUMNS, [None, "", 80], 3) == "Row 3: Amount: 80"


def test_format_row_all_empty_is_none() -> None:
    assert format_row(COLUMNS, [None, "", " \n "], 4) is None
    assert format_row(COLUMNS, [], 5) is None


def test_format_row_ragged() -> None:
    assert format_row(COLUMNS, ["A", "a@x", 1, "extra", None, "more"], 1) == \
        "Row 1: Name: A | Email: a@x | Amount: 1 | column_4: extra | column_6: more"
    assert format_row(COLUMNS, ["Short"], 2) == "Row 2: Name: Short"


def test_format_row_collapses_column_whitespace_and_multiline_values() -> None:
    assert format_row(["Long\nName"], ["a\nb"], 1) == "Row 1: Long Name: a b"


def test_format_row_bools_and_floats() -> None:
    assert format_row(["Won", "Total"], [True, 120.0], 7) == "Row 7: Won: true | Total: 120"


# ----------------------------------------------------------------------------- chunk_header


def test_chunk_header_csv_has_no_sheet() -> None:
    assert chunk_header("leads.csv", "csv", "leads", 1, 10) == "File: leads.csv | Rows 1-10"


@pytest.mark.parametrize("file_type", ["xlsx", "xls"])
def test_chunk_header_spreadsheet_has_sheet(file_type: str) -> None:
    assert chunk_header("q3.xlsx", file_type, "Pipeline", 11, 20) == "File: q3.xlsx | Sheet: Pipeline | Rows 11-20"


def test_chunk_text() -> None:
    assert chunk_text("H", ["a", "b"]) == "H\na\nb"


# ----------------------------------------------------------------------------- group_rows


def rows(count: int) -> list[list]:
    return [[f"n{i}", f"e{i}", i] for i in range(1, count + 1)]


@pytest.mark.parametrize(("count", "expected"), [
    (0, []),
    (1, [(1, 1, 1)]),
    (10, [(1, 10, 10)]),
    (11, [(1, 10, 10), (11, 11, 1)]),
    (25, [(1, 10, 10), (11, 20, 10), (21, 25, 5)]),
])
def test_group_rows_sizes(count: int, expected: list[tuple[int, int, int]]) -> None:
    groups = group_rows(COLUMNS, rows(count), 10)
    assert [(g.row_start, g.row_end, g.row_count) for g in groups] == expected
    assert all(g.row_count == len(g.lines) == len(g.row_numbers) for g in groups)


def test_group_rows_skips_empty_rows() -> None:
    data = rows(12)
    data.insert(3, [None, "", None])
    data.insert(0, ["", "", ""])
    groups = group_rows(COLUMNS, data, 10)
    assert [g.row_count for g in groups] == [10, 2]
    assert groups[0].row_start == 2  # row 1 is empty
    assert groups[0].row_end - groups[0].row_start + 1 > groups[0].row_count
    assert 1 not in groups[0].row_numbers and 5 not in groups[0].row_numbers
    assert sum(g.row_count for g in groups) == 12


def test_group_rows_no_columns_is_empty() -> None:
    assert group_rows([], rows(3), 10) == []


def test_group_rows_only_empty_rows() -> None:
    assert group_rows(COLUMNS, [[None, None, None], ["", " ", None]], 10) == []


def test_group_rows_lines_are_formatted_rows() -> None:
    group = group_rows(COLUMNS, rows(2), 10)[0]
    assert isinstance(group, RowGroup)
    assert group.lines == ["Row 1: Name: n1 | Email: e1 | Amount: 1", "Row 2: Name: n2 | Email: e2 | Amount: 2"]
    assert group.row_numbers == (1, 2)
