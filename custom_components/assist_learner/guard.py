"""Checks every Assist action before it is dispatched.

Local sentences and AI tools both end up in an intent handler or in a tool of
the Assist API. Both are wrapped here, so the checks hold for every pipeline
and agent, not only for ours:

* a sensitive target is held until a phone approves it;
* a target the AI guessed is held until the user confirms it;
* one request never runs the same action twice.
"""

import asyncio
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from copy import deepcopy
import dataclasses
from dataclasses import dataclass, field
import json
import logging
import re
from typing import Any

from homeassistant.components import conversation
from homeassistant.components.homeassistant import async_should_expose
from homeassistant.const import EVENT_COMPONENT_LOADED
from homeassistant.core import CALLBACK_TYPE, Context, HomeAssistant, State, callback
from homeassistant.helpers import area_registry as ar, intent, llm

from . import targets as tg
from .adjust import INTENT_ADJUST_LIGHT
from .approval import Approvals, Decision
from .const import DOMAIN
from .normalize import contains_phrase, normalize_text
from .sensitive import _walk, sensitive_reason

_LOGGER = logging.getLogger(__name__)

# Answering these changes nothing.
READ_ONLY_INTENTS = frozenset(
    {
        "HassClimateGetTemperature", "HassGetCurrentDate", "HassGetCurrentTime", "HassGetState",
        "HassGetWeather", "HassNevermind", "HassRespond", "HassShoppingListLastItems",
        "HassTimerStatus",
    }
)
# In these a `name` slot isn't an entity the user pointed at.
_UNTARGETED_PLATFORMS = frozenset({"shopping_list", "todo"})
_EVERYTHING = frozenset({"all", "every", "everything", "everywhere", "whole", "entire", "house", "home"})
_RELATIVE = re.compile(
    r"\b(warmer|cooler|colder|brighter|dimmer|darker|brighten|dim|a (?:bit|little|touch) (?:more|less))\b"
)


@dataclass(slots=True)
class Action:
    """One thing that ran, or may have run, during a turn."""

    intent_type: str
    tool_name: str | None
    slots: dict[str, Any]
    entities: list[str]
    status: str  # "done", "partial", "failed" or "unknown"


@dataclass(slots=True)
class Clarify:
    """A guessed action, held until the user says what they meant."""

    intent_type: str
    slots: dict[str, Any]
    domains: set[str]
    # What to suggest. None when nothing fits well enough to name.
    entity_id: str | None = None
    area_id: str | None = None


@dataclass(slots=True)
class Turn:
    """One user request being handled by our agent."""

    text: str
    language: str
    context: Context
    conversation_id: str
    device_id: str | None = None
    satellite_id: str | None = None
    # "local", "ai", or "confirmed" once the user has named the target.
    phase: str = "local"
    confirmed: frozenset[str] | None = None
    actions: list[Action] = field(default_factory=list)
    question: Clarify | None = None
    # Set when an approval was requested or refused. Replaces the AI's wording.
    notice: str | None = None
    sensitive: bool = False
    closed: bool = False
    seen: dict[str, Any] = field(default_factory=dict)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    @property
    def acted(self) -> bool:
        """Whether anything ran or may have run."""
        return any(action.status != "failed" for action in self.actions)

    @property
    def uncertain(self) -> bool:
        """Whether something may have run without us knowing."""
        return any(action.status == "unknown" for action in self.actions)


current_turn: ContextVar[Turn | None] = ContextVar("assist_learner_turn", default=None)
_tool_name: ContextVar[str | None] = ContextVar("assist_learner_tool", default=None)
_raw_slots: ContextVar[dict[str, Any] | None] = ContextVar("assist_learner_slots", default=None)
# Set only while an approved action runs, to the entities the phone was shown.
_approved: ContextVar[frozenset[str] | None] = ContextVar("assist_learner_approved", default=None)

# Set while an action runs. A script or saved command may start further ones, which
# are part of it: they still need approval, but aren't a new request.
_inside: ContextVar[bool] = ContextVar("assist_learner_inside", default=False)


def _refuse(intent_obj: intent.Intent, text: str) -> intent.IntentResponse:
    # FAILED_TO_HANDLE is final: the caller won't hand the request to another agent.
    response = intent.IntentResponse(language=intent_obj.language, intent=intent_obj)
    response.async_set_error(intent.IntentResponseErrorCode.FAILED_TO_HANDLE, text)
    return response


def _slot_values(slots: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value["value"] if isinstance(value, dict) and "value" in value else value
        for key, value in slots.items()
        if not key.startswith("preferred_")
    }


