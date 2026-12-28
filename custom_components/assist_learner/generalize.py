"""Turn one successful command into sentences that cover similar ones.

Several versions come back, widest first. Each is checked against the original
wording before it is used, so a version that is too wide falls through to the
next one down.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field, replace
import re
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar, floor_registry as fr, intent

from . import targets as tg
from .adjust import INTENT_ADJUST_LIGHT
from .eligibility import RANGE_SLOTS
from .normalize import (
    NormalizationError,
    MIN_WORDS,
    check_utterance,
    contains_phrase,
    is_number,
    is_relative,
    normalize_text,
)

_POLITE = re.compile(r"^(?:(?:hey|ok|okay) )?(?:(?:can|could|would|will) you )?(?:please )?|(?: please)?$")
_OPPOSITES = {"warmer": "cooler", "cooler": "warmer", "brighter": "dimmer", "dimmer": "brighter"}
_VERBS = {
    INTENT_ADJUST_LIGHT: ("make", "turn", "get"),
    "HassLightSet": ("set", "turn", "make", "change"),
    "HassTurnOn": ("turn", "switch", "put"),
    "HassTurnOff": ("turn", "switch", "put"),
}
_HERE = re.compile(r"\b(in here|here|this room|in this room)\b")
_FOLLOW_UP = re.compile(r"^(and|also|what about|how about|then|no|not|i said|i meant)\b")
_PRONOUN = re.compile(r"\b(it|that|them|those|these|this one|that one|same|again)\b")
_ARTICLES = ("the", "my")
_AMOUNTS = {**RANGE_SLOTS, "amount": "brightness"}


@dataclass(slots=True)
class Rule:
    """A sentence template, and what has to come out of it."""

    sentence: str
    # The original wording with {name} or {area} left open, to test the rule with.
    sample: str
    text: str
    calls: list[dict[str, Any]]
    entities: list[str]
    domain: str | None = None
    room_relative: bool = False
    replay_only: bool = False
    general: bool = False
    expect: dict[str, str] = field(default_factory=dict)


def not_learnable(text: str, min_words: int = MIN_WORDS) -> str | None:
    """Why a wording can't stand on its own, or None."""
    try:
        text = check_utterance(text, min_words)
    except NormalizationError as err:
        return str(err)
    if _FOLLOW_UP.search(text) or _PRONOUN.search(_HERE.sub("", text)):
        return "it depends on what was said before"
    return None


def _replace_phrase(text: str, phrases: Iterable[str], mark: str) -> tuple[str, str] | None:
    """Swap the longest phrase found in text for a mark. Returns (text, phrase)."""
    for phrase in sorted({normalize_text(p) for p in phrases if p}, key=len, reverse=True):
        if phrase and f" {phrase} " in f" {text} ":
            return f" {text} ".replace(f" {phrase} ", f" {mark} ", 1).strip(), phrase
    return None


