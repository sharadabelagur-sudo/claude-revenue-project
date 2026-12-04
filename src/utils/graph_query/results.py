"""Result serialiser (spec 12 FR-9.1, step 8): Neo4j records -> JSON lines for the answer LLM.

Restores the DSL aliases (the Cypher only has ``c0…``), makes every value JSON-safe and caps the text at
``max_chars``, stopping before the first line that would overflow.
"""

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

MAX_RESULT_CHARS = 8000


@dataclass(frozen=True)
class SerialisedResult:
    text: str
    rows: int
    truncated: bool


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Mapping):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return str(value)  # Neo4j temporal / spatial types


def serialise_records(records: Iterable[Mapping[str, Any]], columns: Mapping[str, str], *,
                      max_chars: int = MAX_RESULT_CHARS) -> SerialisedResult:
    lines: list[str] = []
    size = 0
    truncated = False
    for record in records:
        row = {columns.get(key, key): _json_safe(value) for key, value in record.items()}
        line = json.dumps(row, ensure_ascii=False, sort_keys=False)
        added = len(line) + (1 if lines else 0)  # the newline separator
        if size + added > max_chars:
            truncated = True
            break
        lines.append(line)
        size += added
    return SerialisedResult("\n".join(lines), len(lines), truncated)
