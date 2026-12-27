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
# Domains that only stand in for something else, so their name is the best clue.
_GENERIC_DOMAINS = frozenset(
    {"automation", "button", "input_boolean", "input_button", "scene", "script", "switch"}
)
_VIRTUAL_TRIGGERS = frozenset({"button", "input_boolean", "input_button", "input_select"})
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
    if domain in _GENERIC_DOMAINS:
        words = set(normalize_text(state.name if state else "").split())
        words |= set(split_entity_id(entity_id)[1].split("_"))
        if found := sorted(words & _SENSITIVE_WORDS):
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
    if domain in _VIRTUAL_TRIGGERS:
        return _triggered_reason(hass, entity_id, extra, seen)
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


def _triggered_reason(
    hass: HomeAssistant, entity_id: str, extra: frozenset[str], seen: frozenset[str]
) -> str | None:
    """Follow a helper into the automations it can start."""
    if "automation" not in hass.config.components:
        return None
    from homeassistant.components.automation import automations_with_entity  # noqa: PLC0415

    for automation_id in automations_with_entity(hass, entity_id):
        if reason := _entity_reason(hass, automation_id, extra, seen):
            return f"it can start {automation_id}, and {reason}"
    return None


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
    generic = domain in ("homeassistant", "cover", "group", *_GENERIC_DOMAINS)
    targets: list[Any] = []
    for source in (node, node.get("target"), node.get("data")):
        if not isinstance(source, Mapping):
            if isinstance(source, str) and generic:
                return "it chooses its targets while running"
            continue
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

