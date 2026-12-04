"""Spec 12 §7.2: result serialiser (FR-9.1)."""

import json

from neo4j.time import Date

from src.utils.graph_query import MAX_RESULT_CHARS, serialise_records

COLUMNS = {"c0": "reason", "c1": "lost_deals"}


def test_ut_gres_01_alias_restore() -> None:
    result = serialise_records([{"c0": "Price", "c1": 3}], COLUMNS)
    assert result.text == '{"reason": "Price", "lost_deals": 3}'
    assert result.rows == 1 and result.truncated is False


def test_ut_gres_02_multiple_rows() -> None:
    result = serialise_records([{"c0": f"r{i}", "c1": i} for i in range(3)], COLUMNS)
    assert [json.loads(line)["reason"] for line in result.text.split("\n")] == ["r0", "r1", "r2"]
    assert result.rows == 3


def test_ut_gres_03_value_types() -> None:
    record = {"c0": None, "c1": True, "c2": 1.5, "c3": [1, [2, Date(2026, 1, 2)]], "c4": Date(2026, 1, 2),
              "c5": {"k": Date(2026, 1, 2)}}
    row = json.loads(serialise_records([record], {}).text)
    assert row == {"c0": None, "c1": True, "c2": 1.5, "c3": [1, [2, "2026-01-02"]], "c4": "2026-01-02",
                   "c5": {"k": "2026-01-02"}}


def test_ut_gres_04_unicode() -> None:
    assert "Zürich" in serialise_records([{"c0": "Zürich"}], COLUMNS).text


def test_ut_gres_05_truncation() -> None:
    records = [{"c0": "x" * 20, "c1": i} for i in range(10)]
    result = serialise_records(records, COLUMNS, max_chars=100)
    assert result.truncated is True and len(result.text) <= 100
    assert result.rows == len(result.text.split("\n")) and 0 < result.rows < 10


def test_ut_gres_06_first_row_too_large() -> None:
    result = serialise_records([{"c0": "x" * 200}], COLUMNS, max_chars=100)
    assert (result.text, result.rows, result.truncated) == ("", 0, True)


def test_ut_gres_07_empty() -> None:
    result = serialise_records([], COLUMNS)
    assert (result.text, result.rows, result.truncated) == ("", 0, False)
    assert MAX_RESULT_CHARS == 8000
