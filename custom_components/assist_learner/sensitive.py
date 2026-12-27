"""Decide which targets need approval on a phone and may never be learned.

The check looks through groups, scenes, scripts and automations, so wrapping a
lock in a script does not make it an ordinary command.
"""

from collections.abc import Iterable, Mapping
import re
from typing import Any

from homeassistant.core import HomeAssistant, callback, split_entity_id
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
    target as target_helper,
)

from .normalize import normalize_text

SENSITIVE_DOMAINS = frozenset(
    {"alarm_control_panel", "camera", "lock", "siren", "valve", "water_heater"}
)
SENSITIVE_COVER_CLASSES = frozenset({"door", "garage", "gate"})
# Actions that can do anything, so what they do can't be shown before approval.
OPAQUE_ACTION_DOMAINS = frozenset(
    {"command_line", "hassio", "mqtt", "pyscript", "python_script", "rest_command", "shell_command"}
)
_OPAQUE_ACTIONS = frozenset({"homeassistant.restart", "homeassistant.stop", "event.fire"})
# Whole words in the name of a generic control. Plain "alarm" is left out on
# purpose: wake-up alarms are ordinary.
_SENSITIVE_WORDS = frozenset(
    {
        "boiler", "burglar", "camera", "door", "doors", "furnace", "garage", "gate", "heater",
        "hob", "iron", "kettle", "lock", "locks", "oven", "printer", "security", "siren", "stove",
        "unlock",
    }
)
# "Garage light" is a light, whatever drives it.
_HARMLESS_WORDS = frozenset({"fan", "lamp", "lamps", "light", "lighting", "lights"})
_HARMLESS_COVER_CLASSES = frozenset({"awning", "blind", "curtain", "shade", "shutter", "window"})
# Domains that only stand in for something else, so their name is the best clue.
_GENERIC_DOMAINS = frozenset(
    {"automation", "button", "input_boolean", "input_button", "scene", "script", "switch"}
)
# Turning one of these on or off can start an automation.
_TRIGGERS = frozenset(
    {
        "button", "fan", "humidifier", "input_boolean", "input_button", "input_number",
        "input_select", "light", "media_player", "scene", "select", "switch", "vacuum",
    }
)


@callback
def sensitive_reason(
    hass: HomeAssistant, entity_id: str, extra: Iterable[str] = ()
) -> str | None:
    """Return why an entity is sensitive, or None. `extra` holds entity ids or domains."""
    return _entity_reason(hass, entity_id, frozenset(extra), set())


@callback
def sensitive_entities(
    hass: HomeAssistant, entity_ids: Iterable[str], extra: Iterable[str] = ()
) -> list[str]:
    """Return the sensitive ones among entity_ids."""
    extra = frozenset(extra)
    return [e for e in entity_ids if _entity_reason(hass, e, extra, set())]


def _entity_reason(
    hass: HomeAssistant, entity_id: str, extra: frozenset[str], seen: set[str]
) -> str | None:
    # Home Assistant ignores case here, so this has to as well.
    entity_id = entity_id.strip().lower()
    if entity_id in seen:
        # Already checked, or being checked further up. Either way it adds nothing.
        return None
    seen.add(entity_id)
    domain = split_entity_id(entity_id)[0]
    if domain in SENSITIVE_DOMAINS:
        return f"it is a {domain.replace('_', ' ')}"
    if entity_id in extra or domain in extra:
        return "it is on your sensitive list"

    state = hass.states.get(entity_id)
    attributes: Mapping[str, Any] = state.attributes if state else {}
    if domain == "cover" and attributes.get("device_class") in SENSITIVE_COVER_CLASSES:
        return f"it is a {attributes['device_class']}"
    named = domain in _GENERIC_DOMAINS or (
        domain == "cover" and attributes.get("device_class") not in _HARMLESS_COVER_CLASSES
    )
    if named:
        words = set(normalize_text(state.name if state else "").split())
        words |= set(split_entity_id(entity_id)[1].split("_"))
        if not words & _HARMLESS_WORDS and (found := sorted(words & _SENSITIVE_WORDS)):
            return f"its name mentions {found[0]}"
        if domain in ("switch", "button") and _on_sensitive_device(hass, entity_id):
            return "it belongs to a security device"

    members = attributes.get("entity_id")
    if isinstance(members, (list, tuple, set)):
        for member in members:
            if reason := _entity_reason(hass, member, extra, seen):
                return f"it includes {member}, and {reason}"

    if domain in ("script", "automation"):
        return _actions_reason(hass, _raw_config(hass, entity_id), extra, seen)
    if reason := _template_reason(hass, entity_id, extra, seen):
        return reason
    if domain in _TRIGGERS:
        return _triggered_reason(hass, entity_id, extra, seen)
    return None