_VERBS = {
    ("lock", "HassTurnOn"): "Lock",
    ("lock", "HassTurnOff"): "Unlock",
    ("cover", "HassTurnOn"): "Open",
    ("cover", "HassTurnOff"): "Close",
    ("valve", "HassTurnOn"): "Open",
    ("valve", "HassTurnOff"): "Close",
    ("button", "HassTurnOn"): "Press",
    ("script", "HassTurnOn"): "Run",
    ("scene", "HassTurnOn"): "Activate",
}


def describe(hass: HomeAssistant, intent_type: str, slots: dict[str, Any], ids: list[str]) -> str:
    """Say exactly what would happen, for the approval request."""
    parts = []
    for entity_id in ids:
        domain = entity_id.partition(".")[0]
        verb = _VERBS.get((domain, intent_type)) or {
            "HassTurnOn": "Turn on",
            "HassTurnOff": "Turn off",
        }.get(intent_type)
        if verb is None:
            words = re.sub(r"^Hass|^AssistLearner", "", intent_type)
            verb = re.sub(r"(?<!^)(?=[A-Z])", " ", words).capitalize()
        name = tg.entity_name(hass, entity_id)
        area = tg.entity_area(hass, entity_id)
        parts.append(f"{verb} {name}" + (f" ({area.name})" if area else ""))
    extra = ", ".join(
        f"{key} {value}"
        for key, value in slots.items()
        if key not in ("name", "area", "floor", "domain", "device_class") and value not in (None, "")
    )
    return "; ".join(parts) + (f". Settings: {extra}" if extra else "")


