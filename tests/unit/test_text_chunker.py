"""Unit tests for token-aware splitting (spec 07 FR-3). Pure: no mocks."""

import random

import pytest
import tiktoken

from src.utils.text_chunker import TOKEN_ENCODING, TextChunk, count_tokens, split_text
from tests.chunking_fakes import long_text

ENCODING = tiktoken.get_encoding(TOKEN_ENCODING)


def _no_punctuation(words: int) -> str:
    rng = random.Random(3)
    vocab = "alpha beta gamma delta café 用户 data-driven insight".split()
    return " ".join(rng.choice(vocab) for _ in range(words))


TEXTS = {
    "paragraphs": long_text(400, seed=1),
    "lines": "\n".join(long_text(1, seed=i) for i in range(200)),
    "no_punctuation": _no_punctuation(2500),
    "huge_word": "x" * 3000 + " then a short tail.",
    "special_tokens": "Hello <|endoftext|> world. " * 60,
    "cjk": "数据驱动的决策。" * 400,
}


def assert_valid(text: str, chunks: list[TextChunk], max_tokens: int) -> None:
    for chunk in chunks:
        assert text[chunk.start:chunk.end] == chunk.text
        assert chunk.text == chunk.text.strip() and chunk.text
        assert chunk.token_count == count_tokens(chunk.text)
        assert chunk.token_count <= max_tokens
    assert all(a.start < b.start for a, b in zip(chunks, chunks[1:]))


@pytest.mark.parametrize("text", ["plain ascii", "café crème", "用户数据", "a <|endoftext|> b", ""])
def test_count_tokens_matches_tiktoken(text: str) -> None:
    assert count_tokens(text) == len(ENCODING.encode(text, disallowed_special=()))


@pytest.mark.parametrize("text", ["", "   ", "\n\n \t\n"])
def test_empty_or_whitespace_gives_no_chunks(text: str) -> None:
    assert split_text(text, 100) == []


def test_short_text_is_one_chunk() -> None:
    assert split_text("  Hello there. General Kenobi.  ", 500) == [
        TextChunk("Hello there. General Kenobi.", count_tokens("Hello there. General Kenobi."), 2, 30)]


@pytest.mark.parametrize("name", sorted(TEXTS))
@pytest.mark.parametrize(("max_tokens", "overlap"), [(500, 0), (100, 20), (100, 0)])
def test_limits_offsets_and_fill_rule(name: str, max_tokens: int, overlap: int) -> None:
    text = TEXTS[name]
    chunks = split_text(text, max_tokens, overlap)
    assert chunks
    assert_valid(text, chunks, max_tokens)
    # Fill rule: every chunk but the last holds at least half the limit.
    assert all(c.token_count * 2 >= max_tokens for c in chunks[:-1])


@pytest.mark.parametrize("name", sorted(TEXTS))
def test_without_overlap_chunks_cover_all_text_once(name: str) -> None:
    text = TEXTS[name]
    chunks = split_text(text, 100)
    assert all(a.end <= b.start for a, b in zip(chunks, chunks[1:]))
    rebuilt = "".join(c.text for c in chunks)
    assert "".join(rebuilt.split()) == "".join(text.split())


def test_overlap_repeats_trailing_sentences_within_budget() -> None:
    text = long_text(120, seed=5)
    chunks = split_text(text, 100, 20)
    overlaps = 0
    for previous, current in zip(chunks, chunks[1:]):
        if current.start < previous.end:
            overlaps += 1
            shared = text[current.start:previous.end].strip()
            assert count_tokens(shared) <= 20 + 1  # whole sentences, counted per unit
    assert overlaps > 0


def test_no_overlap_when_last_sentence_is_too_long() -> None:
    sentence = "word " * 30  # ~30 tokens, longer than the 10-token overlap
    text = ". ".join(sentence.strip() for _ in range(10)) + "."
    chunks = split_text(text, 70, 10)
    assert all(a.end <= b.start for a, b in zip(chunks, chunks[1:]))


def test_chunks_end_on_sentence_boundaries() -> None:
    text = long_text(200, seed=9)
    chunks = split_text(text, 500)
    assert all(c.text.endswith(".") for c in chunks)


def test_huge_word_is_cut_into_token_slices() -> None:
    chunks = split_text("y" * 5000, 100)
    assert len(chunks) > 1
    assert "".join(c.text for c in chunks) == "y" * 5000
    assert all(c.token_count <= 100 for c in chunks)


def test_special_token_text_is_not_rejected() -> None:
    assert split_text("<|endoftext|> secret.", 100)[0].text == "<|endoftext|> secret."


def test_invalid_max_tokens() -> None:
    with pytest.raises(ValueError):
        split_text("text", 0)