def _entity(hass: HomeAssistant, entity_id: str) -> Any:
    component = hass.data.get("entity_components", {}).get(split_entity_id(entity_id)[0])
    return component.get_entity(entity_id) if component else None


def _template_reason(
    hass: HomeAssistant, entity_id: str, extra: frozenset[str], seen: set[str]
) -> str | None:
    """Look at what a template switch, button or light really does."""
    entity = _entity(hass, entity_id)
    if getattr(getattr(entity, "platform", None), "platform_name", None) != "template":
        return None
    for script in (getattr(entity, "_action_scripts", None) or {}).values():
        if reason := walk_actions(hass, getattr(script, "sequence", None), extra, seen):
            return reason
    return None


def _on_sensitive_device(hass: HomeAssistant, entity_id: str) -> bool:
    """Return True for a switch on a camera or alarm, such as its privacy mode."""
    registry = er.async_get(hass)
    entry = registry.async_get(entity_id)
    if entry is None or entry.device_id is None:
        return False
    return any(
        other.domain in SENSITIVE_DOMAINS
        for other in er.async_entries_for_device(registry, entry.device_id)
    )


def _raw_config(hass: HomeAssistant, entity_id: str) -> Any:
    """Return a script or automation's config, or None when it can't be read."""
    domain = split_entity_id(entity_id)[0]
    getter = getattr(hass.data.get(domain), "get_entity", None)
    entity = getter(entity_id) if getter else None
    return getattr(entity, "raw_config", None)


def _mentions(node: Any, entity_id: str, places: dict[str, set[str]], key: str = "") -> bool:
    """Whether a trigger refers to an entity, also inside a template.

    Rooms, devices and labels only count where a trigger names one. A room's id is an
    ordinary word, which also turns up in things like the topic of a wall switch.
    """
    if isinstance(node, Mapping):
        return any(_mentions(value, entity_id, places, str(k)) for k, value in node.items())
    if isinstance(node, (list, tuple)):
        return any(_mentions(value, entity_id, places, key) for value in node)
    text = str(getattr(node, "template", node)).lower()
    if key in places:
        return text in places[key]
    return bool(re.search(rf"(?<!\w){re.escape(entity_id)}(?!\w)", text))


def _places(hass: HomeAssistant, entity_id: str) -> dict[str, set[str]]:
    """The other ways a trigger can name an entity, by the key they are written under."""
    ids: dict[str, set[str]] = {
        "entity_id": {entity_id}, "device_id": set(), "area_id": set(), "floor_id": set(),
        "label_id": set(),
    }
    if entry := er.async_get(hass).async_get(entity_id):
        ids["entity_id"].add(entry.id)
        ids["label_id"] |= entry.labels
        area_id = entry.area_id
        if entry.device_id and (device := dr.async_get(hass).async_get(entry.device_id)):
            ids["device_id"].add(device.id)
            ids["label_id"] |= device.labels
            area_id = area_id or dr.async_get_effective_area_id(hass, device)
        if area_id and (area := ar.async_get(hass).async_get_area(area_id)):
            ids["area_id"].add(area.id)
            ids["label_id"] |= area.labels
            if area.floor_id:
                ids["floor_id"].add(area.floor_id)
    return {key: {value.lower() for value in values} for key, values in ids.items()}


