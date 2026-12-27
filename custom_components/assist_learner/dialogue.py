"""Understand short answers to our own questions."""

import re

from .normalize import normalize_text

YES, NO, CANCEL = "yes", "no", "cancel"

_YES = frozenset(
    "yes yeah yep yup sure ok okay please do it that's right correct absolutely definitely "
    "go ahead of course save remember that one".split()
)
_YES_CORE = frozenset("yes yeah yep yup sure ok okay correct absolutely definitely right".split())
_YES_PHRASES = frozenset({"go ahead", "do it", "please do", "of course", "that's right", "that one", "save it", "remember it"})
_NO = re.compile(r"^(?:no|nope|nah|not that one|not that|wrong one|wrong)\b(?: (?:thanks|thank you))?")
_CANCEL = re.compile(
    r"^(?:no )?(?:cancel(?: (?:that|it))?|never ?mind|forget (?:it|that|about it)|stop(?: it)?|leave it|don't bother)$"
)
_LEAD_IN = re.compile(r"^(?:i (?:meant|mean|said|want)|it's|its|it is|make it|try|actually|the one called)\b ?")
_WAKE_WORD = re.compile(r"^(?:alexa|echo|computer|amazon|ok nabu|okay nabu|hey (?:jarvis|mycroft|nabu))\b[\s,.!]*", re.I)


def strip_wake_word(text: str) -> str:
    """Drop a wake word that a satellite left at the start."""
    return _WAKE_WORD.sub("", text).strip() or text


def parse_reply(raw: str) -> tuple[str | None, str]:
    """Return (yes, no, cancel or None, what else was said)."""
    text = normalize_text(strip_wake_word(raw))
    if _CANCEL.match(text):
        return CANCEL, ""
    words = text.split()
    if text in _YES_PHRASES or (
        0 < len(words) <= 5 and words[0] in _YES_CORE and all(word in _YES for word in words)
    ):
        return YES, ""
    if match := _NO.match(text):
        rest = text[match.end() :].strip()
        if _CANCEL.match(rest):
            return CANCEL, ""
        return NO, _LEAD_IN.sub("", rest).strip()
    return None, _LEAD_IN.sub("", text).strip()
