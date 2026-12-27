"""Names, rooms and near matches for the things a user can point at."""

from collections.abc import Iterable
from difflib import SequenceMatcher
import re
from typing import Any

from homeassistant.components import conversation
from homeassistant.components.homeassistant import async_should_expose
from homeassistant.core import HomeAssistant, State, callback
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
    floor_registry as fr,
    intent,
)

from .normalize import contains_phrase, normalize_text

# Words that carry the command. What is left is what the user called the target.
_CARRIER = frozenset(
    """a an the my our your this that these those it its them one please can could would will you i
    want need like to set make turn switch put get dim brighten lower raise increase decrease reduce
    change adjust open close lock unlock start stop run activate play pause on off up down in at by
    of for and or with is be bit little touch more less much some all every percent degrees kelvin
    warmer cooler colder brighter dimmer darker warm cool cold bright dark white red green blue
    purple pink orange yellow just now again here there room hey ok okay""".split()
)
_GENERIC = frozenset(
    "lamp lamps light lights bulb bulbs fan fans switch switches device devices thing things "
    "speaker speakers plug plugs heating thermostat tv".split()
)
_NEAR = 0.62


def _singular(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


@callback
def entity_name(hass: HomeAssistant, entity_id: str) -> str:
    """The name Home Assistant matches first for an entity."""
    names = entity_names(hass, entity_id)
    return names[0] if names else entity_id


@callback
def entity_names(hass: HomeAssistant, entity_id: str) -> list[str]:
    """Every name and alias an entity answers to."""
    state = hass.states.get(entity_id)
    entry = er.async_get(hass).async_get(entity_id)
    if state is None:
        return []
    return [n for n in intent.async_get_entity_aliases(hass, entry, state=state) if n]


@callback
def entity_area(hass: HomeAssistant, entity_id: str) -> ar.AreaEntry | None:
    """The room an entity is in."""
    if (entry := er.async_get(hass).async_get(entity_id)) is None:
        return None
    area_id = entry.area_id
    if area_id is None and entry.device_id:
        if device := dr.async_get(hass).async_get(entry.device_id):
            area_id = dr.async_get_effective_area_id(hass, device)
    return ar.async_get(hass).async_get_area(area_id) if area_id else None


@callback
def shares_name(hass: HomeAssistant, entity_id: str) -> bool:
    """Whether another exposed entity answers to the same name."""
    name = normalize_text(entity_name(hass, entity_id))
    return any(
        state.entity_id != entity_id
        and any(normalize_text(n) == name for n in entity_names(hass, state.entity_id))
        for state in exposed_states(hass)
    )


@callback
def request_area(
    hass: HomeAssistant, device_id: str | None, satellite_id: str | None
) -> ar.AreaEntry | None:
    """The room a request came from. The satellite's own room wins, as in core."""
    if satellite_id and (area := entity_area(hass, satellite_id)):
        return area
    if device_id and (device := dr.async_get(hass).async_get(device_id)):
        if area_id := dr.async_get_effective_area_id(hass, device):
            return ar.async_get(hass).async_get_area(area_id)
    return None


@callback
def is_mentioned(hass: HomeAssistant, entity_id: str, text: str) -> bool:
    """Whether normalized text names the entity, in any word order."""
    words = {_singular(word) for word in text.split()}
    for name in entity_names(hass, entity_id):
        if contains_phrase(text, name):
            return True
        tokens = {_singular(word) for word in normalize_text(name).split()}
        if len(tokens) > 1 and tokens <= words:
            return True
    return False


@callback
def exposed_states(hass: HomeAssistant, domains: Iterable[str] | None = None) -> list[State]:
    """States that Assist may use."""
    return [
        state
        for state in hass.states.async_all(tuple(domains) if domains else None)
        if async_should_expose(hass, conversation.DOMAIN, state.entity_id)
    ]


@callback
def preview(hass: HomeAssistant, slots: dict[str, Any], domains: Iterable[str]) -> list[State]:
    """Entities an intent with these slots would reach."""
    if not any(slots.get(key) for key in ("name", "area", "floor")):
        return []
    result = intent.async_match_targets(
        hass,
        intent.MatchTargetsConstraints(
            name=slots.get("name"),
            area_name=slots.get("area"),
            floor_name=slots.get("floor"),
            domains=set(domains) or None,
            assistant=conversation.DOMAIN,
            allow_duplicate_names=True,
        ),
    )
    return result.states if result.is_match else []


def spoken_target(text: str) -> str | None:
    """What the user called the target: the longest run of words that aren't the command."""
    best: list[str] = []
    run: list[str] = []
    for word in [*normalize_text(text).split(), ""]:
        if word and word not in _CARRIER and not word.replace(".", "").isdigit():
            run.append(word)
            continue
        if len(run) > len(best):
            best = run
        run = []
    return " ".join(best) or None


_COMMAND = re.compile(
    r"^(?:(?:can|could|would|will) you )?(?:please )?(?:turn|switch|set|make|dim|brighten|put|get|"
    r"open|close|start|stop|run|activate|play|pause|raise|lower|increase|decrease|change|adjust)\b"
)


def spoken_name(text: str) -> str | None:
    """What the user called the target, if the wording is clearly a command about one."""
    text = normalize_text(text)
    phrase = spoken_target(text)
    left = [w for w in text.split() if w not in _CARRIER and not w.replace(".", "").isdigit()]
    if phrase != " ".join(left):
        # "The lamp next to the sofa" describes it, and part of that is no name.
        return None
    if phrase is None or not _COMMAND.match(text) or re.search(r"\b(?:i|i'm|we|you)\b", phrase):
        return None
    return phrase


@callback
def says_more_than_a_name(hass: HomeAssistant, phrase: str) -> bool:
    """Whether a phrase holds a room, a colour or another part of a command."""
    if any(word in _CARRIER for word in phrase.split()):
        return True
    places = [*ar.async_get(hass).async_list_areas(), *fr.async_get(hass).async_list_floors()]
    return any(
        contains_phrase(phrase, name)
        for place in places
        for name in (place.name, *(place.aliases or ()))
    )


def is_generic(phrase: str) -> bool:
    """Whether a phrase only says what kind of thing it is, like "the lamp"."""
    return all(word in _GENERIC or word in _CARRIER for word in phrase.split())


@callback
def find_named(
    hass: HomeAssistant, phrase: str, domains: Iterable[str]
) -> tuple[list[str], ar.AreaEntry | None]:
    """Resolve a reply to entities with exactly that name, or to a room."""
    words = [w for w in normalize_text(phrase).split() if w not in ("the", "my", "in", "one", "please")]
    wanted = " ".join(words)
    if not wanted:
        return [], None
    matches = [
        state.entity_id
        for state in exposed_states(hass, domains)
        if any(normalize_text(name) == wanted for name in entity_names(hass, state.entity_id))
    ]
    if matches:
        return matches, None
    for area in ar.async_get(hass).async_list_areas():
        if any(normalize_text(name) == wanted for name in (area.name, *area.aliases)):
            return [], area
    return [], None


@callback
def nearest(
    hass: HomeAssistant, phrase: str, domains: Iterable[str], exclude: Iterable[str] = ()
) -> str | None:
    """The exposed entity whose name is closest to a phrase, if one is clearly closest."""
    phrase = normalize_text(phrase)
    skip = set(exclude)
    scores: list[tuple[float, str]] = []
    for state in exposed_states(hass, domains):
        if state.entity_id in skip:
            continue
        best = 0.0
        for name in entity_names(hass, state.entity_id):
            name = normalize_text(name)
            shared = set(phrase.split()) & set(name.split())
            score = SequenceMatcher(None, phrase, name).ratio()
            best = max(best, score + (0.1 if shared else 0))
        scores.append((best, state.entity_id))
    scores.sort(reverse=True)
    if not scores or scores[0][0] < _NEAR:
        return None
    if len(scores) > 1 and scores[0][0] - scores[1][0] < 0.03:
        return None
    return scores[0][1]
