"""Understand short answers to our own questions."""

import re

from .normalize import normalize_text

YES, NO, CANCEL = "yes", "no", "cancel"

_YES = re.compile(r"^(?:yes|yeah|yep|yup|sure|ok|okay|correct|absolutely|definitely|right|exactly)\b")
_YES_PHRASES = re.compile(
    r"^(?:go ahead|do it|please do|of course|that's right|that is right|that one|save it|"
    r"remember it|sounds good)$"
)
# What people add to a yes or no without meaning anything more.
_FILLER = re.compile(
    r"\b(?:yes|yeah|yep|yup|sure|ok|okay|please|thanks|thank you|do|it's|it|that's|that|is|was|i|did|"
    r"the|one|go|ahead|right|correct|of|course|would|be|great|good|save|remember|then|now|"
    r"absolutely|definitely|exactly|sounds)\b"
)
_NEW_REQUEST = re.compile(
    r"^(?:please )?(?:(?:can|could|would|will) you )?(?:turn|switch|set|make|dim|brighten|play|pause|"
    r"stop|start|open|close|lock|unlock|tell|what|what's|when|where|who|why|how|is|are|do|does|"
    r"add|remind|cancel|run|activate|raise|lower|increase|decrease|put|show|call|skip|resume)\b"
)
# "Don't" alone is a no. "Don't turn off the lamp" is a request of its own.
_NO = re.compile(r"^(?:no|nope|nah|not that one|not that|wrong one|wrong|not now|neither|none(?: of them)?|nothing|don't$)\b(?: (?:thanks|thank you))?")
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
    if _YES_PHRASES.match(text):
        return YES, ""
    if match := _YES.match(text):
        rest = text[match.end() :].strip()
        if not _FILLER.sub("", rest).strip():
            return YES, ""
        rest = re.sub(r"^(?:i (?:meant|mean)|it's|that's|please|and|but)\b ?", "", rest)
        return YES, rest
    if match := _NO.match(text):
        rest = text[match.end() :].strip()
        if _CANCEL.match(rest):
            return CANCEL, ""
        return NO, _LEAD_IN.sub("", rest).strip()
    return None, _LEAD_IN.sub("", text).strip()


def is_new_request(text: str) -> bool:
    """Whether a reply starts like a command or question of its own."""
    return len(text.split()) > 1 and bool(_NEW_REQUEST.match(text))