def build_rules(
    hass: HomeAssistant,
    text: str,
    actions: list[Any],
    device_id: str | None,
    satellite_id: str | None,
    confirmed: bool = False,
) -> list[Rule]:
    """Return the possible rules for a finished request, widest first.

    `confirmed` means the user was read every step, so rooms that weren't said are fine.
    """
    # A phrase for several steps is a name for them, and names are short: "movie time".
    min_words = 1 if len(actions) > 1 else MIN_WORDS
    if not actions or not_learnable(text, min_words):
        return []
    # Politeness is optional in the result, so it doesn't belong in the wording.
    text = _POLITE.sub("", check_utterance(text, min_words)).strip()
    entities = sorted({entity for action in actions for entity in action.entities})
    if not_learnable(text, min_words):
        return []  # "Please stop" is still "stop".
    if not text or not entities or any(action.status != "done" for action in actions):
        return []

    if len(actions) > 1 or actions[0].intent_type.startswith("script__"):
        return _replay_rules(
            hass, text, actions, entities, device_id, satellite_id, confirmed
        )

    action = actions[0]
    if is_relative(text) and action.intent_type != INTENT_ADJUST_LIGHT:
        # One absolute result says nothing about the change that was asked for.
        return []
    slots = {
        key: value[0] if isinstance(value, list) and len(value) == 1 else value
        for key, value in action.slots.items()
        if value not in (None, "", [])
    }
    domains = {entity.partition(".")[0] for entity in entities}
    domain = next(iter(domains)) if len(domains) == 1 else None
    if any(isinstance(value, list) for value in slots.values()):
        return []

    open_text, sample, expect = text, text, {}
    room_relative = False
    if (name := slots.get("name")) and len(entities) == 1:
        if found := _replace_phrase(text, tg.entity_names(hass, entities[0]), "{name}"):
            open_text = sample = found[0]
            expect["name"] = found[1]
        # The AI may add the room. If it wasn't said, it isn't part of the rule.
        for key, find in (("area", intent.find_areas), ("floor", intent.find_floors)):
            registry = ar.async_get(hass) if key == "area" else fr.async_get(hass)
            place = next(iter(find(slots[key], registry)), None) if key in slots else None
            if place and not any(contains_phrase(text, n) for n in (place.name, *place.aliases)):
                slots.pop(key)
    elif area_name := slots.get("area"):
        area = next(iter(intent.find_areas(area_name, ar.async_get(hass))), None)
        here = tg.request_area(hass, device_id, satellite_id)
        if area is None:
            return []
        if found := _replace_phrase(text, (area.name, *area.aliases), "{area}"):
            open_text = sample = found[0]
            expect["area"] = found[1]
        elif here and here.id == area.id:
            room_relative = True
        else:
            return []

    tokens = open_text.split()
    open_slots = {k: v for k, v in slots.items() if k not in expect}
    if room_relative:
        open_slots.pop("area", None)
    fixed_slots = {k: v for k, v in slots.items() if not (room_relative and k == "area")}
    for key, list_name in _AMOUNTS.items():
        value = slots.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        for index, token in enumerate(tokens):
            if is_number(token) and float(token) == float(value):
                if value > 100:
                    break
                ref = f"{{{list_name}}}" if list_name == key else f"{{{list_name}:{key}}}"
                if index + 1 < len(tokens) and tokens[index + 1] in ("percent", "degrees"):
                    unit = tokens.pop(index + 1)
                    ref += "[%| percent]" if unit == "percent" else "[°| degrees]"
                tokens[index] = ref
                open_slots.pop(key)
                break
    # Every number has to mean something, or the sentence would hide a wrong guess.
    spoken = [float(token) for token in text.split() if is_number(token)]
    known = {float(v) for v in slots.values() if isinstance(v, (int, float))}
    name_numbers = {float(t) for t in " ".join(expect.values()).split() if is_number(t)}
    if any(number not in known | name_numbers for number in spoken):
        return []
    # And every value has to have been said.
    if any(float(v) not in spoken for k, v in slots.items() if k in _AMOUNTS and isinstance(v, (int, float))):
        return []

    if isinstance(color := slots.get("color"), str) and normalize_text(color) in tokens:
        tokens[tokens.index(normalize_text(color))] = "{color}"
        open_slots.pop("color")

    if domain and "domain" not in open_slots and action.intent_type != INTENT_ADJUST_LIGHT:
        open_slots["domain"] = domain
    tool = action.tool_name or ""
    if not tool.endswith(f"__{action.intent_type}"):
        # A script tool, or no tool at all when the user picked the target.
        tool = f"intent__{action.intent_type}"
    base = Rule(
        sentence=text,
        sample=text,
        text=text,
        calls=[{"name": tool, "slots": fixed_slots}],
        entities=entities,
        domain=domain,
        room_relative=room_relative,
    )
    rules: list[Rule] = []
    literals = [t for t in tokens if "{" not in t and t not in _ARTICLES]
    if len(literals) >= 2 and tokens != text.split():
        call = [{"name": tool, "slots": open_slots}]
        opened = replace(base, sample=sample, calls=call, general=True, expect=expect)
        flexible = _flexible(tokens)
        verbs = _VERBS.get(action.intent_type, ())
        if tokens[0] in verbs:
            wide = [f"({'|'.join(verbs)})", *flexible[1:]]
            rules.append(replace(opened, sentence=" ".join(["[please]", *wide])))
        rules.append(replace(opened, sentence=" ".join(["[please]", *flexible])))
        rules.append(replace(opened, sentence=" ".join(tokens)))
    rules.append(base)
    return rules


