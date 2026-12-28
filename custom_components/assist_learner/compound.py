"""Take a request for several things apart into single commands."""

import re

_SPLIT = re.compile(r"\s*(?:,\s*(?:and\s+)?(?:then\s+|also\s+)?|\s(?:and\s+then|and\s+also|and|then)\s)\s*", re.I)
_VERB = re.compile(
    r"^(?:please )?((?:turn|switch|put) (?:on|off)|turn|switch|put|make|get|set|dim|brighten|open|"
    r"close|lock|unlock|arm|disarm|pause|resume|stop|start|run|play|mute|unmute|activate|lower|raise|skip)\b",
    re.I,
)
_TAIL = re.compile(
    r"\b(on|off|warmer|cooler|brighter|dimmer|to \d+(?:\.\d+)?(?: ?(?:%|percent|degrees))?)$", re.I
)
MAX_PARTS = 6


def _shared_tail(later: list[str]) -> str:
    """The end that following parts share with this one, up to the next verb."""
    for part in later:
        if _VERB.match(part):
            return ""
        if match := _TAIL.search(part):
            return match[1]
    return ""


def split_request(text: str) -> list[list[str]]:
    """Return the possible wordings of each part, or nothing for a single command.

    People leave words out: "turn off the fan and the lamp", "make the lamp and the
    ceiling warmer". Every wording gets its own verb, because a device's name alone
    would switch it on.
    """
    parts = [part.strip(" .!") for part in _SPLIT.split(text.strip(" .!?")) if part.strip(" .!")]
    if not 1 < len(parts) <= MAX_PARTS:
        return []
    if re.search(r"\b(?:don't|do not|never|except|but|without|unless|leave|keep)\b", text, re.I):
        return []
    wordings: list[list[str]] = []
    verb = ""
    for index, part in enumerate(parts):
        options = [part]
        if match := _VERB.match(part):
            verb = match[1]
        elif verb and verb.lower() != "play":  # "Simon and Garfunkel" is one artist.
            options = [f"{verb} {part}"]
        else:
            return []
        if not _TAIL.search(part):
            tail = _shared_tail(parts[index + 1 :])
            if tail and tail[-1:].isdigit() or tail.endswith(("%", "percent", "degrees")):
                # "Close the blind and the shade to 20%" must not close the first one fully.
                options = [f"{options[0]} {tail}"]
            elif tail:
                options.append(f"{options[0]} {tail}")
        wordings.append(options)
    return wordings
