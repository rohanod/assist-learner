"""Coordinates capture, the candidate store, review, and export."""

import asyncio
import dataclasses
from datetime import datetime
import logging
from typing import Any
import uuid

from homeassistant.components.conversation import ConversationInput
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, Context, Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
    intent,
    issue_registry as ir,
)
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.start import async_at_started
from homeassistant.util import dt as dt_util

from .aliases import add_alias, alias_problem, remove_alias
from .approval import Decision
from .capture import ChatLogCapture
from .const import (
    CONF_APPROVAL_DEVICES,
    CONF_FALLBACK_AGENT,
    CONF_SENSITIVE,
    METADATA_KEY,
    CONF_EXTRA_DENYLIST,
    CONF_LANGUAGE,
    CONF_REPLAY,
    CONF_THRESHOLD,
    DECISION_APPROVE,
    DECISION_REJECT,
    DEFAULT_THRESHOLD,
    DOMAIN,
    IDLE_TIMEOUT,
    ISSUES_URL,
    ISSUE_CAPTURE_PAUSED,
    ISSUE_EXPORT_FAILED,
    ISSUE_REVIEW,
    ISSUE_WATCHDOG,
    SIGNAL_UPDATED,
    STATUS_APPROVED,
    STATUS_PROPOSED,
    WATCHDOG_INTERVAL,
    WATCHDOG_WINDOW,
)
from .context_adapter import async_recognize, unsupported_reason
from .eligibility import evaluate
from .exporter import ExportResult, async_export
from .generalize import Rule, opposite, placeholders
from .guard import Policy, async_get_guard
from .models import Exchange
from .normalize import normalize_text
from .sensitive import sensitive_entities
from .store import LearnerStore
from .targets import entity_names, preview, request_area

_LOGGER = logging.getLogger(__name__)

_ENTITY_CHANGES_THAT_STALE = frozenset(
    {"entity_id", "name", "area_id", "device_id", "disabled_by"}
)