def _triggered_reason(
    hass: HomeAssistant, entity_id: str, extra: frozenset[str], seen: set[str]
) -> str | None:
    """Follow an entity into the automations it can start."""
    places = _places(hass, entity_id)
    for state in hass.states.async_all("automation"):
        config = _raw_config(hass, state.entity_id)
        if not isinstance(config, Mapping) or state.state == "off":
            continue
        triggers = config.get("triggers", config.get("trigger"))
        if not _mentions(triggers, entity_id, places):
            continue
        if reason := _entity_reason(hass, state.entity_id, extra, seen):
            return f"it can start {state.entity_id}, and {reason}"
    return None


@callback
def sentence_reason(
    hass: HomeAssistant, sentences: Iterable[str], extra: Iterable[str] = ()
) -> str | None:
    """Return why the automations started by these trigger sentences are sensitive."""
    wanted = {normalize_text(sentence) for sentence in sentences}
    known = False
    for state in hass.states.async_all(("automation", "script")):
        if not wanted & _sentences_in(_raw_config(hass, state.entity_id)):
            continue
        known = True
        if reason := _entity_reason(hass, state.entity_id, frozenset(extra), set()):
            return reason
    return None if known else "what it starts can't be read"


def _sentences_in(node: Any) -> set[str]:
    """Every sentence a config listens for, also while it waits halfway."""
    if isinstance(node, (list, tuple)):
        return set().union(*(_sentences_in(item) for item in node))
    if not isinstance(node, Mapping):
        return set()
    found = set().union(*(_sentences_in(value) for value in node.values()))
    if node.get("trigger", node.get("platform")) == "conversation":
        commands = node.get("command") or []
        commands = [commands] if isinstance(commands, str) else commands
        found |= {normalize_text(str(command)) for command in commands}
    return found


@callback
def action_reason(
    hass: HomeAssistant, config: Mapping[str, Any], extra: Iterable[str] = ()
) -> str | None:
    """Return why calling one action is sensitive."""
    return _walk(hass, config, frozenset(extra), set())


@callback
def walk_actions(
    hass: HomeAssistant, sequence: Any, extra: Iterable[str], seen: set[str] | None = None
) -> str | None:
    """Return why a list of actions is sensitive. Unreadable counts as sensitive."""
    if sequence is None:
        return "its actions can't be read"
    return _walk(hass, sequence, frozenset(extra), set() if seen is None else seen)


def _actions_reason(
    hass: HomeAssistant, config: Any, extra: frozenset[str], seen: set[str]
) -> str | None:
    """Walk an action sequence. Whatever can't be read counts as sensitive."""
    if config is None:
        return "its actions can't be read"
    if isinstance(config, Mapping) and "use_blueprint" in config:
        return "it runs a blueprint, whose actions can't be read"
    # Only actions matter. A light that waits for a door to open is harmless.
    if isinstance(config, Mapping):
        for key in ("sequence", "actions", "action"):
            if isinstance(config.get(key), (list, Mapping)):
                config = config[key]
                break
        else:
            if "action" not in config and "service" not in config:
                return None
    return _walk(hass, config, extra, seen)


def _walk(
    hass: HomeAssistant, node: Any, extra: frozenset[str], seen: set[str]
) -> str | None:
    if isinstance(node, (list, tuple)):
        for item in node:
            if reason := _walk(hass, item, extra, seen):
                return reason
        return None
    if not isinstance(node, Mapping):
        return None

    if node.get("enabled") is False:
        return None
    if "device_id" in node and "domain" in node and "condition" not in node:
        if node["domain"] in SENSITIVE_DOMAINS or node["domain"] == "cover":
            return f"it controls a {node['domain']}"
        # Written by the automation editor, with a registry id instead of an entity id.
        target = er.async_resolve_entity_id(er.async_get(hass), str(node.get("entity_id", "")))
        if target:
            return _entity_reason(hass, target, extra, seen)
        return _targets_reason(hass, node["domain"], {"device_id": node["device_id"]}, extra, seen)
    if "scene" in node and isinstance(node["scene"], str):
        return _entity_reason(hass, node["scene"], extra, seen)
    if "event" in node and isinstance(node["event"], str):
        return "it fires an event that anything may act on"

    action = node.get("action", node.get("service"))
    if isinstance(action, str):
        if reason := _action_reason(hass, action, node, extra, seen):
            return reason
    elif action is not None and not isinstance(action, (list, Mapping)):
        # A validated config holds a Template object here.
        return "it chooses an action while running"

    for key, child in node.items():
        # Conditions and triggers only read.
        if key in ("condition", "conditions", "if", "while", "until", "wait_for_trigger", "data"):
            continue
        if reason := _walk(hass, child, extra, seen):
            return reason
    return None