class Guard:
    """Wraps intent handlers and the Assist API while the integration is loaded."""

    def __init__(
        self,
        hass: HomeAssistant,
        approvals: Approvals,
        options: Callable[[], dict[str, Any]],
        agent_id: Callable[[], str | None],
        run_background: Callable[[Awaitable[None], str], asyncio.Task],
        on_outcome: Callable[[Decision, str, str | None, str | None], Awaitable[None]],
    ) -> None:
        """Initialize. `options` returns {"devices": [...], "extra": [...]}."""
        self._hass = hass
        self._approvals = approvals
        self._options = options
        self._agent_id = agent_id
        self._run_background = run_background
        self._on_outcome = on_outcome
        self._undo: dict[int, tuple[Any, tuple[str, ...]]] = {}
        self._waiting: asyncio.Task | None = None
        self._waiting_for: str | None = None
        # From here on the action is running and can't be withdrawn.
        self._running = False

    @property
    def waiting(self) -> bool:
        """Whether an approval request is open."""
        return self._waiting is not None and not self._waiting.done()

    # -- installing ---------------------------------------------------------

    @callback
    def async_start(self) -> CALLBACK_TYPE:
        """Install now and after every component that loads later."""
        self.async_install()
        unsub = self._hass.bus.async_listen(
            EVENT_COMPONENT_LOADED, callback(lambda _event: self.async_install())
        )

        @callback
        def stop() -> None:
            unsub()
            if self._waiting:
                self._waiting.cancel()
            for target, names in self._undo.values():
                for name in names:
                    target.__dict__.pop(name, None)
            self._undo.clear()

        return stop

    @callback
    def async_install(self) -> None:
        """Wrap whatever isn't wrapped yet. Safe to call often."""
        for handler in intent.async_get(self._hass):
            if id(handler) in self._undo or handler.intent_type in READ_ONLY_INTENTS:
                continue
            if isinstance(handler, intent.DynamicServiceIntentHandler):
                self._wrap_service_handler(handler)
            else:
                self._wrap_other_handler(handler)
        for api in llm.async_get_apis(self._hass):
            if api.id == llm.LLM_API_ASSIST and id(api) not in self._undo:
                self._wrap_api(api)

    def _remember(self, target: Any, *names: str) -> None:
        self._undo[id(target)] = (target, names)

    def _wrap_service_handler(self, handler: intent.DynamicServiceIntentHandler) -> None:
        run, run_states = handler.async_handle, handler.async_handle_states

        async def async_handle(intent_obj: intent.Intent) -> intent.IntentResponse:
            # Validation rewrites the slots, for example a colour name to RGB.
            token = _raw_slots.set(deepcopy(intent_obj.slots))
            try:
                return await run(intent_obj)
            finally:
                _raw_slots.reset(token)

        async def async_handle_states(
            intent_obj, match_result, match_constraints, match_preferences=None
        ) -> intent.IntentResponse:
            async def dispatch(states: list[State]) -> intent.IntentResponse:
                match_result.states = states
                return await run_states(
                    intent_obj, match_result, match_constraints, match_preferences
                )

            @callback
            def rematch() -> list[State]:
                found = intent.async_match_targets(self._hass, match_constraints, match_preferences)
                return found.states if found.is_match else []

            return await self._async_check(
                intent_obj, list(match_result.states), dispatch, rematch
            )

        handler.async_handle = async_handle
        handler.async_handle_states = async_handle_states
        self._remember(handler, "async_handle", "async_handle_states")

    def _wrap_other_handler(self, handler: intent.IntentHandler) -> None:
        run = handler.async_handle
        platforms = handler.platforms or set()
        targeted = bool(platforms) and not platforms & _UNTARGETED_PLATFORMS

        async def async_handle(intent_obj: intent.Intent) -> intent.IntentResponse:
            token = _raw_slots.set(deepcopy(intent_obj.slots))
            try:

                @callback
                def match() -> list[State]:
                    if not targeted:
                        return []
                    return tg.preview(self._hass, _slot_values(intent_obj.slots), platforms)

                async def dispatch(_states: list[State]) -> intent.IntentResponse:
                    return await run(intent_obj)

                # An intent_script runs whatever actions the user gave it.
                config = getattr(handler, "config", None)
                script = config.get("action") if isinstance(config, dict) else None
                reason = None
                if script is not None:
                    sequence = getattr(script, "sequence", None)
                    reason = (
                        _walk(self._hass, sequence, self._extra, frozenset())
                        if sequence is not None
                        else "its actions can't be read"
                    )
                return await self._async_check(intent_obj, match(), dispatch, match, reason)
            finally:
                _raw_slots.reset(token)

        handler.async_handle = async_handle
        self._remember(handler, "async_handle")

    def _wrap_api(self, api: llm.API) -> None:
        get_instance = api.async_get_api_instance

        async def async_get_api_instance(llm_context: llm.LLMContext) -> llm.APIInstance:
            instance = await get_instance(llm_context)
            self.async_install()
            for tool in instance.tools:
                if "async_call" not in tool.__dict__:
                    self._wrap_tool(tool)
            return instance

        api.async_get_api_instance = async_get_api_instance
        self._remember(api, "async_get_api_instance")

    def _wrap_tool(self, tool: llm.Tool) -> None:
        call = tool.async_call

        async def async_call(hass, tool_input, llm_context):
            token = _tool_name.set(tool.name)
            try:
                if isinstance(tool, llm.ActionTool):
                    return await self._async_script(tool, call, tool_input, llm_context)
                if (
                    current_turn.get()
                    and hasattr(llm_context, "agent_id")
                    and (agent_id := self._agent_id())
                ):
                    # A delayed command must come back through our agent.
                    llm_context = dataclasses.replace(llm_context, agent_id=agent_id)
                if isinstance(tool, llm.IntentTool) or tool.annotations.read_only:
                    return await call(hass, tool_input, llm_context)
                if (turn := current_turn.get()) and (turn.closed or turn.uncertain):
                    return llm.ToolResult(data={"error": "This request has ended."}, error=True)
                action = Action(tool.name, tool.name, dict(tool_input.tool_args), [], "unknown")
                if turn:
                    turn.actions.append(action)
                result = await call(hass, tool_input, llm_context)
                action.status = "done"
                return result
            finally:
                _tool_name.reset(token)

        tool.async_call = async_call

    # -- checking -----------------------------------------------------------

    @property
    def _extra(self) -> frozenset[str]:
        return frozenset(self._options().get("extra") or ())

    async def _async_script(self, tool, call, tool_input, llm_context) -> Any:
        """Treat a script tool like turning the script on."""
        entity_id = f"script.{tool.name.partition('__')[2]}"
        args = dict(tool_input.tool_args)
        intent_obj = intent.Intent(
            self._hass,
            platform=llm_context.platform,
            # Arguments can't be written as a sentence, so keep the tool's own name.
            intent_type=tool.name if args else intent.INTENT_TURN_ON,
            slots={
                "name": {"value": tg.entity_name(self._hass, entity_id)},
                "domain": {"value": ["script"]},
                **({"arguments": {"value": args}} if args else {}),
            },
            text_input=None,
            context=llm_context.context or Context(),
            language=llm_context.language or self._hass.config.language,
            assistant=llm_context.assistant,
            device_id=llm_context.device_id,
        )
        outcome: list[Any] = []

        @callback
        def match() -> list[State]:
            state = self._hass.states.get(entity_id)
            exposed = async_should_expose(self._hass, conversation.DOMAIN, entity_id)
            return [state] if state and exposed else []

        async def dispatch(states: list[State]) -> intent.IntentResponse:
            outcome.append(await call(self._hass, tool_input, llm_context))
            response = intent_obj.create_response()
            response.async_set_results(
                [
                    intent.IntentResponseTarget(
                        name=state.name,
                        type=intent.IntentResponseTargetType.ENTITY,
                        id=state.entity_id,
                    )
                    for state in states
                ]
            )
            return response

        if not match():
            return llm.ToolResult(data={"error": "That script isn't available."}, error=True)
        response = await self._async_check(intent_obj, match(), dispatch, match)
        if outcome:
            return outcome[0]
        return llm.ToolResult(data=llm.IntentResponseDict(response), error=True)

    async def _async_check(
        self,
        intent_obj: intent.Intent,
        states: list[State],
        dispatch: Callable[[list[State]], Awaitable[intent.IntentResponse]],
        rematch: Callable[[], list[State]],
        reason: str | None = None,
    ) -> intent.IntentResponse:
        approved = _approved.get()
        if approved is not None:
            if {state.entity_id for state in states} != approved:
                return _refuse(intent_obj, "The target changed, so nothing was done.")
            return await dispatch(states)

        turn = current_turn.get()
        if turn is None or _inside.get():
            if held := self._hold_if_sensitive(intent_obj, states, dispatch, rematch, reason):
                return held
            return await dispatch(states)

        # Tool calls from one AI reply run at the same time.
        async with turn.lock:
            return await self._async_check_turn(
                turn, intent_obj, states, dispatch, rematch, reason
            )

    async def _async_check_turn(
        self, turn, intent_obj, states, dispatch, rematch, reason
    ) -> intent.IntentResponse:
        if turn.closed:
            return _refuse(intent_obj, "This request has ended.")
        if turn.uncertain:
            return _refuse(intent_obj, "An earlier step may not have finished, so I stopped.")
        raw = _raw_slots.get()
        slots = _slot_values(raw if raw is not None else intent_obj.slots)

        if turn.confirmed is not None:
            states = [state for state in states if state.entity_id in turn.confirmed]
            if not states:
                return _refuse(intent_obj, "That device isn't available any more.")
        elif turn.phase == "ai":
            if problem := self._check_ai_call(turn, intent_obj, slots, states):
                return problem

        key = json.dumps(
            [intent_obj.intent_type, slots, sorted(s.entity_id for s in states)],
            sort_keys=True,
            default=str,
        )
        if key in turn.seen:
            return turn.seen[key]
        if held := self._hold_if_sensitive(intent_obj, states, dispatch, rematch, reason):
            turn.seen[key] = held
            return held

        action = Action(
            intent_obj.intent_type,
            _tool_name.get(),
            slots,
            [state.entity_id for state in states],
            "unknown",
        )
        turn.actions.append(action)
        token = _inside.set(True)
        try:
            response = await dispatch(states)
        except intent.IntentError:
            # Some targets may have changed before the error.
            action.status = "unknown" if len(states) > 1 else "failed"
            raise
        finally:
            _inside.reset(token)
        if response.response_type is intent.IntentResponseType.ERROR:
            action.status = "failed"
        else:
            action.status = "partial" if response.failed_results else "done"
            if success := [
                target.id
                for target in response.success_results
                if target.type is intent.IntentResponseTargetType.ENTITY and target.id
            ]:
                action.entities = success
        turn.seen[key] = response
        return response

    def _check_ai_call(
        self, turn: Turn, intent_obj: intent.Intent, slots: dict[str, Any], states: list[State]
    ) -> intent.IntentResponse | None:
        """Hold a target the user didn't name, and turn down guessed absolutes."""
        text = normalize_text(turn.text)
        if intent_obj.intent_type.startswith("script__"):
            # Its arguments can't be carried over to an answer, so ask for a new request.
            if states and not tg.is_mentioned(self._hass, states[0].entity_id, text):
                turn.notice = f"If you want me to run {states[0].name}, please say its name."
                return _refuse(intent_obj, turn.notice)
            return None
        if (
            intent_obj.intent_type == "HassLightSet"
            and _RELATIVE.search(text)
            and not re.search(r"\d", text)
        ):
            return _refuse(
                intent_obj,
                f"The user asked for a relative change. Nothing was changed. "
                f"Call {DOMAIN}__{INTENT_ADJUST_LIGHT} instead.",
            )
        if not states:
            return None

        guess = Clarify(
            intent_obj.intent_type, slots, {state.domain for state in states}
        )
        named = slots.get("name")
        if named and named != "all":
            if all(tg.is_mentioned(self._hass, state.entity_id, text) for state in states):
                return None
            guess.entity_id = states[0].entity_id
        elif area_name := slots.get("area"):
            area = next(iter(intent.find_areas(area_name, ar.async_get(self._hass))), None)
            here = tg.request_area(self._hass, turn.device_id, turn.satellite_id)
            if area is None or (here and here.id == area.id):
                return None
            if any(contains_phrase(text, name) for name in (area.name, *area.aliases)):
                return None
            guess.area_id = area.id
        elif slots.get("floor") or len(states) == 1:
            if slots.get("floor") or tg.is_mentioned(self._hass, states[0].entity_id, text):
                return None
            guess.entity_id = states[0].entity_id
        elif set(text.split()) & _EVERYTHING:
            return None

        if turn.question is None:
            turn.question = guess
        return _refuse(
            intent_obj,
            "Nothing was done. The user is being asked which target they meant. "
            "Don't call another tool for this and don't ask yourself.",
        )

    # -- holding ------------------------------------------------------------

    def _hold_if_sensitive(
        self, intent_obj, states, dispatch, rematch, reason
    ) -> intent.IntentResponse | None:
        """Start an approval and return what to say, or None for an ordinary action."""
        extra = self._extra
        ids = sorted(state.entity_id for state in states)
        for entity_id in ids:
            reason = reason or sensitive_reason(self._hass, entity_id, extra)
        if reason is None:
            return None

        raw = _raw_slots.get()
        slots = _slot_values(raw if raw is not None else intent_obj.slots)
        summary = describe(self._hass, intent_obj.intent_type, slots, ids) or intent_obj.intent_type
        devices = self._options().get("devices") or []
        if self.waiting:
            text = f"I'm still waiting for approval to {_lower(self._waiting_for)}. Nothing else was done."
        elif not self._approvals.async_available(devices):
            text = (
                f"I can't {_lower(summary)}, because that needs approval on a phone "
                "and none is available."
            )
        else:
            area = tg.request_area(
                self._hass, intent_obj.device_id, intent_obj.satellite_id
            )
            shown = summary + (f". Asked from {area.name}" if area else "")
            self._waiting_for = summary
            self._running = False
            self._waiting = self._run_background(
                self._async_approve_and_run(
                    intent_obj, frozenset(ids), dispatch, rematch, shown, summary, devices, reason
                ),
                f"{DOMAIN} approval",
            )
            text = f"Approve it on your phone or watch to {_lower(summary)}. You have 30 seconds."
        if turn := current_turn.get():
            turn.notice = text
            turn.sensitive = True
        return _refuse(intent_obj, text)

    async def _async_approve_and_run(
        self, intent_obj, ids, dispatch, rematch, shown, summary, devices, reason
    ) -> None:
        # This task outlives the turn that asked.
        current_turn.set(None)
        _inside.set(False)
        decision = await self._approvals.async_request(devices, shown)
        error: str | None = None
        if decision is Decision.APPROVED:
            # Names, exposure and permissions may have changed while waiting.
            states = rematch()
            user_id = intent_obj.context.user_id
            user = await self._hass.auth.async_get_user(user_id) if user_id else None
            if {state.entity_id for state in states} != ids:
                error = "the target changed"
            elif user_id and (user is None or not user.is_active):
                error = "the account that asked is no longer active"
            else:
                _approved.set(ids)
                self._running = True
                try:
                    response = await dispatch(states)
                    if response.response_type is intent.IntentResponseType.ERROR:
                        error = response.speech.get("plain", {}).get("speech") or "it failed"
                    elif response.failed_results:
                        error = "only part of it worked"
                except Exception as err:  # noqa: BLE001
                    _LOGGER.warning("Approved action failed: %s", err)
                    error = "it failed, or didn't finish"
        _LOGGER.info("Approval for %r (%s): %s", summary, reason, decision)
        await self._on_outcome(decision, summary, error, intent_obj.satellite_id)

    @callback
    def async_cancel_approval(self) -> str | None:
        """Withdraw the waiting approval. Returns what it was for."""
        if not self.waiting or self._running:
            return None
        self._waiting.cancel()
        return self._waiting_for


def _lower(text: str | None) -> str:
    return text[:1].lower() + text[1:] if text else "do that"

