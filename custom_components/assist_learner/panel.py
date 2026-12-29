"""The sidebar panel: what was learned, how it is used, and a way to try a sentence."""

from collections import Counter
from dataclasses import replace
import hashlib
import logging
from pathlib import Path
import re
from typing import Any

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.components.conversation import ConversationInput, async_get_agent
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import area_registry as ar, device_registry as dr, intent
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from . import targets as tg
from .adjust import INTENT_ADJUST_LIGHT
from .const import (
    CONF_APPROVAL_DEVICES,
    DOMAIN,
    METADATA_KEY,
    PANEL_FILENAME,
    PANEL_PATH,
    PANEL_URL,
    SIGNAL_UPDATED,
    STATUS_APPROVED,
)
from .compound import async_known_parts
from .context_adapter import async_recognize
from .dialogue import strip_wake_word
from .generalize import readable
from .guard import READ_ONLY_INTENTS
from .learner import Learner
from .normalize import normalize_text
from .sensitive import sensitive_reason, sentence_reason

_LOGGER = logging.getLogger(__name__)

_SHOWN_HISTORY = 300
_SHOWN_DAYS = 30


async def async_register_panel(hass: HomeAssistant) -> None:
    """Serve the panel's script and add it to the sidebar for admins."""
    if "frontend" not in hass.config.components:
        return
    from homeassistant.components import panel_custom  # noqa: PLC0415
    from homeassistant.components.http import StaticPathConfig  # noqa: PLC0415

    path = Path(__file__).parent / "frontend" / PANEL_FILENAME
    if DOMAIN + "_panel_served" not in hass.data:
        hass.data[DOMAIN + "_panel_served"] = True
        await hass.http.async_register_static_paths([StaticPathConfig(PANEL_URL, str(path))])
    digest = await hass.async_add_executor_job(
        lambda: hashlib.sha256(path.read_bytes()).hexdigest()[:12]
    )
    try:
        await panel_custom.async_register_panel(
            hass,
            frontend_url_path=PANEL_PATH,
            webcomponent_name="assist-learner-panel",
            sidebar_title="Learned commands",
            sidebar_icon="mdi:account-voice",
            module_url=f"{PANEL_URL}?v={digest}",
            require_admin=True,
        )
    except ValueError as err:
        # Something else uses the address. Voice commands matter more than the panel.
        _LOGGER.error("The Learned commands panel isn't available: %s", err)


@callback
def async_remove_panel(hass: HomeAssistant) -> None:
    """Take the panel out of the sidebar."""
    if "frontend" not in hass.config.components:
        return
    from homeassistant.components.frontend import async_remove_panel as remove  # noqa: PLC0415

    remove(hass, PANEL_PATH, warn_if_unknown=False)


@callback
def async_register_commands(hass: HomeAssistant) -> None:
    """Register the panel's websocket commands."""
    for command in (
        ws_subscribe, ws_update_rule, ws_delete_rule, ws_change_rules, ws_update_alias,
        ws_delete_alias, ws_test, ws_clear_history,
    ):
        websocket_api.async_register_command(hass, command)


def _learner(hass: HomeAssistant) -> Learner | None:
    # The first update is sent just before setup counts as finished.
    ready = (ConfigEntryState.LOADED, ConfigEntryState.SETUP_IN_PROGRESS)
    return next(
        (
            entry.runtime_data
            for entry in hass.config_entries.async_entries(DOMAIN)
            if entry.state in ready and getattr(entry, "runtime_data", None)
        ),
        None,
    )


_ACTIONS = {
    "HassTurnOn": "Turns on",
    "HassTurnOff": "Turns off",
    "HassLightSet": "Sets a light",
    "HassClimateSetTemperature": "Sets the temperature",
    "HassSetVolume": "Sets the volume",
    "HassSetPosition": "Sets the position",
}


def _plain_action(entry: dict[str, Any]) -> str:
    """Say what a rule does, without intent names."""
    parts = []
    for call in entry.get("calls") or []:
        name = call["name"].partition("__")[2] or call["name"]
        slots = dict(call.get("slots", call.get("args", {})))
        if name == INTENT_ADJUST_LIGHT:
            what = f"Makes lights {slots.pop('adjustment', 'different')}"
        elif call["name"].startswith("script__"):
            what = f"Runs the script {name.replace('_', ' ')}"
        else:
            words = re.sub(r"(?<!^)(?=[A-Z])", " ", name.removeprefix("Hass")).lower()
            what = _ACTIONS.get(name) or words.capitalize()
        target = slots.pop("name", None) or slots.pop("area", None)
        domain = slots.pop("domain", None)
        domain = domain[0] if isinstance(domain, list) and domain else domain
        if target:
            what += f" {target}" if what.startswith("Turns") else f" for {target}"
        elif what in ("Turns on", "Turns off"):
            what += f" the {str(domain or 'device').replace('_', ' ')} you name"
        extra = ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in slots.items() if v not in (None, "", []))
        parts.append(what + (f" ({extra})" if extra else ""))
    return ", then ".join(parts)


