"""Checks every Assist action before it is dispatched.

Local sentences and AI tools end up in an intent handler, a sentence trigger or
an LLM tool. All of them are wrapped here, so the checks hold for every pipeline
and agent, not only for ours:

* a sensitive target is held until a phone approves it;
* a target the AI guessed is held until the user confirms it;
* one request never runs the same action twice.

Apps that use Home Assistant's MCP server aren't Assist and are left alone.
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
from typing import Any, override

from homeassistant.components import conversation
from homeassistant.components.homeassistant import async_should_expose
from homeassistant.const import EVENT_COMPONENT_LOADED
from homeassistant.core import CALLBACK_TYPE, Context, HomeAssistant, State, callback
from homeassistant.helpers import area_registry as ar, floor_registry as fr, intent, llm
from homeassistant.util.hass_dict import HassKey

from . import targets as tg
from .adjust import INTENT_ADJUST_LIGHT
from .approval import Approvals, Decision
from .const import DOMAIN
from .normalize import contains_phrase, is_relative, normalize_text
from .sensitive import action_reason, sensitive_reason, sentence_reason, walk_actions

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
_HERE = re.compile(r"\b(here|this room)\b")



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
    # What the AI's call would have reached, and the tool it used.
    ids: list[str] = field(default_factory=list)
    tool_name: str | None = None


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
    guesses: list[Clarify] = field(default_factory=list)
    # Set when an approval was requested or refused. Replaces the AI's wording.
    notice: str | None = None
    sensitive: bool = False
    # Another guess was dropped, because it couldn't be asked about together.
    more: bool = False
    # The AI's question that this request answers with a yes.
    asked: str = ""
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


DATA_GUARD: HassKey[Guard] = HassKey("assist_learner_guard")
_CALL_ACTION = "homeassistant__call_action"
# Apps connected to Home Assistant's MCP server. They act for a signed-in user and
# aren't Assist, so they don't ask the phone. Assist sets its own platform, also when an
# app starts a conversation. Only an assistant that is itself given this server's tools,
# through the MCP client integration, would get around the phone.
_MCP_SERVER = "mcp_server"
_TARGET_SLOTS = frozenset({"name", "area", "floor", "domain", "device_class"})

current_turn: ContextVar[Turn | None] = ContextVar("assist_learner_turn", default=None)
running_tool: ContextVar[str | None] = ContextVar("assist_learner_tool", default=None)
_raw_slots: ContextVar[dict[str, Any] | None] = ContextVar("assist_learner_slots", default=None)

# Set while an action runs. A script or saved command may start further ones, which
# are part of it: they still need approval, but aren't a new request.
inside_action: ContextVar[bool] = ContextVar("assist_learner_inside", default=False)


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
            "HassLightSet": "Set",
            "HassMediaUnpause": "Resume",
            "HassMediaPause": "Pause",
            "HassMediaNext": "Skip to the next track on",
            "HassMediaPrevious": "Go to the previous track on",
        }.get(intent_type)
        if verb is None:
            words = re.sub(r"^Hass|^AssistLearner", "", intent_type)
            verb = re.sub(r"(?<!^)(?=[A-Z])", " ", words).capitalize()
        name = tg.entity_name(hass, entity_id)
        area = tg.entity_area(hass, entity_id)
        where = f"{name} ({area.name})" if area else name
        if intent_type == INTENT_ADJUST_LIGHT:
            parts.append(f"Make {where} {slots.get('adjustment')}")
        else:
            parts.append(f"{verb} {where}")
    if not parts:
        parts = [re.sub(r"(?<!^)(?=[A-Z])", " ", intent_type.removeprefix("Hass")).capitalize()]
    # Without resolved devices, what was said is the only clue to the target.
    hidden = _TARGET_SLOTS if ids else {"domain", "device_class"}
    extra = ", ".join(
        f"{key} {value}"
        for key, value in slots.items()
        if key not in hidden and key != "adjustment" and value not in (None, "")
    )
    return "; ".join(parts) + (f" ({extra})" if extra else "")


class _GuardedIntents(dict[str, intent.IntentHandler]):
    """The registry of intent handlers. Wraps whatever is registered, also after a reload."""

    def __init__(self, handlers: dict[str, intent.IntentHandler], guard: Guard) -> None:
        super().__init__(handlers)
        self._guard = guard

    @override
    def __setitem__(self, intent_type: str, handler: intent.IntentHandler) -> None:
        self._guard.async_wrap_handler(handler)
        super().__setitem__(intent_type, handler)


@dataclass(slots=True)
class Policy:
    """What the loaded config entry adds. Without one, sensitive actions are refused."""

    devices: Callable[[], list[str]]
    extra: Callable[[], list[str]]
    agent_id: Callable[[], str | None]
    on_outcome: Callable[[Decision, str, str | None, str | None], Awaitable[None]]


@callback
def async_get_guard(hass: HomeAssistant) -> Guard:
    """Return the guard, installing it the first time.

    It stays for the life of the process, so there is no gap while the config
    entry reloads or when it fails to load.
    """
    if (guard := hass.data.get(DATA_GUARD)) is None:
        guard = hass.data[DATA_GUARD] = Guard(hass)
        guard.async_start()
    return guard


class Guard:
    """Wraps intent handlers, LLM tools and sentence triggers."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize."""
        self._hass = hass
        self.approvals = Approvals(hass)
        self.policy: Policy | None = None
        self._undo: dict[int, tuple[Any, tuple[str, ...]]] = {}
        self._stops: list[CALLBACK_TYPE] = []
        self._waiting: asyncio.Task | None = None
        self._waiting_for: str | None = None
        # From here on the action is running and can't be withdrawn.
        self._running = False

    @property
    def waiting(self) -> bool:
        """Whether an approval request is open. An approved action may still be running."""
        return self._waiting is not None and not self._waiting.done() and not self._running

    # -- installing ---------------------------------------------------------

    @callback
    def async_start(self) -> None:
        """Wrap everything there is, and everything that comes later."""
        handlers = self._hass.data.get(intent.DATA_KEY) or {}
        for handler in handlers.values():
            self.async_wrap_handler(handler)
        self._hass.data[intent.DATA_KEY] = _GuardedIntents(handlers, self)
        self._stops.append(self.approvals.async_start())
        self._stops.append(
            self._hass.bus.async_listen(
                EVENT_COMPONENT_LOADED, callback(lambda _event: self._wrap_shared())
            )
        )
        self._wrap_shared()

    @callback
    def async_stop(self) -> None:
        """Take every wrapper off again. Only for when the integration is removed."""
        for stop in self._stops:
            stop()
        self._stops.clear()
        if self._waiting:
            self._waiting.cancel()
        for target, names in self._undo.values():
            for name in names:
                target.__dict__.pop(name, None)
        self._undo.clear()
        self._hass.data[intent.DATA_KEY] = dict(self._hass.data[intent.DATA_KEY])
        self._hass.data.pop(DATA_GUARD, None)

    @callback
    def _wrap_shared(self) -> None:
        for api in llm.async_get_apis(self._hass):
            if id(api) not in self._undo:
                self._wrap_api(api)
        agent = conversation.async_get_agent(self._hass)
        if agent is not None and id(agent) not in self._undo:
            self._wrap_triggers(agent)

    @callback
    def async_wrap_handler(self, handler: intent.IntentHandler) -> None:
        """Wrap one intent handler. Safe to call often."""
        if id(handler) in self._undo or handler.intent_type in READ_ONLY_INTENTS:
            return
        if isinstance(handler, intent.DynamicServiceIntentHandler):
            self._wrap_service_handler(handler)
        else:
            self._wrap_other_handler(handler)

    def _wrap_triggers(self, agent: Any) -> None:
        """Check automations that start with a spoken sentence."""
        run = getattr(agent, "_handle_trigger_result", None)
        if run is None:
            _LOGGER.error(
                "Can't check sentence triggers on this Home Assistant version. Automations "
                "with a sentence trigger run without approval"
            )
            return

        async def handle(result: Any, user_input: Any, chat_log: Any) -> str:
            sentences = [
                match.intent_sentence.text
                for match in result.matched_triggers.values()
                if match.intent_sentence is not None
            ]

            @callback
            def reason() -> str | None:
                return sentence_reason(self._hass, sentences, self._extra)

            if (why := reason()) is None:
                return await run(result, user_input, chat_log)

            async def dispatch() -> str | None:
                # The original conversation is over by now.
                await run(result, user_input, conversation.ChatLog(self._hass, "approval"))
                return None

            return self._hold(
                f"Run the automation for “{result.sentence}”",
                why,
                dispatch,
                lambda: reason() == why,
                user_input.context,
                user_input.device_id,
                user_input.satellite_id,
            )

        agent._handle_trigger_result = handle  # noqa: SLF001
        self._remember(agent, "_handle_trigger_result")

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

                @callback
                def reason() -> str | None:
                    # An intent_script runs whatever actions the user gave it.
                    config = getattr(handler, "config", None)
                    script = config.get("action") if isinstance(config, dict) else None
                    if script is not None:
                        return walk_actions(
                            self._hass, getattr(script, "sequence", None), self._extra
                        )
                    if targeted and not match():
                        # It picks its own target, so any of them could be the one.
                        for state in tg.exposed_states(self._hass, platforms):
                            if why := sensitive_reason(self._hass, state.entity_id, self._extra):
                                return f"it may reach {state.name}, and {why}"
                    return None

                return await self._async_check(intent_obj, match(), dispatch, match, reason)
            finally:
                _raw_slots.reset(token)

        handler.async_handle = async_handle
        self._remember(handler, "async_handle")

    def _wrap_api(self, api: llm.API) -> None:
        get_instance = api.async_get_api_instance

        async def async_get_api_instance(llm_context: llm.LLMContext) -> llm.APIInstance:
            instance = await get_instance(llm_context)
            for tool in instance.tools:
                if "async_call" not in tool.__dict__:
                    self._wrap_tool(tool)
            return instance

        api.async_get_api_instance = async_get_api_instance
        self._remember(api, "async_get_api_instance")

    def _wrap_tool(self, tool: llm.Tool) -> None:
        call = tool.async_call

        async def async_call(hass, tool_input, llm_context):
            if llm_context.platform == _MCP_SERVER:
                return await call(hass, tool_input, llm_context)
            token = running_tool.set(tool.name)
            try:
                if isinstance(tool, llm.ActionTool):
                    return await self._async_script(tool, call, tool_input, llm_context)
                if tool.name == _CALL_ACTION and (
                    held := self._hold_action(call, tool_input, llm_context)
                ):
                    return held
                if (
                    current_turn.get()
                    and hasattr(llm_context, "agent_id")
                    and self.policy
                    and (agent_id := self.policy.agent_id())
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
                running_tool.reset(token)

        tool.async_call = async_call

    # -- checking -----------------------------------------------------------

    @property
    def _extra(self) -> frozenset[str]:
        return frozenset(self.policy.extra() if self.policy else ())

    def _hold_action(self, call, tool_input, llm_context) -> llm.ToolResult | None:
        """Check the tool with which admins can call any action."""
        config = {
            key: tool_input.tool_args[key]
            for key in ("action", "target", "data")
            if key in tool_input.tool_args
        }

        @callback
        def reason() -> str | None:
            return action_reason(self._hass, config, self._extra)

        if (why := reason()) is None:
            return None

        async def dispatch() -> str | None:
            result = await call(self._hass, tool_input, llm_context)
            return "it failed" if getattr(result, "error", False) else None

        details = ", ".join(f"{k}: {v}" for k, v in config.items() if k != "action" and v)
        text = self._hold(
            f"Call {config.get('action')}" + (f" ({details})" if details else ""),
            why,
            dispatch,
            lambda: reason() == why,
            llm_context.context or Context(),
            llm_context.device_id,
            None,
        )
        return llm.ToolResult(data={"error": text}, error=True)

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
        reason: Callable[[], str | None] | None = None,
    ) -> intent.IntentResponse:
        turn = current_turn.get()
        if turn is None or inside_action.get():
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

        # The same change to the same devices counts once, however the AI words the target.
        settings = {k: v for k, v in slots.items() if not states or k not in _TARGET_SLOTS}
        key = json.dumps(
            [intent_obj.intent_type, settings, sorted(s.entity_id for s in states)],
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
            running_tool.get(),
            slots,
            [state.entity_id for state in states],
            "unknown",
        )
        turn.actions.append(action)
        token = inside_action.set(True)
        try:
            response = await dispatch(states)
        except intent.IntentError:
            # Some targets may have changed before the error.
            action.status = "unknown" if len(states) > 1 else "failed"
            turn.seen[key] = _refuse(intent_obj, "That already failed, so I didn't try again.")
            raise
        finally:
            inside_action.reset(token)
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
            and slots.keys() & {"brightness", "temperature"}
            and is_relative(text)
        ):
            return _refuse(
                intent_obj,
                f"The user asked for a relative change. Nothing was changed. "
                f"Call {DOMAIN}__{INTENT_ADJUST_LIGHT} instead.",
            )
        if not states:
            return None
        # A "yes" to the AI's own question also means what that question named.
        text = f"{text} {normalize_text(turn.asked)}" if turn.asked else text

        guess = Clarify(
            intent_obj.intent_type,
            slots,
            {state.domain for state in states},
            ids=sorted(state.entity_id for state in states),
            tool_name=running_tool.get(),
        )
        here = tg.request_area(self._hass, turn.device_id, turn.satellite_id)
        everything = bool(set(text.split()) & _EVERYTHING)
        named = slots.get("name")
        if _HERE.search(text) and (not named or named == "all"):
            areas = {area.id for s in states if (area := tg.entity_area(self._hass, s.entity_id))}
            if here and areas == {here.id}:
                return None
            # "In here" without a known room must never become the whole home.
            guess.area_id = areas.pop() if len(areas) == 1 else None
        elif named and named != "all":
            if all(tg.is_mentioned(self._hass, state.entity_id, text) for state in states):
                return None
            guess.entity_id = states[0].entity_id
        elif area_name := slots.get("area"):
            area = next(iter(intent.find_areas(area_name, ar.async_get(self._hass))), None)
            if area is None or everything or (here and here.id == area.id):
                return None
            if any(contains_phrase(text, name) for name in (area.name, *area.aliases)):
                return None
            guess.area_id = area.id
        elif floor_name := slots.get("floor"):
            floor = next(iter(intent.find_floors(floor_name, fr.async_get(self._hass))), None)
            if everything or floor is None:
                return None
            if any(contains_phrase(text, name) for name in (floor.name, *floor.aliases)):
                return None
        elif everything:
            return None
        elif len(states) == 1:
            if tg.is_mentioned(self._hass, states[0].entity_id, text):
                return None
            guess.entity_id = states[0].entity_id

        if guess not in turn.guesses:
            turn.guesses.append(guess)
        return _refuse(
            intent_obj,
            "Not done yet. The user is asked to confirm this first. If the request has other "
            "steps, call their tools too. Then stop, and don't ask anything yourself.",
        )

    # -- holding ------------------------------------------------------------

    def _hold_if_sensitive(
        self, intent_obj, states, dispatch, rematch, reason
    ) -> intent.IntentResponse | None:
        """Start an approval and return what to say, or None for an ordinary action."""
        if intent_obj.platform == _MCP_SERVER:
            return None
        ids = sorted(state.entity_id for state in states)

        @callback
        def why() -> str | None:
            if reason and (found := reason()):
                return found
            extra = self._extra
            return next(
                (r for e in ids if (r := sensitive_reason(self._hass, e, extra))), None
            )

        if (found := why()) is None:
            return None
        raw = _raw_slots.get()
        slots = _slot_values(raw if raw is not None else intent_obj.slots)
        summary = describe(self._hass, intent_obj.intent_type, slots, ids)

        async def run() -> str | None:
            response = await dispatch(rematch())
            if response.response_type is intent.IntentResponseType.ERROR:
                return response.speech.get("plain", {}).get("speech") or "it failed"
            return "only part of it worked" if response.failed_results else None

        text = self._hold(
            summary,
            found,
            run,
            lambda: sorted(s.entity_id for s in rematch()) == ids and why() == found,
            intent_obj.context,
            intent_obj.device_id,
            intent_obj.satellite_id,
        )
        return _refuse(intent_obj, text)

    @callback
    def _hold(
        self,
        summary: str,
        reason: str,
        dispatch: Callable[[], Awaitable[str | None]],
        unchanged: Callable[[], bool],
        context: Context,
        device_id: str | None,
        satellite_id: str | None,
    ) -> str:
        """Ask a phone about one action and return what to say meanwhile.

        `dispatch` returns why it failed, or None. It only runs after an approval
        and if `unchanged` still holds, so the phone never approves something else.
        """
        devices = self.policy.devices() if self.policy else []
        if self.waiting:
            text = (
                f"I didn't {_lower(summary)}, because I'm still waiting for approval to "
                f"{_lower(self._waiting_for)}. Ask again after that."
            )
        elif not self.approvals.async_available(devices):
            text = (
                f"I can't {_lower(summary)}, because that needs approval on a phone "
                "and none is available."
            )
        else:
            shown = summary
            if not _is_plain(reason):
                shown += f". Careful: {reason}"
            if area := tg.request_area(self._hass, device_id, satellite_id):
                shown += f". Asked from {area.name}"
            self._waiting_for = summary
            self._running = False
            self._waiting = self._hass.async_create_background_task(
                self._async_approve_and_run(
                    summary, shown, dispatch, unchanged, context, devices, satellite_id
                ),
                "assist_learner approval",
            )
            text = f"Approve it on your phone or watch to {_lower(summary)}. You have 30 seconds."
        if turn := current_turn.get():
            turn.notice = text
            turn.sensitive = True
        return text

    async def _async_approve_and_run(
        self, summary, shown, dispatch, unchanged, context, devices, satellite_id
    ) -> None:
        # This task outlives the request that asked, but still belongs to it.
        current_turn.set(None)
        inside_action.set(True)
        decision = await self.approvals.async_request(devices, shown)
        error: str | None = None
        if decision is Decision.APPROVED:
            user = await self._hass.auth.async_get_user(context.user_id) if context.user_id else None
            # Names, exposure and permissions may have changed while waiting.
            if not unchanged():
                error = "the target changed"
            elif context.user_id and (user is None or not user.is_active):
                error = "the account that asked is no longer active"
            else:
                self._running = True
                try:
                    error = await dispatch()
                except Exception as err:  # noqa: BLE001
                    _LOGGER.warning("Approved action failed: %s", err)
                    error = "it failed, or didn't finish"
        _LOGGER.info("Approval to %s: %s", _lower(summary), decision)
        if self.policy:
            await self.policy.on_outcome(decision, summary, error, satellite_id)

    @callback
    def async_cancel_approval(self) -> str | None:
        """Withdraw the waiting approval. Returns what it was for."""
        if not self.waiting or self._waiting is None:
            return None
        self._waiting.cancel()
        return self._waiting_for


def _is_plain(reason: str) -> bool:
    """Whether the target's name already says why, as with a lock."""
    return bool(re.fullmatch(r"it is an? [a-z ]+", reason))


def _lower(text: str | None) -> str:
    return text[:1].lower() + text[1:] if text else "do that"
