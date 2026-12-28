"""The Assist agent: saved sentences first, then AI, then an offer to remember."""

import asyncio
import dataclasses
from dataclasses import dataclass, field
import logging
import re
import time
from typing import Any, Literal, override

from homeassistant.components import conversation
from homeassistant.components.conversation import (
    AssistantContent,
    ChatLog,
    ConversationEntity,
    ConversationEntityFeature,
    ConversationInput,
    ConversationResult,
    ToolResultContent,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import MATCH_ALL, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar, intent, llm
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import targets as tg
from .adjust import INTENT_ADJUST_LIGHT
from .aliases import alias_problem
from .compound import split_request
from .const import DOMAIN, METADATA_KEY
from .context_adapter import async_recognize
from .dialogue import CANCEL, NO, YES, is_new_request, parse_reply, strip_wake_word
from .generalize import Rule, build_rules, opposite, readable
from .guard import READ_ONLY_INTENTS, Clarify, Turn, current_turn, describe, inside_action, running_tool
from .learner import Learner
from .normalize import contains_phrase, normalize_text
from .sensitive import sensitive_reason

_LOGGER = logging.getLogger(__name__)

_NOT_A_NAME = re.compile(
    r"\b(and|or|at|after|before|when|if|until|in|on|off|for|by|every|tomorrow|tonight|except|but|not|"
    r"minutes?|hours?|seconds?|\d+)\b"
)
_ADJUSTMENT = re.compile(r"\b(warmer|cooler|brighter|dimmer)\b")
_NOT_A_LIGHT = re.compile(
    r"\b(heating|heater|thermostat|radiator|ac|air|aircon|fan|fans|tv|speaker|speakers|screen|"
    r"room|house|water|floor)\b"
)
PENDING_SECONDS = 120
AI_TIMEOUT = 45
MAX_ASKS = 2

_AI_PROMPT = (
    "When the user asks for actions, call the matching tool once for each and keep the answer to "
    "one short sentence. A phrase such as “movie time” or “good night” can stand for several "
    "actions: call a tool for each device you would change, by its exact name. For warmer, cooler, brighter or dimmer always use "
    f"{DOMAIN}__{INTENT_ADJUST_LIGHT} and never work out an absolute value. If the user names a "
    "device or room you don't know, don't ask which one they mean. Call the tool with the most "
    "similar one you do know: nothing happens until the system has checked it with the user. If a tool says nothing was done, say so and "
    "don't try another way."
)


@dataclass(slots=True)
class Offer:
    """What could be saved after a request succeeded."""

    alias: tuple[str, str] | None = None  # (entity id, new name)
    rules: list[Rule] = field(default_factory=list)
    # Further commands from the same request, asked about one after another.
    later: list[list[Rule]] = field(default_factory=list)


@dataclass(slots=True)
class Pending:
    """One question that is waiting for an answer."""

    kind: Literal["suggest", "which", "plan", "alias", "rule"]
    turn: Turn
    expires: float
    clarify: Clarify | None = None
    phrase: str | None = None
    steps: list[Clarify] = field(default_factory=list)
    tried: set[str] = field(default_factory=set)
    asks: int = 0
    offer: Offer = field(default_factory=Offer)


type _Key = tuple[str, str | None, str | None]


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add the agent."""
    async_add_entities([LocalFirstAgent(entry.runtime_data, entry.entry_id)])


def _speech(response: intent.IntentResponse) -> str:
    return (response.speech.get("plain") or {}).get("speech") or ""


class LocalFirstAgent(ConversationEntity):
    """Answers from saved sentences when it can and asks an AI agent when it can't."""

    _attr_has_entity_name = True
    _attr_translation_key = "local_first"
    _attr_supported_features = ConversationEntityFeature.CONTROL

    def __init__(self, learner: Learner, entry_id: str) -> None:
        """Initialize."""
        self._learner = learner
        self._attr_unique_id = f"{entry_id}_agent"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, entry_id)},
            "name": "Assist Learner",
            "entry_type": "service",
        }
        self._pending: dict[_Key, Pending] = {}
        # Conversations in which the AI asked something: when that expires, and the
        # request it asked about.
        self._ai_asked: dict[_Key, tuple[float, Turn]] = {}
        # Not offered again until a restart. Nothing about a "no" is stored.
        self._declined: set[str] = set()

    @property
    @override
    def supported_languages(self) -> list[str] | Literal["*"]:
        """The AI agent takes over for languages without sentences."""
        return MATCH_ALL

    async def async_added_to_hass(self) -> None:
        """Tell the guard who we are, so delayed commands come back here."""
        await super().async_added_to_hass()
        self._learner.agent_entity_id = self.entity_id

    async def async_will_remove_from_hass(self) -> None:
        """Forget open questions."""
        self._pending.clear()
        self._learner.agent_entity_id = None

    # -- one request --------------------------------------------------------

    @override
    async def _async_handle_message(
        self, user_input: ConversationInput, chat_log: ChatLog
    ) -> ConversationResult:
        """Answer our own question, or handle a new request."""
        self._learner.handled.add(chat_log.conversation_id)
        self._expire()
        key: _Key = (
            chat_log.conversation_id,
            user_input.context.user_id,
            user_input.satellite_id or user_input.device_id,
        )
        turn = Turn(
            text=strip_wake_word(user_input.text),
            language=user_input.language,
            context=user_input.context,
            conversation_id=chat_log.conversation_id,
            device_id=user_input.device_id,
            satellite_id=user_input.satellite_id,
        )
        reply, rest = parse_reply(user_input.text)
        # Taken out before it is used, so one answer can't count twice.
        pending = self._pending.pop(key, None)
        _, asked_about = self._ai_asked.pop(key, None) or (0, None)
        ai_asked = asked_about is not None
        started = time.monotonic()

        if reply == CANCEL and (cancelled := self._learner.guard.async_cancel_approval()):
            return self._say(turn, chat_log, f"Cancelled. I won't {cancelled[:1].lower()}{cancelled[1:]}.")

        if ai_asked and reply == YES:
            turn.asked = next(
                (c.content or "" for c in reversed(chat_log.content) if c.role == "assistant"), ""
            )
        # A delayed command inherits the context of the request that scheduled it.
        inside = inside_action.set(False)
        token = current_turn.set(turn)
        try:
            if pending is not None:
                if (result := await self._async_answer(key, pending, turn, chat_log)) is not None:
                    return result
                # The pipeline skips sentence triggers for the answer to a question,
                # and this turned out to be a new request.
                text = await conversation.async_handle_sentence_triggers(
                    self.hass, user_input, chat_log
                )
                if text is not None:
                    return self._say(turn, chat_log, text)
                if reply is not None and rest:
                    # "No, turn off the piano lamp"
                    turn.text = rest
            elif reply == NO and rest:
                turn.text = rest
            elif reply in (YES, NO) and not rest and not ai_asked:
                if self._learner.guard.waiting:
                    return self._say(
                        turn, chat_log, "I can't take that by voice. Please use your phone or watch."
                    )
                return self._say(turn, chat_log, "There's nothing waiting for an answer.")

            # "The piano lamp" answers the AI's question. On its own it would match a
            # built-in sentence that turns the lamp on.
            correction = reply == NO and bool(rest)
            for_ai = (ai_asked or correction) and not is_new_request(rest or turn.text)
            if for_ai:
                turn.text = strip_wake_word(user_input.text)
            elif result := await self._async_local(key, turn, user_input, chat_log, started):
                return result
            return await self._async_ai(
                key, turn, user_input, chat_log, started, asked_about if ai_asked and for_ai else None
            )
        finally:
            turn.closed = True
            current_turn.reset(token)
            inside_action.reset(inside)

    async def _async_local(
        self, key: _Key, turn: Turn, user_input: ConversationInput, chat_log: ChatLog, started: float
    ) -> ConversationResult | None:
        rules: list[tuple[str, str]] = []

        def note_rule(result: Any) -> bool:
            if rule_id := (result.intent_metadata or {}).get(METADATA_KEY):
                rules.append((result.intent.name, rule_id))
            return False

        # Without a wake word or a leading "no". The AI still gets every word.
        user_input = dataclasses.replace(user_input, text=turn.text)
        response = await conversation.async_handle_intents(
            self.hass, user_input, chat_log, intent_filter=note_rule
        )
        speech: str | None = None
        if response is None and not turn.acted and (parts := await self._async_parts(turn)):
            response, speech = await self._async_run_parts(
                turn, parts, user_input, chat_log, note_rule
            )
        if response is None and turn.acted:
            # Something ran without a usable answer. Asking an AI could run it again.
            response = intent.IntentResponse(language=turn.language)
            response.async_set_speech("Done.")
        if response is not None:
            ok = response.response_type is not intent.IntentResponseType.ERROR
            self._learner.async_log(
                source="rule" if rules else "local",
                text=turn.text,
                rule=rules[0][1] if rules else None,
                ok=ok,
                ms=self._since(started),
            )
            speech = speech or turn.notice or _speech(response) or "Done."
            return self._finish(turn, chat_log, response, speech)
        return await self._async_near_miss(key, turn, user_input, chat_log)

    async def _async_parts(self, turn: Turn) -> list[str]:
        """Split a request, if every part of it already works on its own.

        Otherwise the AI gets all of it, so nothing is done half.
        """
        said = normalize_text(turn.text)
        names = [n for s in tg.exposed_states(self.hass) for n in tg.entity_names(self.hass, s.entity_id)]
        names += [area.name for area in ar.async_get(self.hass).async_list_areas()]
        if any(
            " and " in f" {normalize_text(name)} " and contains_phrase(said, name) for name in names
        ):
            return []  # The "and" is part of a name.
        found: list[str] = []
        for options in split_request(turn.text):
            for text in options:
                results = await async_recognize(self.hass, self._input(turn, text), strict=True)
                if results and self._stands_alone(results[0], text):
                    found.append(text)
                    break
            else:
                return []
        return found

    def _stands_alone(self, result: Any, text: str) -> bool:
        """Whether a part says itself what it is about, and that exists.

        In "turn off the lights and the fan in the bedroom", the first part would
        otherwise mean other lights than the user did.
        """
        slots = {name: entity.value for name, entity in result.entities.items()}
        handler = next(
            (h for h in intent.async_get(self.hass) if h.intent_type == result.intent.name), None
        )
        if not isinstance(handler, intent.DynamicServiceIntentHandler):
            # After a timer, "then" means when it's finished.
            return result.intent.name not in {*READ_ONLY_INTENTS, "HassStartTimer"}
        said = normalize_text(text)
        if not slots.get("name") and not (
            slots.get("area") and contains_phrase(said, str(slots["area"]))
        ):
            return False
        domains = slots.get("domain") or handler.required_domains or ()
        domains = {domains} if isinstance(domains, str) else set(domains)
        targets = tg.preview(self.hass, slots, domains)
        # Without a room, one name for two devices could mean either.
        return bool(targets) and not (
            slots.get("name") and not slots.get("area") and len(targets) > 1
        )

    async def _async_run_parts(
        self,
        turn: Turn,
        parts: list[str],
        user_input: ConversationInput,
        chat_log: ChatLog,
        note_rule: Any,
    ) -> tuple[intent.IntentResponse, str]:
        """Run each part in order and put the answers together."""
        said: list[str] = []
        failed = False
        for part in parts:
            turn.notice = None
            response = await conversation.async_handle_intents(
                self.hass,
                dataclasses.replace(user_input, text=part),
                chat_log,
                intent_filter=note_rule,
            )
            if response is None:
                failed = True
                said.append(f"I couldn't do “{part}”")
                continue
            failed |= response.response_type is intent.IntentResponseType.ERROR
            said.append((turn.notice or _speech(response) or "Done").rstrip(". "))
        combined = intent.IntentResponse(language=turn.language)
        speech = f"{'. '.join(dict.fromkeys(said))}."
        if failed:
            combined.async_set_error(intent.IntentResponseErrorCode.FAILED_TO_HANDLE, speech)
        return combined, speech

    async def _async_near_miss(
        self, key: _Key, turn: Turn, user_input: ConversationInput, chat_log: ChatLog
    ) -> ConversationResult | None:
        """Ask about a known command with a slightly wrong name. Works without any AI."""
        if (unknown := await self._async_unknown_name(turn)) is None:
            return None
        clarify, phrase = unknown
        clarify.entity_id = tg.nearest(self.hass, phrase, clarify.domains)
        if clarify.entity_id is None:
            return None
        return self._ask_target(key, turn, chat_log, clarify, phrase)

    async def _async_unknown_name(self, turn: Turn) -> tuple[Clarify, str] | None:
        """Return a command that is clear except for its device, and what that was called."""
        results = await async_recognize(self.hass, self._input(turn, turn.text))
        result = results[0] if results else None
        name = getattr(result.unmatched_entities.get("name"), "text", None) if result else None
        # A learned rule's "only lights" also shows up here, as a missing domain.
        if (
            result
            and isinstance(name, str)
            and set(result.unmatched_entities) - {"domain"} == {"name"}
            and result.intent.name not in READ_ONLY_INTENTS
        ):
            slots = {
                key: entity.value
                for key, entity in result.entities.items()
                if key not in ("name", "assist_learner_entry")
            }
            metadata = result.intent_metadata or {}
            rule = self._learner.store.get(metadata.get(METADATA_KEY) or "")
            domains = (
                {rule["domain"]}
                if rule and rule.get("domain")
                else self._domains(result.intent.name, slots.get("domain"), result)
            )
            clarify = Clarify(result.intent.name, slots, domains)
        elif (word := _ADJUSTMENT.search(normalize_text(turn.text))) and (
            name := tg.spoken_name(turn.text)
        ):
            # No built-in sentence covers these, so nothing local recognizes them at first.
            if _NOT_A_LIGHT.search(name):
                return None
            clarify = Clarify(INTENT_ADJUST_LIGHT, {"adjustment": word[1]}, {"light"})
        else:
            return None
        phrase = " ".join(w for w in normalize_text(name).split() if w not in ("the", "my", "a"))
        # "The piano lamp at midnight" is more than a name, and "kitchen lights blue" isn't
        # a name that was misheard but a request for the AI.
        if (
            not phrase
            or not clarify.domains
            or len(phrase.split()) > 4
            or _NOT_A_NAME.search(phrase)
            or tg.says_more_than_a_name(self.hass, phrase)
        ):
            return None
        found, area = tg.find_named(self.hass, phrase, clarify.domains)
        return None if found or area else (clarify, phrase)

    def _domains(self, intent_type: str, slot: Any, result: Any) -> set[str]:
        """What kinds of entities a half-matched command is about."""
        if slot:
            return set(slot if isinstance(slot, list) else [slot])
        if intent_type == INTENT_ADJUST_LIGHT:
            return {"light"}
        handler = next(
            (h for h in intent.async_get(self.hass) if h.intent_type == intent_type), None
        )
        if required := getattr(handler, "required_domains", None):
            return set(required)
        if intent_type in (intent.INTENT_TURN_ON, intent.INTENT_TURN_OFF):
            return {"light", "switch", "fan", "media_player", "input_boolean"}
        return set()

    async def _async_ai(
        self,
        key: _Key,
        turn: Turn,
        user_input: ConversationInput,
        chat_log: ChatLog,
        started: float,
        asked_about: Turn | None,
    ) -> ConversationResult:
        agent_id = self._learner.ai_agent
        state = self.hass.states.get(agent_id) if agent_id and "." in agent_id else None
        if (
            agent_id is None
            or agent_id == self.entity_id
            or conversation.async_get_agent_info(self.hass, agent_id) is None
            or (state is not None and state.state == STATE_UNAVAILABLE)
        ):
            return self._offline(turn, chat_log, started, "unavailable")

        turn.phase = "ai"
        # Streamed words are spoken at once and can't be taken back. We may still have to
        # ask about a guess or add a question, so the answer is spoken when it is complete.
        listener, chat_log.delta_listener = chat_log.delta_listener, None
        prompt = "\n".join(filter(None, (user_input.extra_system_prompt, _AI_PROMPT)))
        problem: str | None = None
        result: ConversationResult | None = None
        try:
            async with asyncio.timeout(AI_TIMEOUT):
                result = await conversation.async_converse(
                    self.hass,
                    text=user_input.text,
                    conversation_id=chat_log.conversation_id,
                    context=user_input.context,
                    language=user_input.language,
                    agent_id=agent_id,
                    device_id=user_input.device_id,
                    satellite_id=user_input.satellite_id,
                    extra_system_prompt=prompt,
                )
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("The AI agent failed: %s", err or type(err).__name__)
            problem = type(err).__name__
            # Adds the results that unfinished tool calls are missing. Without them the
            # AI provider would refuse the rest of this conversation.
            if hasattr(chat_log, "async_add_error"):
                chat_log.async_add_error(agent_id, err)
        finally:
            # Tools still running in the background find the turn closed.
            turn.closed = True
            chat_log.delta_listener = listener

        if (
            result is not None
            and result.response.response_type is intent.IntentResponseType.ERROR
            and result.response.error_code is intent.IntentResponseErrorCode.UNKNOWN
        ):
            problem = _speech(result.response) or "error"

        # What the guard decided counts, whatever the AI made of it.
        if turn.guesses:
            self._log_ai(turn, started, ok=True, note="asked")
            unclear = [g for g in turn.guesses if not g.entity_id and not g.area_id]
            if len(turn.guesses) > 1 and not unclear:
                return self._ask_plan(key, turn, chat_log)
            turn.more = len(turn.guesses) > 1
            phrase = None if asked_about else tg.spoken_name(turn.text)
            return self._ask_target(
                key,
                turn,
                chat_log,
                (unclear or turn.guesses)[0],
                phrase,
                lead=f"{turn.notice} " if turn.notice else "",
            )
        if not turn.actions and not turn.notice and asked_about is None:
            # Many models give up on a name they don't know. The user can still say which.
            if unknown := await self._async_unknown_name(turn):
                clarify, phrase = unknown
                self._log_ai(turn, started, ok=True, note="asked")
                lead = f"I don't know “{phrase}”. "
                return self._ask_target(key, turn, chat_log, clarify, phrase, lead=lead)
        if turn.notice:
            self._log_ai(turn, started, ok=False, note="approval")
            return self._say(turn, chat_log, turn.notice, error=True)
        if problem or result is None:
            return self._offline(turn, chat_log, started, problem or "error")

        speech = _speech(result.response)
        succeeded = not any(action.status != "done" for action in turn.actions)
        self._log_ai(turn, started, ok=succeeded)
        if result.continue_conversation or speech.rstrip().endswith(("?", "？")):
            if turn.actions:
                asked_about = turn  # It asks about something it just did.
            self._ai_asked[key] = (time.monotonic() + PENDING_SECONDS, asked_about or turn)
            return self._finish(turn, chat_log, result.response, speech, more=True)

        offer = Offer()
        if succeeded and turn.actions and not turn.sensitive:
            if asked_about is None:
                offer = await self._async_offer_new(turn, turn.text)
            elif not asked_about.actions:
                offer = await self._async_offer_corrected(turn, asked_about.text)
        if not speech:
            if succeeded and turn.actions:
                speech = "Done."
            elif turn.acted:
                speech = "Only part of that may have worked, so please check."
            else:
                speech = "Sorry, I didn't do anything."
        return self._offer(key, turn, chat_log, speech, offer, result.response)

    async def _async_offer_corrected(self, turn: Turn, original: str) -> Offer:
        """Offer what can be learned after the user cleared up which device they meant."""
        entities = {entity for action in turn.actions for entity in action.entities}
        phrase = tg.spoken_name(original)
        if len(entities) != 1 or len(turn.actions) != 1 or phrase is None:
            return Offer()
        entity_id = next(iter(entities))
        offer = Offer()
        if tg.is_mentioned(self.hass, entity_id, normalize_text(original)):
            return offer
        if self._can_offer_alias(entity_id, phrase):
            offer.alias = (entity_id, phrase)
        if not tg.is_generic(phrase):
            wording = self._with_name(original, phrase, tg.entity_name(self.hass, entity_id))
            offer.rules = await self._async_new_rules(turn, wording)
        return offer

    def _can_offer_alias(self, entity_id: str, phrase: str) -> bool:
        return (
            not sensitive_reason(self.hass, entity_id, self._learner.sensitive)
            and f"alias:{entity_id}:{phrase}" not in self._declined
            and alias_problem(self.hass, entity_id, phrase) is None
        )

    @staticmethod
    def _with_name(text: str, phrase: str, name: str) -> str:
        """The user's wording with the device's real name in place of what they called it."""
        return re.sub(
            rf"\b{re.escape(phrase)}\b", normalize_text(name), normalize_text(text), count=1
        )

    def _offline(
        self, turn: Turn, chat_log: ChatLog, started: float, problem: str
    ) -> ConversationResult:
        self._log_ai(turn, started, ok=False, note=problem, source="offline")
        if turn.acted:
            text = "I started that, but lost the AI connection, so please check that it worked."
        else:
            text = (
                f"I heard “{turn.text}”, but no saved command matches and I can't reach the AI "
                "right now. Saved commands still work."
            )
        return self._say(turn, chat_log, text, error=True)

    # -- several steps ------------------------------------------------------

    def _ask_plan(self, key: _Key, turn: Turn, chat_log: ChatLog) -> ConversationResult:
        """Read out what the AI wants to do and ask once for all of it."""
        steps = [describe(self.hass, g.intent_type, g.slots, g.ids) for g in turn.guesses]
        lead = f"{turn.notice} " if turn.notice else "Part of that is done. " if turn.acted else ""
        listed = "; ".join(step[:1].lower() + step[1:] for step in steps)
        return self._ask(
            key,
            chat_log,
            Pending("plan", turn, 0, steps=list(turn.guesses)),
            f"{lead}I would {listed}. Should I do that?",
        )

    async def _async_run_plan(
        self, key: _Key, pending: Pending, turn: Turn, chat_log: ChatLog
    ) -> ConversationResult:
        """Run the steps the user agreed to, each once and only on what was read out."""
        original = pending.turn
        started = time.monotonic()
        turn.phase = "confirmed"
        notices: list[str] = []
        problems = 0
        for step in pending.steps:
            turn.confirmed = frozenset(step.ids)
            if (
                len(step.ids) == 1
                and step.slots.get("name")
                and not step.slots.get("area")
                and tg.shares_name(self.hass, step.ids[0])
                and (area := tg.entity_area(self.hass, step.ids[0]))
            ):
                step.slots["area"] = area.name
            turn.notice = None
            response = await self._async_dispatch(turn, step, step.slots, original.text)
            self._note_call(chat_log, step.intent_type, step.slots, response)
            if turn.notice:
                notices.append(turn.notice)
            elif (
                response is None
                or response.response_type is intent.IntentResponseType.ERROR
                or response.failed_results
            ):
                problems += 1
        self._learner.async_log(
            source="clarified", text=original.text, ok=not problems, ms=self._since(started)
        )
        if problems == len(pending.steps) and not turn.acted:
            return self._say(turn, chat_log, "Sorry, none of that worked.", error=True)
        speech = "Done." if not problems else "Only part of that worked."
        if notices:
            rest = "Only part of the rest worked." if problems else "Done with the rest."
            speech = " ".join([rest if turn.acted or problems else "", *notices]).strip()
        offer = Offer()
        turn.actions = [*original.actions, *turn.actions]
        if (
            not problems
            and not notices
            and not original.sensitive
            and not original.notice
            and all(action.status == "done" for action in turn.actions)
        ):
            offer = await self._async_offer_new(turn, original.text, confirmed=True)
        return self._offer(key, turn, chat_log, speech, offer)

    async def _async_dispatch(
        self, turn: Turn, clarify: Clarify, slots: dict[str, Any], text: str
    ) -> intent.IntentResponse | None:
        """Run a confirmed step through the guard. None means it failed."""
        token = running_tool.set(clarify.tool_name)
        try:
            return await intent.async_handle(
                self.hass,
                DOMAIN,
                clarify.intent_type,
                {name: {"value": value} for name, value in slots.items()},
                text,
                turn.context,
                turn.language,
                assistant=conversation.DOMAIN,
                device_id=turn.device_id,
                satellite_id=turn.satellite_id,
                conversation_agent_id=self.entity_id,
            )
        except HomeAssistantError as err:
            _LOGGER.warning("Couldn't run a confirmed command: %s", err)
            return None
        finally:
            running_tool.reset(token)

    async def _async_offer_new(self, turn: Turn, text: str, confirmed: bool = False) -> Offer:
        """Offer to remember a request, in parts if those are commands of their own."""
        if len(turn.actions) > 1 and (sets := await self._async_part_rules(turn, text)) is not None:
            return Offer(rules=sets[0], later=sets[1:]) if sets else Offer()
        return Offer(rules=await self._async_new_rules(turn, text, confirmed=confirmed))

    async def _async_part_rules(self, turn: Turn, text: str) -> list[list[Rule]] | None:
        """Rules for the parts that need AI so far. None if the request doesn't split up.

        Two commands that each work can be combined with any other, which is worth
        more than one rule for exactly this pair.
        """
        parts = split_request(text)
        if len(parts) != len(turn.actions):
            return None
        sets: list[list[Rule]] = []
        for options, action in zip(parts, turn.actions, strict=True):
            for option in options:
                said = normalize_text(option)
                area = action.slots.get("area")
                if not (
                    all(tg.is_mentioned(self.hass, e, said) for e in action.entities)
                    or (area and not action.slots.get("name") and contains_phrase(said, area))
                ):
                    continue
                if await self._async_known(turn, option):
                    break
                rules = build_rules(
                    self.hass, option, [action], turn.device_id, turn.satellite_id
                )
                if rules:
                    if rules[0].sentence not in {known[0].sentence for known in sets}:
                        if self._may_offer(rules):
                            sets.append(rules)
                    break
            else:
                return None
        return sets

    # -- asking which target was meant --------------------------------------

    def _ask_target(
        self,
        key: _Key,
        turn: Turn,
        chat_log: ChatLog,
        clarify: Clarify,
        phrase: str | None,
        tried: set[str] | None = None,
        asks: int = 0,
        lead: str = "",
    ) -> ConversationResult:
        name = self._target_name(clarify)
        kind = "suggest" if name else "which"
        question = f"Did you mean {self._the(name)}?" if name else f"Which {self._kind(clarify)} did you mean?"
        return self._ask(
            key,
            chat_log,
            Pending(
                kind,
                turn,
                0,
                clarify=clarify,
                phrase=phrase,
                tried=tried or set(),
                asks=asks,
            ),
            f"{lead}{question}",
        )

    def _target_name(self, clarify: Clarify) -> str | None:
        if clarify.entity_id:
            name = tg.entity_name(self.hass, clarify.entity_id)
            if tg.shares_name(self.hass, clarify.entity_id) and (
                area := tg.entity_area(self.hass, clarify.entity_id)
            ):
                return f"{name} in the {area.name}"
            return name
        if clarify.area_id:
            area = ar.async_get(self.hass).async_get_area(clarify.area_id)
            return area.name if area else None
        return None

    @staticmethod
    def _the(name: str) -> str:
        return name if name.lower().startswith(("the ", "my ")) else f"the {name}"

    @staticmethod
    def _kind(clarify: Clarify) -> str:
        domain = next(iter(clarify.domains)) if len(clarify.domains) == 1 else ""
        return {"media_player": "speaker", "climate": "thermostat"}.get(
            domain, domain.replace("_", " ") or "one"
        )

    async def _async_answer(
        self, key: _Key, pending: Pending, turn: Turn, chat_log: ChatLog
    ) -> ConversationResult | None:
        """Use a reply. None means it was a new request, and the question is dropped."""
        reply, rest = parse_reply(turn.text)
        if pending.kind in ("alias", "rule"):
            return await self._async_consent(key, pending, turn, chat_log, reply, rest)

        if pending.kind == "plan":
            if reply == YES and not rest:
                return await self._async_run_plan(key, pending, turn, chat_log)
            if reply in (NO, CANCEL) and not rest:
                return self._say(turn, chat_log, "OK, I didn't do that.")
            return None

        clarify = pending.clarify
        assert clarify is not None
        if reply == CANCEL:
            return self._say(turn, chat_log, "OK, I didn't change anything.")
        if pending.kind == "which" and reply == NO and not rest:
            return self._say(turn, chat_log, "OK, I didn't change anything.")

        if rest:
            found, area = tg.find_named(self.hass, rest, clarify.domains)
            if (
                len(found) != 1
                and clarify.entity_id
                and reply != NO
                and tg.is_mentioned(self.hass, clarify.entity_id, rest)
            ):
                found = [clarify.entity_id]
            if len(found) == 1:
                clarify.entity_id, clarify.area_id = found[0], None
                return await self._async_run(key, pending, turn, chat_log)
            if area is not None:
                clarify.entity_id, clarify.area_id = None, area.id
                return await self._async_run(key, pending, turn, chat_log)
            if is_new_request(rest) or len(rest.split()) > 4:
                return None
            if await self._async_known(turn, rest):
                return None
        elif reply == YES:
            if pending.kind == "suggest":
                return await self._async_run(key, pending, turn, chat_log)
        elif reply is None:
            return None

        if clarify.entity_id:
            pending.tried.add(clarify.entity_id)
        if pending.asks >= MAX_ASKS:
            return self._say(turn, chat_log, "I still don't know which one, so I didn't change anything.")
        lead = f"I can't find “{rest}”. " if rest else ""
        clarify.area_id = None
        clarify.entity_id = (
            tg.nearest(self.hass, rest, clarify.domains, pending.tried) if rest else None
        )
        return self._ask_target(
            key, pending.turn, chat_log, clarify, pending.phrase, pending.tried, pending.asks + 1, lead
        )

    async def _async_run(
        self, key: _Key, pending: Pending, turn: Turn, chat_log: ChatLog
    ) -> ConversationResult:
        """Run the original action once, on the target the user named."""
        clarify, original = pending.clarify, pending.turn
        assert clarify is not None
        slots = {
            name: value
            for name, value in clarify.slots.items()
            if name not in ("name", "area", "floor") and value not in (None, "", [])
        }
        if clarify.entity_id:
            slots["name"] = tg.entity_name(self.hass, clarify.entity_id)
            if tg.shares_name(self.hass, clarify.entity_id) and (
                area := tg.entity_area(self.hass, clarify.entity_id)
            ):
                slots["area"] = area.name
            ids = {clarify.entity_id}
        else:
            area = ar.async_get(self.hass).async_get_area(clarify.area_id or "")
            if area is None:
                return self._say(turn, chat_log, "That room is gone, so I didn't change anything.")
            slots["area"] = area.name
            slots.setdefault("domain", sorted(clarify.domains))
            ids = {s.entity_id for s in tg.preview(self.hass, slots, clarify.domains)}
        turn.phase, turn.confirmed = "confirmed", frozenset(ids)
        started = time.monotonic()
        response = await self._async_dispatch(turn, clarify, slots, original.text)
        self._note_call(chat_log, clarify.intent_type, slots, response)

        target = self._the(self._target_name(clarify) or "it")
        ok = response is not None and response.response_type is not intent.IntentResponseType.ERROR
        self._learner.async_log(
            source="clarified", text=original.text, ok=ok, ms=self._since(started)
        )
        if turn.notice:
            return self._say(turn, chat_log, turn.notice, error=True)
        if not ok:
            why = _speech(response) if response else ""
            return self._say(
                turn, chat_log, why or f"Sorry, that didn't work on {target}.", error=True
            )

        offer = Offer()
        done = all(action.status == "done" for action in turn.actions)
        if done and not turn.sensitive and turn.actions:
            wording = original.text
            if clarify.entity_id and pending.phrase and not tg.is_generic(pending.phrase):
                wording = self._with_name(original.text, pending.phrase, slots["name"])
            if (
                clarify.entity_id
                and pending.phrase
                and self._can_offer_alias(clarify.entity_id, pending.phrase)
            ):
                offer.alias = (clarify.entity_id, pending.phrase)
            # A room that had to be asked for wasn't said, so there is no wording to learn.
            # Nor is there one if "the light" only meant this lamp this time, or if the
            # request was about more than the one that was asked about.
            if (
                clarify.entity_id
                and pending.phrase
                and not tg.is_generic(pending.phrase)
                and not original.more
                and not original.actions
            ):
                offer.rules = await self._async_new_rules(turn, wording)
        speech = _speech(response) or self._describe_done(clarify, slots, target)
        if original.more:
            speech += " I didn't do the rest, so please ask for it separately."
        return self._offer(key, turn, chat_log, speech, offer, response)

    @staticmethod
    def _describe_done(clarify: Clarify, slots: dict[str, Any], target: str) -> str:
        verb = {"HassTurnOn": "Turned on", "HassTurnOff": "Turned off"}.get(clarify.intent_type)
        return f"{verb} {target}." if verb else f"Done, on {target}."

    # -- asking what to remember --------------------------------------------

    async def _async_known(self, turn: Turn, text: str | None = None) -> bool:
        """Whether a wording already works without AI."""
        return bool(
            await async_recognize(self.hass, self._input(turn, text or turn.text), strict=True)
        )

    def _input(self, turn: Turn, text: str) -> ConversationInput:
        return ConversationInput(
            text=text,
            context=turn.context,
            conversation_id=None,
            device_id=turn.device_id,
            satellite_id=turn.satellite_id,
            language=turn.language,
            agent_id=self.entity_id,
        )

    def _may_offer(self, rules: list[Rule]) -> bool:
        return bool(
            rules
            and f"rule:{rules[-1].text}" not in self._declined
            and not self._learner.is_sensitive(rules[-1].entities)
        )

    async def _async_new_rules(
        self, turn: Turn, text: str, *, confirmed: bool = False
    ) -> list[Rule]:
        rules = build_rules(
            self.hass, text, turn.actions, turn.device_id, turn.satellite_id, confirmed
        )
        if not self._may_offer(rules) or await self._async_known(turn, rules[-1].text):
            return []
        return rules

    def _offer(
        self,
        key: _Key,
        turn: Turn,
        chat_log: ChatLog,
        speech: str,
        offer: Offer,
        response: intent.IntentResponse | None = None,
    ) -> ConversationResult:
        """Say what happened and ask one thing. The other questions wait their turn."""
        if not offer.alias and not offer.rules and offer.later:
            offer.rules = offer.later.pop(0)
        if offer.alias:
            question = f"Should I save “{offer.alias[1]}” as another name for it?"
            kind = "alias"
        elif offer.rules:
            rule = offer.rules[0]
            text = readable(rule.sentence, rule.domain)
            other = opposite(rule)
            both = f" and “{readable(other.sentence, other.domain)}”" if other else ""
            steps = f" for these {len(rule.calls)} steps" if len(rule.calls) > 1 else ""
            question = f"Should I remember “{text}”{both}{steps}, so it works without AI?"
            kind = "rule"
        else:
            return self._finish(turn, chat_log, response, speech)
        return self._ask(
            key, chat_log, Pending(kind, turn, 0, offer=offer), f"{speech} {question}", response
        )

    async def _async_consent(
        self,
        key: _Key,
        pending: Pending,
        turn: Turn,
        chat_log: ChatLog,
        reply: str | None,
        rest: str,
    ) -> ConversationResult | None:
        offer = pending.offer
        # "Yes, but only for the bedside lamp" isn't a yes to what was asked.
        if reply is None or (rest and (reply == YES or is_new_request(rest))):
            return None
        if reply == CANCEL:
            return self._say(turn, chat_log, "OK, nothing was saved.")

        if pending.kind == "alias":
            assert offer.alias is not None
            entity_id, alias = offer.alias
            offer.alias = None
            if reply == YES:
                problem = self._learner.async_save_alias(entity_id, alias)
                said = problem or f"Saved “{alias}”."
            else:
                self._declined.add(f"alias:{entity_id}:{alias}")
                said = "OK, I won't save that name."
            return self._offer(key, pending.turn, chat_log, said, offer)

        if reply == NO:
            self._declined.add(f"rule:{offer.rules[-1].text}")
            offer.rules = []
            return self._offer(key, pending.turn, chat_log, "OK, I won't remember it.", offer)
        saved = await self._learner.async_save_rule(offer.rules, self._input(pending.turn, ""))
        offer.rules = []
        if saved is None:
            said = "I couldn't make that work reliably without AI, so I didn't save it."
        else:
            wide = readable(saved.sentence, saved.domain)
            said = f"Saved. “{wide}” now works without AI."
        return self._offer(key, pending.turn, chat_log, said, offer)

    # -- answering ----------------------------------------------------------

    def _ask(
        self,
        key: _Key,
        chat_log: ChatLog,
        pending: Pending,
        text: str,
        response: intent.IntentResponse | None = None,
    ) -> ConversationResult:
        pending.expires = time.monotonic() + PENDING_SECONDS
        self._pending[key] = pending
        return self._finish(pending.turn, chat_log, response, text, more=True)

    def _say(
        self, turn: Turn, chat_log: ChatLog, text: str, *, error: bool = False
    ) -> ConversationResult:
        response = intent.IntentResponse(language=turn.language)
        if error:
            response.async_set_error(intent.IntentResponseErrorCode.FAILED_TO_HANDLE, text)
        return self._finish(turn, chat_log, response, text)

    def _finish(
        self,
        turn: Turn,
        chat_log: ChatLog,
        response: intent.IntentResponse | None,
        text: str,
        *,
        more: bool = False,
    ) -> ConversationResult:
        response = response or intent.IntentResponse(language=turn.language)
        response.async_set_speech(text)
        last = chat_log.content[-1]
        if text and not (last.role == "assistant" and last.content == text):
            chat_log.async_add_assistant_content_without_tools(
                AssistantContent(agent_id=self.entity_id, content=text)
            )
        return ConversationResult(
            response=response,
            conversation_id=chat_log.conversation_id,
            continue_conversation=more,
        )

    def _note_call(
        self,
        chat_log: ChatLog,
        intent_type: str,
        slots: dict[str, Any],
        response: intent.IntentResponse | None,
    ) -> None:
        """Log what ran, so the AI doesn't think that saying "done" is enough."""
        call = llm.ToolInput(tool_name=intent_type, tool_args=slots, external=True)
        chat_log.async_add_assistant_content_without_tools(
            AssistantContent(agent_id=self.entity_id, content=None, tool_calls=[call])
        )
        data = llm.IntentResponseDict(response) if response else {"error": "failed"}
        chat_log.async_add_assistant_content_without_tools(
            ToolResultContent(
                agent_id=self.entity_id,
                tool_call_id=call.id,
                tool_name=intent_type,
                result=llm.ToolResult(data=data, error=response is None),
            )
        )

    def _log_ai(
        self, turn: Turn, started: float, *, ok: bool, note: str | None = None, source: str = "ai"
    ) -> None:
        self._learner.async_log(
            source=source, text=turn.text, ok=ok, ms=self._since(started), note=note
        )

    @staticmethod
    def _since(started: float) -> int:
        return round((time.monotonic() - started) * 1000)

    def _expire(self) -> None:
        now = time.monotonic()
        self._pending = {k: p for k, p in self._pending.items() if p.expires > now}
        self._ai_asked = {k: a for k, a in self._ai_asked.items() if a[0] > now}
