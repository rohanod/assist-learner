"""Take a request for several things apart into single commands."""

from dataclasses import replace
import re
from typing import Any

from homeassistant.components.conversation import ConversationInput
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar, intent

from . import targets as tg
from .context_adapter import async_recognize
from .guard import READ_ONLY_INTENTS
from .normalize import contains_phrase, normalize_text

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


async def async_known_parts(
    hass: HomeAssistant, request: ConversationInput
) -> list[tuple[str, Any]]:
    """Split a request, if every part of it already works on its own.

    Otherwise the AI gets all of it, so nothing is done half. Returns the text of each
    part and what it matched. Nothing runs.
    """
    said = normalize_text(request.text)
    names = [n for s in tg.exposed_states(hass) for n in tg.entity_names(hass, s.entity_id)]
    names += [area.name for area in ar.async_get(hass).async_list_areas()]
    if any(
        " and " in f" {normalize_text(name)} " and contains_phrase(said, name) for name in names
    ):
        return []  # The "and" is part of a name.
    found: list[tuple[str, Any]] = []
    for options in split_request(request.text):
        for text in options:
            results = await async_recognize(hass, replace(request, text=text), strict=True)
            if results and _stands_alone(hass, results[0], text):
                found.append((text, results[0]))
                break
        else:
            return []
    return found


def _stands_alone(hass: HomeAssistant, result: Any, text: str) -> bool:
    """Whether a part says itself what it is about, and that exists.

    In "turn off the lights and the fan in the bedroom", the first part would
    otherwise mean other lights than the user did.
    """
    slots = {name: entity.value for name, entity in result.entities.items()}
    handler = next((h for h in intent.async_get(hass) if h.intent_type == result.intent.name), None)
    if not isinstance(handler, intent.DynamicServiceIntentHandler):
        # After a timer, "then" means when it's finished.
        return result.intent.name not in {*READ_ONLY_INTENTS, "HassStartTimer"}
    said = normalize_text(text)
    if not slots.get("name") and not (
        slots.get("area") and contains_phrase(said, str(slots["area"]))
    ):
        return False
    domains = slots.get("domain") or handler.required_domains or ()
    domains = {domains} if isinstance(domains, str) else set(domains)
    targets = tg.preview(hass, slots, domains)
    # Without a room, one name for two devices could mean either.
    return bool(targets) and not (slots.get("name") and not slots.get("area") and len(targets) > 1)
