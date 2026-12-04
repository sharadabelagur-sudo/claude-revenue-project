"""Token-aware text splitting for parent-child chunking (spec 07 FR-3).

Pure functions: no logging, no disk, no network (apart from tiktoken downloading its encoding file the
first time it is used, FR-9.3). Text is cut into *units* (sentences, or smaller pieces for very long
sentences) that cover the input exactly, and units are packed into chunks of at most ``max_tokens``.
"""

import re
from collections import deque
from dataclasses import dataclass
from functools import cache

import tiktoken

TOKEN_ENCODING = "cl100k_base"  # tokenizer of text-embedding-3-small/large and ada-002

# Unit boundaries: line breaks (with the whitespace around them) and whitespace after . ! ?
# The matched whitespace stays at the end of the preceding unit, so units join back to the input.
_BOUNDARY = re.compile(r"\s*\n\s*|(?<=[.!?])\s+")
_WORD = re.compile(r"\s*\S+\s*")
# A cl100k token is almost never longer than this many characters; it bounds the binary search window.
_MAX_CHARS_PER_TOKEN = 32


@dataclass(frozen=True)
class TextChunk:
    text: str          # stripped of leading/trailing whitespace
    token_count: int   # exact count of ``text`` with TOKEN_ENCODING
    start: int         # offset of text[0] in the input string
    end: int           # offset just past text[-1] in the input string (input[start:end] == text)


@dataclass(frozen=True)
class _Unit:
    start: int
    end: int
    tokens: int  # tokens of the stripped unit text; 0 for whitespace-only units


@cache
def _encoding() -> tiktoken.Encoding:
    return tiktoken.get_encoding(TOKEN_ENCODING)


def count_tokens(text: str) -> int:
    """Exact token count. Special-token text such as ``<|endoftext|>`` is counted as plain text."""
    if not text:
        return 0
    return len(_encoding().encode(text, disallowed_special=()))


def _span_tokens(text: str, start: int, end: int) -> int:
    return count_tokens(text[start:end].strip())


# --------------------------------------------------------------------------- units


def _longest_fit(text: str, start: int, end: int, budget: int) -> int:
    """Largest ``stop`` in ``(start, end]`` with ``text[start:stop]`` within ``budget`` tokens.

    Always returns at least ``start + 1`` so the caller makes progress.
    """
    lo, hi = start + 1, min(end, start + max(budget, 1) * _MAX_CHARS_PER_TOKEN)
    best = lo
    while lo <= hi:
        mid = (lo + hi) // 2
        if _span_tokens(text, start, mid) <= budget:
            best, lo = mid, mid + 1
        else:
            hi = mid - 1
    return best


def _char_slices(text: str, start: int, end: int, max_tokens: int) -> list[_Unit]:
    """A word longer than ``max_tokens`` (a URL, a base64 blob) cut into pieces that fit."""
    units = []
    position = start
    while position < end:
        stop = _longest_fit(text, position, end, max_tokens)
        units.append(_Unit(position, stop, _span_tokens(text, position, stop)))
        position = stop
    return units


def _split_span(text: str, start: int, end: int, max_tokens: int) -> list[_Unit]:
    """One span as a unit if it fits, otherwise as words, otherwise as character slices."""
    tokens = _span_tokens(text, start, end)
    if tokens <= max_tokens:
        return [_Unit(start, end, tokens)]
    units: list[_Unit] = []
    for match in _WORD.finditer(text, start, end):
        word_tokens = _span_tokens(text, match.start(), match.end())
        if word_tokens <= max_tokens:
            units.append(_Unit(match.start(), match.end(), word_tokens))
        else:
            units.extend(_char_slices(text, match.start(), match.end(), max_tokens))
    return units


def _units(text: str, max_tokens: int) -> list[_Unit]:
    """Sentence-level units covering ``text`` exactly, each within ``max_tokens`` (FR-3.2)."""
    units: list[_Unit] = []
    previous = 0
    for match in _BOUNDARY.finditer(text):
        if match.end() > previous:
            units.extend(_split_span(text, previous, match.end(), max_tokens))
            previous = match.end()
    if previous < len(text):
        units.extend(_split_span(text, previous, len(text), max_tokens))
    return units


