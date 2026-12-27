"""The sidebar panel: what was learned, how it is used, and a way to try a sentence."""

from collections import Counter
import hashlib
from pathlib import Path
from typing import Any

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.components.conversation import ConversationInput
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import area_registry as ar, device_registry as dr, intent
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from . import targets as tg
from .const import (
    DOMAIN,
    METADATA_KEY,
    PANEL_FILENAME,
    PANEL_PATH,
    PANEL_URL,
    SIGNAL_UPDATED,
    STATUS_APPROVED,
)
from .context_adapter import async_recognize
from .generalize import readable
from .guard import READ_ONLY_INTENTS
from .learner import Learner
from .normalize import normalize_text
from .repairs import describe_translation
from .sensitive import sensitive_reason

_SHOWN_HISTORY = 100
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
    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL_PATH,
        webcomponent_name="assist-learner-panel",
        sidebar_title="Learned commands",
        sidebar_icon="mdi:account-voice",
        module_url=f"{PANEL_URL}?v={digest}",
        require_admin=True,
    )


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
        ws_subscribe, ws_update_rule, ws_delete_rule, ws_update_alias, ws_delete_alias,
        ws_test, ws_clear_history,
    ):
        websocket_api.async_register_command(hass, command)


def _learner(hass: HomeAssistant) -> Learner | None:
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    return entries[0].runtime_data if entries else None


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
            learner.approvals.async_available(learner.options.get("approval_devices") or [])
        ),
        "rules": [
            {
                "id": entry["id"],
                "rev": entry.get("updated"),
                "sentence": entry["sentence"],
                "readable": readable(entry["sentence"], entry.get("domain")),
                "heard": entry.get("raw_text"),
                "action": describe_translation(entry),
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
        "daily": dict(sorted(data["daily"].items())[-_SHOWN_DAYS:]),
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

    @callback
    def send() -> None:
        connection.send_message(websocket_api.event_message(msg["id"], snapshot(hass)))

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
    done = learner and await learner.async_forget(msg["rule_id"])
    _finish(connection, msg, None if done else "That command is already gone.")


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
    connection.send_result(msg["id"])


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
    found = await async_recognize(
        hass,
        ConversationInput(
            text=text,
            context=context,
            conversation_id=None,
            device_id=device_id,
            satellite_id=None,
            language=hass.config.language,
            agent_id="",
        ),
        strict=True,
    )
    if not found:
        return {"outcome": "ai"}
    result = found[0]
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
    extra = learner.sensitive if learner else ()
    outcome["targets"] = [
        {
            "entity_id": entity_id,
            "name": tg.entity_name(hass, entity_id),
            "approval": sensitive_reason(hass, entity_id, extra),
        }
        for entity_id in entity_ids
    ]
    return outcome