@callback
def snapshot(hass: HomeAssistant) -> dict[str, Any]:
    """Everything the panel shows."""
    learner = _learner(hass)
    if learner is None:
        return {"loaded": False}
    data = learner.store.data
    ai_state = hass.states.get(learner.ai_agent) if learner.ai_agent else None
    asked = Counter(
        normalize_text(event["text"]) for event in data["history"] if event["source"] == "ai"
    )
    return {
        "loaded": True,
        "ai": {
            "name": ai_state.name if ai_state else learner.ai_agent,
            "available": bool(ai_state and ai_state.state != "unavailable"),
        },
        "approvals": bool(
            learner.approvals.async_available(learner.options.get(CONF_APPROVAL_DEVICES) or [])
        ),
        "rules": [
            {
                "id": entry["id"],
                "rev": entry.get("updated"),
                "sentence": entry["sentence"],
                "readable": readable(entry["sentence"], entry.get("domain")),
                "heard": entry.get("raw_text"),
                "action": _plain_action(entry),
                "kind": "routine" if entry.get("replay_only") else entry.get("domain") or "other",
                "enabled": entry.get("enabled", True),
                "problem": entry.get("stale_reason") or entry.get("export_error"),
                "uses": entry.get("uses", 0),
                "last_used": entry.get("last_used"),
                "created": entry["created"],
            }
            for entry in reversed(learner.store.by_status(STATUS_APPROVED))
        ],
        "aliases": [
            {
                "id": alias["id"],
                "alias": alias["alias"],
                "entity_id": alias["entity_id"],
                "name": tg.entity_name(hass, alias["entity_id"]),
                "enabled": alias["enabled"],
                "created": alias["created"],
            }
            for alias in reversed(list(data["aliases"].values()))
        ],
        "history": data["history"][: -_SHOWN_HISTORY - 1 : -1],
        # Copied, because the counters change in place and are compared later.
        "daily": {day: dict(n) for day, n in sorted(data["daily"].items())[-_SHOWN_DAYS:]},
        "repeated": [
            {"text": text, "count": count} for text, count in asked.most_common(5) if count > 1
        ],
        "rooms": [
            {"id": area.id, "name": area.name}
            for area in sorted(ar.async_get(hass).async_list_areas(), key=lambda a: a.name)
        ],
    }


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/panel/subscribe"})
@websocket_api.require_admin
@callback
def ws_subscribe(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Send the snapshot now and after every change."""

    sent: dict[str, Any] = {}

    @callback
    def send() -> None:
        # Every request changes something, so only what is new goes out. With hundreds
        # of commands the full list would be sent again for each one.
        update: dict[str, Any] = {}
        for key, value in snapshot(hass).items():
            if key == "rules":
                before, now = sent.get(key, {}), {rule["id"]: rule for rule in value}
                changed = [rule for rule in value if before.get(rule["id"]) != rule]
                gone = [rule_id for rule_id in before if rule_id not in now]
                if changed or gone or key not in sent:
                    # After a reconnect the panel may still hold rules that are gone.
                    update[key] = {"set": changed, "gone": gone, "all": key not in sent}
                sent[key] = now
            elif key not in sent or sent[key] != value:
                update[key] = sent[key] = value
        if update:
            connection.send_message(websocket_api.event_message(msg["id"], update))

    connection.subscriptions[msg["id"]] = async_dispatcher_connect(hass, SIGNAL_UPDATED, send)
    connection.send_result(msg["id"])
    send()


def _finish(
    connection: websocket_api.ActiveConnection, msg: dict[str, Any], problem: str | None
) -> None:
    if problem:
        connection.send_error(msg["id"], "not_saved", problem)
    else:
        connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/panel/rule/update",
        vol.Required("rule_id"): str,
        vol.Required("rev"): vol.Any(str, None),
        vol.Optional("sentence"): vol.All(str, vol.Length(1, 250)),
        vol.Optional("enabled"): bool,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_update_rule(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Edit a rule, or turn it on or off."""
    learner = _learner(hass)
    problem = "Assist Learner isn't running."
    if learner:
        problem = await learner.async_update_rule(
            msg["rule_id"], msg["rev"], msg.get("sentence"), msg.get("enabled")
        )
    _finish(connection, msg, problem)


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/panel/rule/delete", vol.Required("rule_id"): str}
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_delete_rule(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Delete a rule."""
    learner = _learner(hass)
    problem = "Assist Learner isn't running."
    if learner:
        problem = await learner.async_change_rules([msg["rule_id"]], "delete")
    _finish(connection, msg, problem)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/panel/rule/bulk",
        vol.Required("rule_ids"): vol.All([str], vol.Length(1, 1000)),
        vol.Required("change"): vol.In(("enable", "disable", "delete")),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_change_rules(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Turn many rules on or off, or delete them."""
    learner = _learner(hass)
    problem = "Assist Learner isn't running."
    if learner:
        problem = await learner.async_change_rules(msg["rule_ids"], msg["change"])
    _finish(connection, msg, problem)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/panel/alias/update",
        vol.Required("alias_id"): str,
        vol.Optional("alias"): vol.All(str, vol.Length(1, 60)),
        vol.Optional("enabled"): bool,
    }
)
@websocket_api.require_admin
@callback
def ws_update_alias(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Rename an alias, or turn it on or off."""
    learner = _learner(hass)
    problem = "Assist Learner isn't running."
    if learner:
        problem = learner.async_update_alias(msg["alias_id"], msg.get("alias"), msg.get("enabled"))
    _finish(connection, msg, problem)


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/panel/alias/delete", vol.Required("alias_id"): str}
)
@websocket_api.require_admin
@callback
def ws_delete_alias(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Delete an alias here and in Home Assistant."""
    learner = _learner(hass)
    done = learner and learner.async_delete_alias(msg["alias_id"])
    _finish(connection, msg, None if done else "That name is already gone.")


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/panel/history/clear"})
@websocket_api.require_admin
@callback
def ws_clear_history(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Forget what was said."""
    if learner := _learner(hass):
        learner.async_clear_history()
    _finish(connection, msg, None if learner else "Assist Learner isn't running.")


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/panel/test",
        vol.Required("text"): vol.All(str, vol.Length(1, 250)),
        vol.Optional("area_id"): vol.Any(str, None),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_test(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Say what a sentence would do. Nothing runs."""
    connection.send_result(
        msg["id"], await async_test(hass, msg["text"], msg.get("area_id"), connection.context(msg))
    )


async def async_test(
    hass: HomeAssistant, text: str, area_id: str | None, context: Any
) -> dict[str, Any]:
    """Match a sentence as if it came from a room, without running it."""
    learner = _learner(hass)
    device_id = next(
        (
            device.id
            for device in dr.async_entries_for_area(dr.async_get(hass), area_id or "")
            if device.disabled_by is None
        ),
        None,
    )
    request = ConversationInput(
        text=text,
        context=context,
        conversation_id=None,
        device_id=device_id,
        satellite_id=None,
        language=hass.config.language,
        agent_id="",
    )
    extra = learner.sensitive if learner else ()
    # Sentence triggers go first, as in a real request.
    if trigger := await async_get_agent(hass).async_recognize_sentence_trigger(request):
        sentences = [
            match.intent_sentence.text
            for match in trigger.matched_triggers.values()
            if match.intent_sentence is not None
        ]
        return {"outcome": "trigger", "approval": sentence_reason(hass, sentences, extra)}
    request = replace(request, text=strip_wake_word(text))
    found = await async_recognize(hass, request, strict=True)
    if found and (outcome := _would_do(hass, learner, found[0], extra)):
        return outcome
    # The whole sentence comes first, then its parts, as in a real request.
    parts = [
        {"text": part, **outcome}
        for part, result in await async_known_parts(hass, request)
        if (outcome := _would_do(hass, learner, result, extra))
    ]
    return {"outcome": "parts", "parts": parts} if parts else {"outcome": "ai"}


@callback
def _would_do(
    hass: HomeAssistant, learner: Learner | None, result: Any, extra: Any
) -> dict[str, Any] | None:
    """Explain what a match would do, or None if Assist would pass the sentence on."""
    metadata = result.intent_metadata or {}
    slots = {name: entity.value for name, entity in result.entities.items()}
    rule = learner.store.get(metadata.get(METADATA_KEY) or "") if learner else None
    outcome = {
        "outcome": "rule" if rule else "custom" if metadata.get("hass_custom_sentence") else "builtin",
        "rule_id": rule["id"] if rule else None,
        "intent": result.intent.name,
        "question": result.intent.name in READ_ONLY_INTENTS,
        "slots": {
            name: value
            for name, value in slots.items()
            if name not in ("name", "area", "floor", "domain", "assist_learner_entry")
        },
        "targets": [],
    }
    if rule and rule.get("replay_only"):
        entity_ids = rule["entities"]
    else:
        handler = next(
            (h for h in intent.async_get(hass) if h.intent_type == result.intent.name), None
        )
        domains = slots.get("domain") or getattr(handler, "required_domains", None) or ()
        domains = {domains} if isinstance(domains, str) else set(domains)
        entity_ids = [s.entity_id for s in tg.preview(hass, slots, domains)]
        if not entity_ids and isinstance(handler, intent.DynamicServiceIntentHandler):
            # Without a device to act on, Assist passes the sentence on.
            return None
    outcome["targets"] = [
        {
            "entity_id": entity_id,
            "name": tg.entity_name(hass, entity_id),
            "approval": sensitive_reason(hass, entity_id, extra),
        }
        for entity_id in entity_ids
    ]
    return outcome
