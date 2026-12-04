"""Row formatting and grouping for CSV / XLS / XLSX files (spec 08 FR-3, used by spec 09 FR-4.3).

Pure functions: no logging, no disk, no network, and they never raise on any ``CellValue`` (FR-3.7).
Each data row becomes one ``Row n: Col: value | Col: value`` line; lines are grouped ``rows_per_chunk``
at a time per sheet. Token limits are applied by ``KnowledgeGraphService``, which has the tokenizer.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from src.utils.file_extractors import CellValue

PAIR_SEPARATOR = " | "
_WHITESPACE = re.compile(r"\s+")


@dataclass(frozen=True)
class RowGroup:
    lines: list[str]            # formatted rows, in order
    row_start: int              # 1-based data-row number of the first row in the group
    row_end: int                # 1-based data-row number of the last row in the group
    row_count: int              # == len(lines)
    row_numbers: tuple[int, ...] = ()  # data-row number of each line (lets a group be re-packed)


def _collapse(text: str) -> str:
    return _WHITESPACE.sub(" ", text).strip()


def format_value(value: CellValue) -> str:
    """FR-3.1: one cell as single-line text; ``""`` for an empty cell."""
    if value is None:
        return ""
    if isinstance(value, bool):  # before int: bool is an int
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return _collapse(str(value))


def format_row(columns: Sequence[str], row: Sequence[CellValue], row_number: int) -> str | None:
    """FR-3.2: ``Row n: Col: value | …``; empty cells left out; ``None`` if every cell is empty."""
    pairs = []
    for position, value in enumerate(row):
        text = format_value(value)
        if not text:
            continue
        key = columns[position] if position < len(columns) else f"column_{position + 1}"
        pairs.append(f"{_collapse(key)}: {text}")
    if not pairs:
        return None
    return f"Row {row_number}: {PAIR_SEPARATOR.join(pairs)}"


def chunk_header(filename: str, file_type: str, sheet_name: str, row_start: int, row_end: int) -> str:
    """FR-3.3: first line of every chunk. A CSV's only sheet is the file stem, so it is left out."""
    rows = f"Rows {row_start}-{row_end}"
    if file_type == "csv":
        return f"File: {filename}{PAIR_SEPARATOR}{rows}"
    return f"File: {filename}{PAIR_SEPARATOR}Sheet: {_collapse(sheet_name)}{PAIR_SEPARATOR}{rows}"


def chunk_text(header: str, lines: Sequence[str]) -> str:
    """FR-3.5."""
    return header + "\n" + "\n".join(lines)


def make_group(numbered: Sequence[tuple[int, str]]) -> RowGroup:
    """A group from ``(row_number, line)`` pairs, in order (at least one)."""
    return RowGroup(
        lines=[line for _, line in numbered],
        row_start=numbered[0][0],
        row_end=numbered[-1][0],
        row_count=len(numbered),
        row_numbers=tuple(number for number, _ in numbered),
    )


def group_rows(columns: Sequence[str], rows: Sequence[Sequence[CellValue]], rows_per_chunk: int) -> list[RowGroup]:
    """FR-3.4: groups of ``rows_per_chunk`` non-empty rows; the last holds the remainder."""
    if not columns or rows_per_chunk < 1:
        return []
    groups: list[RowGroup] = []
    current: list[tuple[int, str]] = []
    for number, row in enumerate(rows, start=1):
        line = format_row(columns, row, number)
        if line is None:
            continue
        current.append((number, line))
        if len(current) == rows_per_chunk:
            groups.append(make_group(current))
            current = []
    if current:
        groups.append(make_group(current))
    return groups