def _action_reason(
    hass: HomeAssistant,
    action: str,
    node: Mapping[str, Any],
    extra: frozenset[str],
    seen: set[str],
) -> str | None:
    action = action.strip().lower()
    if "{" in action or "." not in action:
        return "it chooses an action while running"
    domain, service = action.split(".", 1)
    if domain in SENSITIVE_DOMAINS or domain in extra:
        return f"it calls {action}"
    if domain in OPAQUE_ACTION_DOMAINS or action in _OPAQUE_ACTIONS:
        return f"it calls {action}, which can do anything"
    if domain == "script" and service not in ("turn_on", "turn_off", "toggle", "reload"):
        return _entity_reason(hass, f"script.{service}", extra, seen)

    careful = _reaches_anything(hass, domain)
    for source in (node, node.get("target"), node.get("data")):
        if not isinstance(source, Mapping):
            if source is not None and careful:
                return "it chooses its targets while running"
            continue
        if domain == "scene" and "entities" in source:
            entities = source["entities"]
            if not isinstance(entities, Mapping):
                return "it chooses its targets while running"
            if reason := _targets_reason(hass, domain, {"entity_id": list(entities)}, extra, seen):
                return reason
        if reason := _targets_reason(hass, domain, source, extra, seen):
            return reason
    return None


def _reaches_anything(hass: HomeAssistant, domain: str) -> bool:
    """Whether an action's domain leaves open what kind of thing it acts on."""
    if domain in ("homeassistant", "conversation", "cover", "group", *_GENERIC_DOMAINS):
        return True
    # An integration's own action, such as one that opens its locks.
    return any(
        entry.platform == domain and entry.domain in SENSITIVE_DOMAINS
        for entry in er.async_get(hass).entities.values()
    )


_TARGET_KEYS = ("entity_id", "device_id", "area_id", "floor_id", "label_id")


def _targets_reason(
    hass: HomeAssistant,
    domain: str,
    source: Mapping[str, Any],
    extra: frozenset[str],
    seen: set[str],
) -> str | None:
    """Resolve what an action is aimed at, the way Home Assistant does, and check it."""
    config: dict[str, list[str]] = {}
    for key in _TARGET_KEYS:
        value = source.get(key)
        if value is None:
            continue
        items = value if isinstance(value, (list, tuple)) else [value]
        plain = [
            part.strip()
            for item in items
            if isinstance(item, str) and "{" not in item
            for part in item.split(",")
        ]
        if any(not isinstance(item, str) or "{" in item for item in items) and _reaches_anything(
            hass, domain
        ):
            return "it chooses its targets while running"
        if plain:
            config[key] = plain
    if not config:
        return None
    registry = er.async_get(hass)
    direct = [
        er.async_resolve_entity_id(registry, item) or item for item in config.pop("entity_id", [])
    ]
    if "all" in direct and domain == "homeassistant":
        return "it acts on everything"
    indirect: set[str] = set()
    if config:
        selected = target_helper.async_extract_referenced_entity_ids(
            hass, target_helper.TargetSelection(config)
        )
        indirect = selected.referenced | selected.indirectly_referenced
        if domain != "homeassistant":
            # light.turn_on in a room only reaches its lights, and an integration's own
            # action only its own entities.
            own = {
                entity_id
                for entity_id in indirect
                if split_entity_id(entity_id)[0] == domain
                or ((entry := registry.async_get(entity_id)) and entry.platform == domain)
            }
            indirect = own
    for entity_id in (*direct, *sorted(indirect)):
        if "." not in entity_id:
            continue
        if reason := _entity_reason(hass, entity_id, extra, seen):
            return f"it controls {entity_id}, and {reason}"
    return None
