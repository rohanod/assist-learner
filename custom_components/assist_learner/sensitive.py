"""Decide which targets need approval on a phone and may never be learned.

The check looks through groups, scenes, scripts and automations, so wrapping a
lock in a script does not make it an ordinary command.
"""

from collections.abc import Iterable, Mapping
from typing import Any

from homeassistant.core import HomeAssistant, callback, split_entity_id
from homeassistant.helpers import entity_registry as er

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
_MAX_DEPTH = 5


@callback
def sensitive_reason(
    hass: HomeAssistant, entity_id: str, extra: Iterable[str] = ()
) -> str | None:
    """Return why an entity is sensitive, or None. `extra` holds entity ids or domains."""
    return _entity_reason(hass, entity_id, frozenset(extra), frozenset())


@callback
def sensitive_entities(
    hass: HomeAssistant, entity_ids: Iterable[str], extra: Iterable[str] = ()
) -> list[str]:
    """Return the sensitive ones among entity_ids."""
    extra = frozenset(extra)
    return [e for e in entity_ids if _entity_reason(hass, e, extra, frozenset())]


def _entity_reason(
    hass: HomeAssistant, entity_id: str, extra: frozenset[str], seen: frozenset[str]
) -> str | None:
    if entity_id in seen:
        return None
    if len(seen) >= _MAX_DEPTH:
        return "it is nested too deeply to check"
    seen = seen | {entity_id}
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
    hass: HomeAssistant, entity_id: str, extra: frozenset[str], seen: frozenset[str]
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


def _mentions(node: Any, entity_id: str) -> bool:
    """Whether a trigger refers to an entity, also inside a template."""
    if isinstance(node, Mapping):
        return any(_mentions(value, entity_id) for value in node.values())
    if isinstance(node, (list, tuple)):
        return any(_mentions(value, entity_id) for value in node)
    return entity_id in str(getattr(node, "template", node))


def _triggered_reason(
    hass: HomeAssistant, entity_id: str, extra: frozenset[str], seen: frozenset[str]
) -> str | None:
    """Follow an entity into the automations it can start."""
    for state in hass.states.async_all("automation"):
        config = _raw_config(hass, state.entity_id)
        if not isinstance(config, Mapping) or state.state == "off":
            continue
        triggers = config.get("triggers", config.get("trigger"))
        if not _mentions(triggers, entity_id):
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
    for state in hass.states.async_all("automation"):
        config = _raw_config(hass, state.entity_id)
        if not isinstance(config, Mapping):
            continue
        triggers = config.get("triggers", config.get("trigger"))
        for trigger in triggers if isinstance(triggers, list) else [triggers]:
            if not isinstance(trigger, Mapping):
                continue
            if trigger.get("trigger", trigger.get("platform")) != "conversation":
                continue
            commands = trigger.get("command") or []
            commands = [commands] if isinstance(commands, str) else commands
            if wanted & {normalize_text(str(command)) for command in commands} and (
                reason := _entity_reason(hass, state.entity_id, frozenset(extra), frozenset())
            ):
                return reason
    return None


@callback
def action_reason(
    hass: HomeAssistant, config: Mapping[str, Any], extra: Iterable[str] = ()
) -> str | None:
    """Return why calling one action is sensitive."""
    return _walk(hass, config, frozenset(extra), frozenset())


@callback
def walk_actions(
    hass: HomeAssistant, sequence: Any, extra: Iterable[str], seen: frozenset[str] = frozenset()
) -> str | None:
    """Return why a list of actions is sensitive. Unreadable counts as sensitive."""
    if sequence is None:
        return "its actions can't be read"
    return _walk(hass, sequence, frozenset(extra), seen)


def _actions_reason(
    hass: HomeAssistant, config: Any, extra: frozenset[str], seen: frozenset[str]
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
    hass: HomeAssistant, node: Any, extra: frozenset[str], seen: frozenset[str]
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
    seen: frozenset[str],
) -> str | None:
    if "{" in action or "." not in action:
        return "it chooses an action while running"
    domain, service = action.split(".", 1)
    if domain in SENSITIVE_DOMAINS or domain in extra:
        return f"it calls {action}"
    if domain in OPAQUE_ACTION_DOMAINS or action in _OPAQUE_ACTIONS:
        return f"it calls {action}, which can do anything"
    if domain == "script" and service not in ("turn_on", "turn_off", "toggle", "reload"):
        return _entity_reason(hass, f"script.{service}", extra, seen)

    # These act on any kind of entity, so the target decides.
    generic = domain in ("homeassistant", "conversation", "cover", "group", *_GENERIC_DOMAINS)
    targets: list[Any] = []
    for source in (node, node.get("target"), node.get("data")):
        if not isinstance(source, Mapping):
            if source is not None and generic:
                return "it chooses its targets while running"
            continue
        if domain == "scene" and "entities" in source:
            if not isinstance(source["entities"], Mapping):
                return "it chooses its targets while running"
            targets.extend(source["entities"])
        value = source.get("entity_id")
        targets.extend(value if isinstance(value, list) else [value] if value else [])
        if generic and any(source.get(k) for k in ("area_id", "device_id", "floor_id", "label_id")):
            return f"it calls {action} on a whole area, device or label"
    for target in targets:
        if not isinstance(target, str) or "{" in target or "." not in target:
            if generic:
                return "it chooses its targets while running"
            continue
        for entity_id in target.split(","):
            if reason := _entity_reason(hass, entity_id.strip(), extra, seen):
                return f"it controls {entity_id.strip()}, and {reason}"
    return None

