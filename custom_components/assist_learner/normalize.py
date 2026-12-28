"""Utterance normalization."""

import re

TEMPLATE_CHARS = frozenset("[](){}<>|")
MIN_WORDS = 3
STOP_PHRASES = frozenset(
    {
        "yes",
        "no",
        "ok",
        "okay",
        "do it",
        "yes please",
        "no thanks",
        "go ahead",
        "sure",
        "thanks",
        "thank you",
        "never mind",
        "cancel",
        "stop",
        "that's right",
        "that is right",
        "do that",
        "yes do it",
        "please do",
    }
)

_NUMBER = re.compile(r"^\d+(?:\.\d+)?$")


class NormalizationError(ValueError):
    """The utterance can't become a sentence."""


def normalize_text(raw: str) -> str:
    """Reduce an utterance to lowercase words, apostrophes, and plain numbers."""
    text = raw.lower().replace("\u2019", "'")
    text = re.sub(r"(\d)\s*%", r"\1 percent ", text)
    text = re.sub(r"(\d)\s*\u00b0\s*[fc]?\b", r"\1 degrees ", text)
    text = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", text)
    text = re.sub(r"[^\w\s'.]", " ", text)
    text = re.sub(r"(?<!\w)'|'(?!\w)", " ", text)
    return " ".join(text.split())


def check_utterance(raw: str, min_words: int = MIN_WORDS) -> str:
    """Return the normalized utterance, or raise if it can't be learned."""
    if any(char in TEMPLATE_CHARS for char in raw):
        raise NormalizationError("utterance contains sentence-template characters")
    text = normalize_text(raw)
    if text in STOP_PHRASES:
        raise NormalizationError("utterance is a stop phrase")
    if len(text.split()) < min_words:
        raise NormalizationError(f"utterance has fewer than {min_words} words")
    return text


def is_number(token: str) -> bool:
    """Return True for a plain integer or decimal token."""
    return bool(_NUMBER.match(token))


def contains_phrase(text: str, phrase: str) -> bool:
    """Return True if the normalized phrase appears in text on word boundaries."""
    phrase = normalize_text(phrase)
    if not phrase:
        return False
    return f" {phrase} " in f" {text} "


_BARE_CHANGE = re.compile(r"\b(dim|brighten)\b")
_ABSOLUTE = re.compile(
    r"\d|\b(half|halfway|quarter|third|full|fully|max|maximum|min|minimum|lowest|highest|"
    r"candlelight|daylight|one|two|three|five|ten|twenty|thirty|forty|fifty|sixty|seventy|"
    r"eighty|ninety|hundred)\b"
)
_TO_VALUE = re.compile(r"\bto \S*(?:\d|half|quarter|full|max|min|ten|ty\b|hundred)")


def is_relative(text: str) -> bool:
    """Whether a normalized request asks for a change from the current value."""
    if _TO_VALUE.search(text):
        return False
    if re.search(r"\b(warmer|cooler|colder|brighter|dimmer|darker)\b", text):
        return True
    return bool(_BARE_CHANGE.search(text)) and not _ABSOLUTE.search(text)