class Learner:
    """Owns everything that runs while the config entry is loaded."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Initialize."""
        self.hass = hass
        self.entry = entry
        self.store = LearnerStore(hass)
        self.capture = ChatLogCapture(
            hass, self._on_exchange, self._on_adapter_error, IDLE_TIMEOUT
        )
        self.started = dt_util.utcnow()
        self.capture_paused: str | None = None
        self.last_export: datetime | None = None
        self.last_export_result: ExportResult | None = None
        self.last_tool_exchange: datetime | None = None
        self.last_rejection: dict[str, Any] | None = None
        self._export_lock = asyncio.Lock()
        # Conversations our own agent took part in. It asks for consent itself.
        self.handled: set[str] = set()
        self.agent_entity_id: str | None = None
        self.guard = async_get_guard(hass)
        self.approvals = self.guard.approvals
        self._unsubs: list[CALLBACK_TYPE] = []

    @property
    def options(self) -> dict[str, Any]:
        """Effective options."""
        return {**self.entry.data, **self.entry.options}

    @property
    def threshold(self) -> int:
        """Agreeing runs needed before a proposal."""
        return int(self.options.get(CONF_THRESHOLD, DEFAULT_THRESHOLD))

    @property
    def language(self) -> str:
        """Default language for export."""
        return self.options.get(CONF_LANGUAGE) or self.hass.config.language

    @property
    def replay(self) -> bool:
        """Whether replay-only entries are exported for the replay intent."""
        return bool(self.options.get(CONF_REPLAY))

    @property
    def sensitive(self) -> list[str]:
        """Entities and domains the user marked as sensitive."""
        return [
            *(self.options.get(CONF_SENSITIVE) or ()),
            *(self.options.get(CONF_EXTRA_DENYLIST) or ()),
        ]

    @callback
    def is_sensitive(self, entity_ids: list[str]) -> bool:
        """Whether any of these must never be part of a rule."""
        return bool(sensitive_entities(self.hass, entity_ids, self.sensitive))

    @property
    def ai_agent(self) -> str | None:
        """The agent that is asked when nothing matches locally."""
        if chosen := self.options.get(CONF_FALLBACK_AGENT):
            return chosen
        return next(
            (
                entity_id
                for entity_id in sorted(self.hass.states.async_entity_ids("conversation"))
                if entity_id not in ("conversation.home_assistant", self.agent_entity_id)
            ),
            None,
        )

    @property
    def last_error(self) -> str | None:
        """Most recent error from any stage."""
        if self.capture_paused:
            return self.capture_paused
        if self.last_export_result and self.last_export_result.file_error:
            return self.last_export_result.file_error
        return self.capture.last_error

    async def async_start(self) -> None:
        """Load state and begin capturing."""
        self.guard.policy = Policy(
            devices=lambda: self.options.get(CONF_APPROVAL_DEVICES) or [],
            extra=lambda: self.sensitive,
            agent_id=lambda: self.agent_entity_id,
            on_outcome=self._on_approval_outcome,
        )
        await self.store.async_load()

        if reason := unsupported_reason():
            self._pause(reason)
        else:
            from homeassistant.components.conversation.chat_log import (  # noqa: PLC0415
                async_subscribe_chat_logs,
            )

            self._unsubs.append(
                async_subscribe_chat_logs(self.hass, self.capture.handle_event)
            )
            ir.async_delete_issue(self.hass, DOMAIN, ISSUE_CAPTURE_PAUSED)

        self._unsubs.append(
            self.hass.bus.async_listen(
                er.EVENT_ENTITY_REGISTRY_UPDATED, self._on_entity_registry_updated
            )
        )
        self._unsubs.append(
            self.hass.bus.async_listen(
                ar.EVENT_AREA_REGISTRY_UPDATED, self._on_area_registry_updated
            )
        )
        self._unsubs.append(
            async_track_time_interval(self.hass, self._watchdog, WATCHDOG_INTERVAL)
        )
        self.async_update_review_issue()
        if any(e["status"] == STATUS_APPROVED for e in self.store.entries.values()):

            async def export(_hass: HomeAssistant) -> None:
                await self.async_export()

            # Names are only complete once every integration has loaded.
            self._unsubs.append(async_at_started(self.hass, export))

    async def async_stop(self) -> None:
        """Stop capturing and flush state. The guard stays, and refuses until we're back."""
        self.guard.policy = None
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self.capture.async_shutdown()
        await self.store.async_save_now()

    @callback
    def _pause(self, reason: str) -> None:
        self.capture_paused = reason
        _LOGGER.warning("Assist Learner capture paused: %s", reason)
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            ISSUE_CAPTURE_PAUSED,
            is_fixable=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key=ISSUE_CAPTURE_PAUSED,
            translation_placeholders={"reason": reason, "issues_url": ISSUES_URL},
        )
        self._notify()

    @callback
    def _on_adapter_error(self, reason: str) -> None:
        if self.capture_paused != reason:
            self._pause(reason)

    @callback
    def _notify(self) -> None:
        async_dispatcher_send(self.hass, SIGNAL_UPDATED)

    @callback
    def _on_exchange(self, exchange: Exchange) -> None:
        if exchange.conversation_id in self.handled:
            self.handled.discard(exchange.conversation_id)
            return
        if any(not call.external for call in exchange.calls):
            self.last_tool_exchange = dt_util.utcnow()
        evaluation = evaluate(
            self.hass, exchange, self.sensitive
        )
        if not evaluation.eligible:
            _LOGGER.debug(
                "Not learning %r (conversation %s): %s",
                exchange.text,
                exchange.conversation_id,
                evaluation.reason,
            )
            self.last_rejection = {"reason": evaluation.reason, "at": dt_util.utcnow()}
            self._notify()
            return
        entry = self.store.async_record(evaluation, exchange.text, self.threshold)
        if entry is not None:
            _LOGGER.debug(
                "Learned %r as %s (conversation %s, %s, count %s): calls=%s entities=%s "
                "room_relative=%s replay_only=%s",
                entry["sentence"],
                entry["id"],
                exchange.conversation_id,
                entry["status"],
                entry["count"],
                entry["calls"],
                entry["entities"],
                entry["room_relative"],
                entry.get("replay_only_reason") or False,
            )
        else:
            _LOGGER.debug(
                "Eligible but not recorded %r (conversation %s): wording was rejected before",
                exchange.text,
                exchange.conversation_id,
            )
        self.async_update_review_issue()
        self._notify()

    @callback
    def async_update_review_issue(self) -> None:
        """Create or clear the grouped review issue."""
        proposed = self.store.by_status(STATUS_PROPOSED)
        if not proposed:
            ir.async_delete_issue(self.hass, DOMAIN, ISSUE_REVIEW)
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            ISSUE_REVIEW,
            is_fixable=True,
            is_persistent=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_REVIEW,
            translation_placeholders={"count": str(len(proposed))},
        )

    async def async_approve(self, entry_id: str, sentence: str | None = None) -> bool:
        """Approve and export."""
        if not self.store.async_approve(entry_id, sentence):
            return False
        self.async_update_review_issue()
        await self.async_export()
        return True

    async def async_reject(self, entry_id: str) -> bool:
        """Reject permanently and remove from the file if exported."""
        if not self.store.async_reject(entry_id):
            return False
        self.async_update_review_issue()
        await self.async_export()
        return True

    @callback
    def async_defer(self, entry_id: str) -> bool:
        """Drop a proposal from review until it's heard again."""
        if not self.store.async_defer(entry_id):
            return False
        self.async_update_review_issue()
        self._notify()
        return True

    async def async_review(
        self, decisions: list[tuple[str, str, str | None]]
    ) -> list[str]:
        """Apply (entry_id, decision, sentence) review decisions with one export.

        Returns the ids that couldn't be applied.
        """
        failed = []
        export = False
        for entry_id, decision, sentence in decisions:
            if decision == DECISION_APPROVE:
                applied = self.store.async_approve(entry_id, sentence)
                export |= applied
            elif decision == DECISION_REJECT:
                applied = self.store.async_reject(entry_id)
                export |= applied
            else:
                applied = self.store.async_defer(entry_id)
            if not applied:
                failed.append(entry_id)
        self.async_update_review_issue()
        if export:
            await self.async_export()
        else:
            self._notify()
        return failed

    async def async_forget(self, entry_id: str) -> bool:
        """Delete an entry and remove it from the file."""
        if not self.store.async_forget(entry_id):
            return False
        self.async_update_review_issue()
        result = await self.async_export()
        if result.file_error:
            _LOGGER.error("A deleted command may still work: %s", result.file_error)
        return True

    async def async_change_rules(self, rule_ids: list[str], change: str) -> str | None:
        """Turn off, turn on or delete many rules with one export.

        Returns why it didn't work. Then everything is as it was, because a command that
        looks deleted but still runs would be worse.
        """
        before = {
            rule_id: dict(entry) for rule_id in rule_ids if (entry := self.store.get(rule_id))
        }
        if not before:
            return "Those commands are already gone."
        for rule_id in before:
            if change == "delete":
                self.store.async_forget(rule_id)
            else:
                self.store.async_set_enabled(rule_id, change == "enable")
        if (error := (await self.async_export()).file_error) is None:
            return None
        self.store.entries.update(before)
        self.store.async_schedule_save()
        self._notify()
        return f"Nothing was changed, because the sentences file couldn't be written: {error}"

    @callback
    def async_learn_last(self) -> str | None:
        """Send the most recent eligible command straight to review."""
        entry_id = self.store.data.get("last_eligible")
        if not entry_id or not self.store.async_propose(entry_id):
            return None
        self.async_update_review_issue()
        self._notify()
        return entry_id

    @callback
    def async_log(self, **event: Any) -> None:
        """Record how a request was handled."""
        self.store.async_log(**event)
        self._notify()

    @callback
    def async_save_alias(self, entity_id: str, alias: str) -> str | None:
        """Save a second name in Home Assistant. Returns why it couldn't be saved."""
        # Checked again, because names may have changed since the question.
        if problem := alias_problem(self.hass, entity_id, alias):
            return problem
        if not add_alias(self.hass, entity_id, alias):
            return f"Home Assistant didn't keep “{alias}”."
        alias_id = uuid.uuid4().hex[:12]
        self.store.data["aliases"][alias_id] = {
            "id": alias_id,
            "entity_id": entity_id,
            "alias": alias,
            "enabled": True,
            "created": dt_util.utcnow().isoformat(),
        }
        self.store.async_schedule_save()
        self._notify()
        return None

    async def async_update_rule(
        self, rule_id: str, rev: str | None, sentence: str | None, enabled: bool | None
    ) -> str | None:
        """Change a rule. Returns why it couldn't be, and then keeps the old one working."""
        entry = self.store.get(rule_id)
        if entry is None or entry["status"] != STATUS_APPROVED:
            return "That command is already gone."
        if entry.get("updated") != rev:
            return "This command was changed somewhere else. Check it and try again."
        before = dict(entry)
        if sentence is not None and (sentence := " ".join(sentence.split())) != entry["sentence"]:
            if placeholders(sentence) != placeholders(entry["sentence"]):
                kept = ", ".join(sorted(placeholders(entry["sentence"]))) or "no { } parts"
                return f"Keep the same parts in braces: {kept}."
            entry["sentence"] = sentence
            entry["replace_block"] = True
            entry["user_sentence"] = False
        if enabled is not None:
            entry["enabled"] = enabled
        entry["updated"] = dt_util.utcnow().isoformat()
        entry["export_error"] = None

        result = await self.async_export()
        problem = result.file_error or result.errors.get(rule_id)
        if problem is None and entry.get("enabled", True):
            language = entry.get("language") or self.language
            problem = await self.async_verify(entry, self._test_input(entry, language))
        if problem is None:
            self.store.async_schedule_save()
            return None
        entry.clear()
        entry.update(before)
        await self.async_export()
        heard = entry.get("raw_text")
        return f"Not saved, because “{heard}” would stop working: {problem}."

    def _test_input(self, entry: dict[str, Any], language: str) -> ConversationInput:
        """A request from the room the rule was learned in."""
        device = next(
            iter(dr.async_entries_for_area(dr.async_get(self.hass), entry.get("area_id") or "")),
            None,
        )
        return ConversationInput(
            text="",
            context=Context(),
            conversation_id=None,
            device_id=device.id if device else None,
            satellite_id=None,
            language=language,
            agent_id=self.agent_entity_id or "",
        )

    @callback
    def async_update_alias(
        self, alias_id: str, alias: str | None, enabled: bool | None
    ) -> str | None:
        """Rename an alias or turn it on or off. Returns why it couldn't be."""
        item = self.store.data["aliases"].get(alias_id)
        if item is None:
            return "That name is already gone."
        entity_id, old = item["entity_id"], item["alias"]
        new = " ".join(alias.split()) if alias else old
        on = item["enabled"] if enabled is None else enabled
        if on and (new != old or not item["enabled"]):
            ignore = old if item["enabled"] else None
            if problem := alias_problem(self.hass, entity_id, new, ignore=ignore):
                return problem
        if item["enabled"] and (new != old or not on):
            remove_alias(self.hass, entity_id, old)
        if on and (new != old or not item["enabled"]) and not add_alias(self.hass, entity_id, new):
            if item["enabled"]:
                add_alias(self.hass, entity_id, old)
            return "Home Assistant couldn't save that name, because the entity is gone."
        item.update(alias=new, enabled=on)
        self.store.async_schedule_save()
        self._notify()
        return None

    @callback
    def async_delete_alias(self, alias_id: str) -> bool:
        """Delete an alias here and from the entity."""
        if (item := self.store.data["aliases"].pop(alias_id, None)) is None:
            return False
        if item["enabled"]:
            remove_alias(self.hass, item["entity_id"], item["alias"])
        self.store.async_schedule_save()
        self._notify()
        return True

    @callback
    def async_clear_history(self) -> None:
        """Forget what was said."""
        self.store.async_clear_history()
        self._notify()

    async def async_save_rule(
        self, rules: list[Rule], user_input: ConversationInput
    ) -> Rule | None:
        """Save the widest version that really works. Returns it, or None if none did."""
        for rule in rules:
            if not await self._async_try_rule(rule, user_input):
                continue
            if other := opposite(rule):
                await self._async_try_rule(other, user_input)
            await self.store.async_save_now()
            return rule
        return None

    async def _async_try_rule(self, rule: Rule, user_input: ConversationInput) -> bool:
        if self.is_sensitive(rule.entities):
            return False
        area = request_area(self.hass, user_input.device_id, user_input.satellite_id)
        entry = self.store.async_add_rule(rule, user_input.language, area.id if area else None)
        result = await self.async_export()
        problem = result.file_error or result.errors.get(entry["id"])
        if problem is None and entry["id"] in result.exported:
            problem = await self.async_verify(entry, user_input)
        if problem is None:
            return True
        _LOGGER.debug("Not keeping %r: %s", rule.sentence, problem)
        self.store.async_forget(entry["id"])
        await self.async_export()
        return False

    async def async_verify(
        self, entry: dict[str, Any], user_input: ConversationInput
    ) -> str | None:
        """Check the original wording against Home Assistant itself, without running it."""
        if entry.get("user_sentence"):
            # The user reworded it on purpose, so the original wording may no longer fit.
            return None
        found = await async_recognize(
            self.hass, dataclasses.replace(user_input, text=self._wording(entry)), strict=True
        )
        if not found or (found[0].intent_metadata or {}).get(METADATA_KEY) != entry["id"]:
            return "Home Assistant doesn't match the original wording to it"
        if entry.get("replay_only"):
            return None
        slots = {name: value.value for name, value in found[0].entities.items()}
        domains = {entity_id.partition(".")[0] for entity_id in entry["entities"]}
        targets = {state.entity_id for state in preview(self.hass, slots, domains)}
        wanted = {e for e in entry["entities"] if self.hass.states.get(e)}
        # For a room, some lights may have been off or unable to change.
        by_room = "name" not in slots and ("area" in slots or "floor" in slots)
        if not (wanted <= targets if by_room else wanted == targets):
            return "it would reach other devices than the original request did"
        return None

    def _wording(self, entry: dict[str, Any]) -> str:
        """The original wording, with the current name of the device or room."""
        if not entry.get("general"):
            return entry["raw_text"]
        text = entry["sample"]
        for key, said in entry["expect"].items():
            name = said
            if key == "name":
                names = entity_names(self.hass, entry["entities"][0])
                if names and said not in (normalize_text(n) for n in names):
                    name = names[0]
            text = text.replace(f"{{{key}}}", name)
        return text

    async def _on_approval_outcome(
        self, decision: Decision, summary: str, error: str | None, satellite_id: str | None
    ) -> None:
        """Say how an approval ended, on the phone if it matters and in the room if possible."""
        text = {
            Decision.APPROVED: f"Not done: {summary}. Reason: {error}." if error else f"Done: {summary}.",
            Decision.DENIED: f"Denied, so nothing was done: {summary}.",
            Decision.EXPIRED: f"Not approved in time, so nothing was done: {summary}.",
            Decision.UNAVAILABLE: f"Couldn't reach a phone, so nothing was done: {summary}.",
        }[decision]
        self.async_log(
            source="approval", text=summary, ok=decision is Decision.APPROVED and not error, note=decision
        )
        if error or decision is Decision.EXPIRED:
            await self.approvals.async_tell(self.options.get(CONF_APPROVAL_DEVICES) or [], text)
        if satellite_id and (state := self.hass.states.get(satellite_id)) and state.state == "idle":
            try:
                await self.hass.services.async_call(
                    "assist_satellite",
                    "announce",
                    {"entity_id": satellite_id, "message": text, "preannounce": False},
                    blocking=True,
                )
            except HomeAssistantError as err:
                _LOGGER.debug("Couldn't announce an approval result: %s", err)

    async def async_export(self) -> ExportResult:
        """Export approved entries and surface failures as a repair issue."""
        async with self._export_lock:
            result = await async_export(self.hass, self.store, self.language, self.replay)
        self.last_export = dt_util.utcnow()
        self.last_export_result = result
        if result.file_error or result.errors:
            details = result.file_error or "; ".join(
                f"{self._describe(entry_id)}: {error}"
                for entry_id, error in result.errors.items()
            )
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                ISSUE_EXPORT_FAILED,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=ISSUE_EXPORT_FAILED,
                translation_placeholders={"details": details},
            )
        else:
            ir.async_delete_issue(self.hass, DOMAIN, ISSUE_EXPORT_FAILED)
        self._notify()
        return result

    def _describe(self, entry_id: str) -> str:
        entry = self.store.get(entry_id)
        return f'"{entry["sentence"]}"' if entry else entry_id

    @callback
    def _watchdog(self, now: datetime) -> None:
        window_start = now - WATCHDOG_WINDOW
        silent = (
            self.capture_paused is None
            and self.started < window_start
            and self.capture.last_event is not None
            and self.capture.last_event > window_start
            and (self.last_tool_exchange is None or self.last_tool_exchange < window_start)
        )
        if silent:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                ISSUE_WATCHDOG,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=ISSUE_WATCHDOG,
                translation_placeholders={"issues_url": ISSUES_URL},
            )
        else:
            ir.async_delete_issue(self.hass, DOMAIN, ISSUE_WATCHDOG)

    @callback
    def _on_entity_registry_updated(self, event: Event) -> None:
        data = event.data
        action = data.get("action")
        if (old := data.get("old_entity_id")) and (new := data.get("entity_id")):
            self.store.async_rename_entity(old, new)
        if action == "remove":
            ids = {data.get("entity_id")}
            reason = "a target entity was removed"
        elif action == "update" and _ENTITY_CHANGES_THAT_STALE & set(
            data.get("changes") or {}
        ):
            ids = {data.get("entity_id"), data.get("old_entity_id")}
            reason = "a target entity was renamed or moved"
        else:
            return
        if self.store.async_mark_stale(
            # A general rule isn't about the entity it was learned with.
            lambda e: not e.get("general") and bool(ids & set(e.get("entities") or [])),
            reason,
        ):
            self._schedule_export()

    @callback
    def _on_area_registry_updated(self, event: Event) -> None:
        if event.data.get("action") not in ("remove", "update"):
            return
        area_id = event.data.get("area_id")
        area_reg = ar.async_get(self.hass)

        def _affected(entry: dict[str, Any]) -> bool:
            if entry.get("room_relative") and entry.get("area_id") == area_id:
                return event.data["action"] == "remove"
            for call in entry.get("calls") or []:
                area_name = (call.get("slots") or {}).get("area")
                if isinstance(area_name, str) and not list(
                    intent.find_areas(area_name, area_reg)
                ):
                    return True
            return False

        if self.store.async_mark_stale(_affected, "a target area was renamed or removed"):
            self._schedule_export()

    @callback
    def _schedule_export(self) -> None:
        self._notify()
        self.hass.async_create_task(self.async_export(), eager_start=False)