def _split_to_fit(text: str, unit: _Unit, room: int, max_tokens: int) -> tuple[_Unit, list[_Unit]] | None:
    """Fill rule (FR-3.3): the longest word-level head of ``unit`` within ``room`` tokens, and the rest."""
    if room <= 0:
        return None
    word_ends = [m.end() for m in _WORD.finditer(text, unit.start, unit.end)][:-1]
    stop = None
    lo, hi = 0, len(word_ends) - 1
    while lo <= hi:
        mid = (lo + hi) // 2
        if _span_tokens(text, unit.start, word_ends[mid]) <= room:
            stop, lo = word_ends[mid], mid + 1
        else:
            hi = mid - 1
    if stop is None:  # not even the first word fits: cut it by characters
        stop = _longest_fit(text, unit.start, unit.end, room)
        if stop >= unit.end or _span_tokens(text, unit.start, stop) > room:
            return None
    head = _Unit(unit.start, stop, _span_tokens(text, unit.start, stop))
    if head.tokens == 0:
        return None
    return head, _split_span(text, stop, unit.end, max_tokens)


# --------------------------------------------------------------------------- packing


def _make_chunk(text: str, start: int, end: int) -> TextChunk | None:
    raw = text[start:end]
    left = len(raw) - len(raw.lstrip())
    right = len(raw.rstrip())
    if right <= left:
        return None
    body = raw[left:right]
    return TextChunk(text=body, token_count=count_tokens(body), start=start + left, end=start + right)


def _close(text: str, current: list[_Unit], overlap_units: int, max_tokens: int,
           queue: deque[_Unit]) -> tuple[TextChunk | None, list[_Unit]]:
    """Build the chunk; enforce the hard limit with an exact recount (FR-3.3)."""
    while True:
        chunk = _make_chunk(text, current[0].start, current[-1].end)
        if chunk is None or chunk.token_count <= max_tokens or len(current) == 1:
            return chunk, current
        if len(current) > overlap_units + 1:
            queue.appendleft(current.pop())  # the newest unit moves to the next chunk
        else:
            current.pop(0)  # drop overlap; it is already in the previous chunk
            overlap_units -= 1


def _overlap(current: list[_Unit], overlap_tokens: int) -> list[_Unit]:
    """Trailing whole units of the closed chunk within ``overlap_tokens`` (FR-3.4), never all of it."""
    kept: list[_Unit] = []
    total = 0
    for unit in reversed(current):
        if len(kept) == len(current) - 1 or total + unit.tokens > overlap_tokens:
            break
        kept.insert(0, unit)
        total += unit.tokens
    return kept


def split_text(text: str, max_tokens: int, overlap_tokens: int = 0) -> list[TextChunk]:
    """Split ``text`` into chunks of at most ``max_tokens`` tokens, ending on sentence boundaries.

    Every chunk except the last holds at least half of ``max_tokens`` (fill rule). With
    ``overlap_tokens``, each chunk starts with the trailing sentences of the previous one.
    """
    if max_tokens < 1:
        raise ValueError("max_tokens must be at least 1")
    overlap_tokens = max(0, min(overlap_tokens, max_tokens // 2))
    if not text or not text.strip():
        return []

    queue: deque[_Unit] = deque(_units(text, max_tokens))
    chunks: list[TextChunk] = []
    current: list[_Unit] = []
    current_tokens = 0
    overlap_units = 0

    while queue or len(current) > overlap_units:
        if not queue:  # end of text: close the last chunk (_close may hand units back to the queue)
            chunk, closed = _close(text, current, overlap_units, max_tokens, queue)
            if chunk is not None:
                chunks.append(chunk)
            current = _overlap(closed, overlap_tokens) if overlap_tokens and queue else []
            current_tokens = sum(u.tokens for u in current)
            overlap_units = len(current)
            continue

        unit = queue.popleft()
        if not current and unit.tokens == 0:
            continue  # whitespace never starts a chunk
        if current and len(current) == overlap_units and current_tokens + unit.tokens > max_tokens:
            current, current_tokens, overlap_units = [], 0, 0  # overlap would leave no room: drop it
        if not current or current_tokens + unit.tokens <= max_tokens:
            current.append(unit)
            current_tokens += unit.tokens
            continue

        if current_tokens * 2 < max_tokens:  # fill rule: top up with the start of the next unit
            split = _split_to_fit(text, unit, max_tokens - current_tokens, max_tokens)
            if split is not None:
                head, rest = split
                current.append(head)
                queue.extendleft(reversed(rest))
                unit = None
        if unit is not None:
            queue.appendleft(unit)

        chunk, closed = _close(text, current, overlap_units, max_tokens, queue)
        if chunk is not None:
            chunks.append(chunk)
        current = _overlap(closed, overlap_tokens) if overlap_tokens else []
        current_tokens = sum(u.tokens for u in current)
        overlap_units = len(current)

    return chunks