def _flexible(tokens: list[str]) -> list[str]:
    """Make the article in front of a name or room optional."""
    result: list[str] = []
    for index, token in enumerate(tokens):
        following = tokens[index + 1] if index + 1 < len(tokens) else ""
        if token in _ARTICLES and following in ("{name}", "{area}"):
            continue
        if token in ("{name}", "{area}"):
            result.append("[the|my]")
        result.append(token)
    return result


def _replay_rules(
    hass: HomeAssistant,
    text: str,
    actions: list[Any],
    entities: list[str],
    device_id: str | None,
    satellite_id: str | None,
    confirmed: bool,
) -> list[Rule]:
    """Keep several actions, or a script with values, exactly as they were."""
    if any(is_number(token) for token in text.split()) or not all(a.tool_name for a in actions):
        return []
    if any(not action.entities for action in actions):
        # A timer, for example, has no target to check when this is said again.
        return []
    here = tg.request_area(hass, device_id, satellite_id)
    calls: list[dict[str, Any]] = []
    spoken_rooms = relative_rooms = 0
    for action in actions:
        if action.tool_name.startswith("script__"):
            args = dict(action.slots.get("arguments") or {})
            calls.append({"name": action.tool_name, "args": args})
            continue
        slots = dict(action.slots)
        if (room := slots.get("area")) and not confirmed:
            area = next(iter(intent.find_areas(room, ar.async_get(hass))), None)
            if area and any(contains_phrase(text, n) for n in (area.name, *area.aliases)):
                spoken_rooms += 1
            elif area and here and area.id == here.id:
                # Said in this room, so it means the room it is said in.
                del slots["area"]
                relative_rooms += 1
            else:
                return []
        calls.append({"name": action.tool_name, "slots": slots})
    if relative_rooms and (spoken_rooms or relative_rooms != len(calls)):
        # Replaying fills in one room for every step, which would be wrong here.
        return []
    if _HERE.search(text) and not relative_rooms:
        return []  # In another room it would still change this one.
    return [
        Rule(
            sentence=text,
            sample=text,
            text=text,
            calls=calls,
            entities=entities,
            room_relative=bool(relative_rooms),
            replay_only=True,
        )
    ]


def opposite(rule: Rule) -> Rule | None:
    """The matching rule in the other direction, such as cooler for warmer."""
    slots = rule.calls[0].get("slots") or {}
    if len(rule.calls) != 1 or (word := slots.get("adjustment")) not in _OPPOSITES:
        return None
    other = _OPPOSITES[word]
    if f" {word} " not in f" {rule.text} ":
        return None

    def swap(value: str) -> str:
        return re.sub(rf"\b{word}\b", other, value)

    return replace(
        rule,
        sentence=swap(rule.sentence),
        sample=swap(rule.sample),
        text=swap(rule.text),
        calls=[{**rule.calls[0], "slots": {**slots, "adjustment": other}}],
    )


def readable(sentence: str, domain: str | None = None) -> str:
    """Say a template in plain words."""
    kind = {"media_player": "speaker", None: "device"}.get(domain, (domain or "").replace("_", " "))
    text = re.sub(r"\[[^\[\]]*\]", " ", sentence)
    text = re.sub(r"\(([^()|]*)\|[^()]*\)", r"\1", text)
    text = text.replace("{name}", f"any {kind}").replace("{area}", "any room")
    text = text.replace("{color}", "any colour")
    text = re.sub(r"\{[^}]*\}", "any number", text)
    return " ".join(text.split())


def placeholders(sentence: str) -> set[str]:
    """The open parts of a template, such as {name}."""
    return set(re.findall(r"\{[^{}]*\}", sentence))
