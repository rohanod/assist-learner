"""The local-first agent, from a spoken request to a saved sentence."""

import asyncio
from typing import Any

import pytest

from homeassistant.components import conversation
from homeassistant.components.light.intent import async_setup_intents
from homeassistant.core import Context, HomeAssistant, ServiceCall
from homeassistant.helpers import area_registry as ar, entity_registry as er, llm
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_mock_service,
)

from custom_components.assist_learner import approval
from custom_components.assist_learner.const import (
    CONF_APPROVAL_DEVICES,
    CONF_FALLBACK_AGENT,
    DOMAIN,
)

from .conftest import FakeLLMAgent, House, sentences_file

ADJUST = "assist_learner__AssistLearnerAdjustLight"
OWNER = "phone-owner"


class Home:
    """The test house as a user meets it."""

    def __init__(self, hass: HomeAssistant, house: House, ai: FakeLLMAgent, entry) -> None:
        self.hass, self.house, self.ai, self.entry = hass, house, ai, entry
        self.unlock = async_mock_service(hass, "lock", "unlock")
        self.pushes: list[ServiceCall] = async_mock_service(hass, "notify", "mobile_app_phone")
        self.conversation_id: str | None = None

    @property
    def learner(self):
        return self.entry.runtime_data

    @property
    def lights(self) -> list[dict[str, Any]]:
        return [dict(call.data) for call in self.house.turn_on_calls]

    @property
    def rules(self) -> list[dict[str, Any]]:
        return self.learner.store.by_status("approved")

    async def say(self, text: str, *, new: bool = False, user: str | None = None, **kwargs) -> str:
        if new:
            self.conversation_id = None
        self.result = await conversation.async_converse(
            self.hass,
            text,
            self.conversation_id,
            Context(user_id=user),
            language="en",
            agent_id=self.learner.agent_entity_id,
            **kwargs,
        )
        self.conversation_id = self.result.conversation_id
        await self.settle()
        return self.result.response.speech.get("plain", {}).get("speech", "")

    def ai_does(self, *calls: tuple[str, dict[str, Any]], reply: str = "Okay.") -> None:
        self.ai.script = lambda _: [llm.ToolInput(tool_name=n, tool_args=a) for n, a in calls]
        self.ai.reply = reply

    def button(self, kind: str, push: int = 0) -> str:
        actions = self.pushes[push].data["data"]["actions"]
        return next(a["action"] for a in actions if kind in a["action"])

    async def tap(self, action: str, user: str = OWNER) -> None:
        self.hass.bus.async_fire(
            approval.EVENT_NOTIFICATION_ACTION, {"action": action}, context=Context(user_id=user)
        )
        await self.settle()

    async def settle(self) -> None:
        """Let a waiting approval move on, without sitting out its 30 seconds."""
        for _ in range(5):
            await asyncio.sleep(0)
            await self.hass.async_block_till_done()


@pytest.fixture
async def home(hass: HomeAssistant, house: House, fake_llm: FakeLLMAgent, monkeypatch) -> Home:
    """Two dimmable lamps, a lock, a phone, and an AI that does as it's told."""
    registry = er.async_get(hass)
    for object_id, name, area in (
        ("bedside_lamp", "Bedside Lamp", house.bedroom.id),
        ("piano_lamp", "Piano Lamp", house.kitchen.id),
    ):
        entity = registry.async_get_or_create(
            "light", "test", object_id, suggested_object_id=object_id, original_name=name
        )
        registry.async_update_entity(entity.entity_id, area_id=area)
        hass.states.async_set(
            entity.entity_id,
            "on",
            {
                "friendly_name": name,
                "supported_color_modes": ["color_temp"],
                "color_mode": "color_temp",
                "color_temp_kelvin": 4000,
                "min_color_temp_kelvin": 2200,
                "max_color_temp_kelvin": 6500,
                "brightness": 128,
            },
        )
    lock = registry.async_get_or_create(
        "lock", "test", "front", suggested_object_id="front_door", original_name="Front Door"
    )
    hass.states.async_set(lock.entity_id, "locked", {"friendly_name": "Front Door"})
    from homeassistant.components.homeassistant.exposed_entities import async_expose_entity

    async_expose_entity(hass, "conversation", lock.entity_id, True)
    # The light's intents and AI tools, without its services, which are mocked.
    await async_setup_intents(hass)
    hass.config.components.add("light")
    monkeypatch.setattr(approval, "_registrations", lambda _: {"mobile_app_phone": OWNER})

    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_FALLBACK_AGENT: fake_llm.agent_id, CONF_APPROVAL_DEVICES: ["mobile_app_phone"]},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return Home(hass, house, fake_llm, entry)


# -- learning ---------------------------------------------------------------


async def test_learns_a_relative_command_for_every_light(home: Home) -> None:
    """One AI run and a yes: the original, a variation and the opposite work without AI."""
    home.ai_does((ADJUST, {"name": "Bedside Lamp", "adjustment": "warmer"}), reply="Warmer now.")
    speech = await home.say("Make the bedside lamp warmer.")
    assert home.lights == [{"entity_id": "light.bedside_lamp", "color_temp_kelvin": 3500}]
    assert speech.startswith("Warmer now. Should I remember “make any light warmer”")
    assert home.result.continue_conversation
    assert not home.rules, "nothing is saved before a yes"

    assert "works without AI" in await home.say("Yes")
    assert len(home.lights) == 1, "saving must not run it again"
    assert home.ai.calls == 1

    for text, light, kelvin in (
        ("make the bedside lamp warmer", "light.bedside_lamp", 3500),
        ("please make piano lamp warmer", "light.piano_lamp", 3500),
        ("make the piano lamp cooler", "light.piano_lamp", 4500),
    ):
        await home.say(text, new=True)
        assert home.lights[-1] == {"entity_id": light, "color_temp_kelvin": kelvin}, text
    assert home.ai.calls == 1
    assert len(home.lights) == 4


async def test_rule_survives_a_restart_without_ai(home: Home) -> None:
    """Saved sentences don't need the AI agent to exist."""
    home.ai_does((ADJUST, {"name": "Bedside Lamp", "adjustment": "dimmer"}))
    await home.say("Make the bedside lamp dimmer")
    await home.say("yes")
    conversation.async_unset_agent(home.hass, home.hass.config_entries.async_get_entry(home.ai.agent_id))
    assert await home.hass.config_entries.async_reload(home.entry.entry_id)
    await home.hass.async_block_till_done()

    await home.say("make the piano lamp dimmer", new=True)
    assert home.lights[-1]["entity_id"] == "light.piano_lamp"
    assert home.lights[-1]["brightness"] < 128
    assert "can't reach the AI" in await home.say("sing me a song about lamps", new=True)
    assert home.ai.calls == 1


@pytest.mark.parametrize("answer", ["No", "cancel", "no thanks", "never mind"])
async def test_refusal_saves_nothing(home: Home, answer: str) -> None:
    """The action stays done and nothing is stored."""
    home.ai_does((ADJUST, {"name": "Bedside Lamp", "adjustment": "warmer"}))
    await home.say("Make the bedside lamp warmer")
    await home.say(answer)
    assert len(home.lights) == 1
    assert not home.learner.store.entries
    assert not home.learner.store.data["rejected_keys"]
    assert not sentences_file(home.hass).exists()


async def test_questions_and_failures_are_not_offered(home: Home) -> None:
    """Only a finished action leads to an offer."""
    home.ai_does(reply="Because it was dim.")
    assert await home.say("Tell me a joke about lamps") == "Because it was dim."
    assert not home.result.continue_conversation

    home.hass.states.async_set("light.bedside_lamp", "off", {"friendly_name": "Bedside Lamp"})
    home.ai_does((ADJUST, {"name": "Bedside Lamp", "adjustment": "warmer"}), reply="It is off.")
    assert await home.say("Make the bedside lamp warmer", new=True) == "It is off."
    assert not home.lights


async def test_unrelated_reply_is_a_new_request(home: Home) -> None:
    """An open question never swallows the next command."""
    home.ai_does((ADJUST, {"name": "Bedside Lamp", "adjustment": "warmer"}))
    await home.say("Make the bedside lamp warmer")
    await home.say("turn off the piano lamp")
    assert home.house.turn_off_calls[-1].data["entity_id"] in ("light.piano_lamp", ["light.piano_lamp"])
    assert await home.say("yes") == "There's nothing waiting for an answer."
    assert not home.rules


async def test_other_user_cannot_answer(home: Home, hass: HomeAssistant) -> None:
    """A question belongs to whoever was asked."""
    home.ai_does((ADJUST, {"name": "Bedside Lamp", "adjustment": "warmer"}))
    await home.say("Make the bedside lamp warmer")
    asked_in = home.conversation_id
    await home.say("yes", new=True)
    assert not home.rules
    home.conversation_id = asked_in
    await home.say("yes")
    assert home.rules


async def test_stale_question_expires(home: Home, monkeypatch) -> None:
    """A late yes means nothing."""
    from custom_components.assist_learner import conversation as agent

    home.ai_does((ADJUST, {"name": "Bedside Lamp", "adjustment": "warmer"}))
    await home.say("Make the bedside lamp warmer")
    now = agent.time.monotonic()
    monkeypatch.setattr(agent.time, "monotonic", lambda: now + agent.PENDING_SECONDS + 1)
    assert await home.say("yes") == "There's nothing waiting for an answer."
    assert not home.rules


# -- clarifying -------------------------------------------------------------


async def test_example_conversation(home: Home) -> None:
    """The conversation from the task, word for word."""
    home.ai_does((ADJUST, {"name": "Bedside Lamp", "adjustment": "warmer"}), reply="Done!")
    assert await home.say("Make the reading lamp warmer.") == "Did you mean the Bedside Lamp?"
    assert not home.lights, "a guess must not run"
    assert await home.say("No.") == "Which light did you mean?"
    speech = await home.say("The piano lamp.")
    assert home.lights == [{"entity_id": "light.piano_lamp", "color_temp_kelvin": 3500}]
    assert speech == (
        "Made Piano Lamp warmer. Should I save “reading lamp” as another name for it?"
    )
    speech = await home.say("Yes.")
    assert speech.startswith("Saved “reading lamp”. Should I remember “make any light warmer”")
    assert "reading lamp" in er.async_get(home.hass).async_get("light.piano_lamp").aliases
    assert "works without AI" in await home.say("yes")
    assert len(home.lights) == 1

    calls = home.ai.calls
    await home.say("make the reading lamp warmer", new=True)
    assert home.lights[-1]["entity_id"] == "light.piano_lamp"
    await home.say("make the piano lamp cooler", new=True)
    assert len(home.lights) == 3
    assert home.ai.calls == calls


async def test_declined_alias_is_not_hidden_in_the_rule(home: Home) -> None:
    """Saying no to the name and yes to the rule keeps the name unknown."""
    home.ai_does((ADJUST, {"name": "Bedside Lamp", "adjustment": "warmer"}))
    await home.say("Make the reading lamp warmer")
    await home.say("no, the piano lamp")
    assert "I won't save that name" in await home.say("no")
    await home.say("yes")
    assert home.rules
    assert "reading" not in str(home.rules)
    assert "reading" not in sentences_file(home.hass).read_text()
    assert "reading lamp" not in er.async_get(home.hass).async_get("light.piano_lamp").aliases
    await home.say("make the reading lamp warmer", new=True)
    assert len(home.lights) == 1, "the unknown name still has to be asked about"


async def test_cancel_while_clarifying(home: Home) -> None:
    """Nothing runs after a cancel."""
    home.ai_does((ADJUST, {"name": "Bedside Lamp", "adjustment": "warmer"}))
    await home.say("Make the reading lamp warmer")
    assert await home.say("cancel") == "OK, I didn't change anything."
    await home.say("yes")
    assert not home.lights


async def test_alias_conflict_is_not_offered(home: Home) -> None:
    """A name that belongs to something else is never suggested."""
    ar.async_get(home.hass).async_create("Reading Corner")
    home.ai_does((ADJUST, {"name": "Bedside Lamp", "adjustment": "warmer"}))
    await home.say("Make the reading corner warmer")
    speech = await home.say("yes")
    assert "another name" not in speech
    assert len(home.lights) == 1


async def test_absolute_guess_for_a_relative_request_is_refused(home: Home) -> None:
    """The AI may not work out a value itself."""
    home.ai_does(("light__HassLightSet", {"name": "Bedside Lamp", "temperature": 2700}))
    await home.say("Make the bedside lamp warmer")
    assert not home.lights
    assert not home.result.continue_conversation


async def test_missing_room_never_widens(home: Home) -> None:
    """Without a room, "the lights" doesn't become the whole home."""
    home.ai_does(("intent__HassTurnOff", {"domain": ["light"]}))
    assert await home.say("Switch those lights off for me") == "Which light did you mean?"
    assert not home.house.turn_off_calls


async def test_repeated_tool_call_runs_once(home: Home) -> None:
    """An AI that calls a tool twice changes the light once."""
    call = (ADJUST, {"name": "Bedside Lamp", "adjustment": "warmer"})
    home.ai_does(call, call)
    await home.say("Make the bedside lamp warmer")
    assert len(home.lights) == 1


async def test_ai_failure_is_explained_and_not_retried(home: Home) -> None:
    """A lost connection after an action never leads to a second try."""

    async def fail(_input):
        home.ai.calls += 1
        raise ConnectionError("no network")

    home.ai.async_process = fail
    speech = await home.say("Make the bedside lamp warmer")
    assert "can't reach the AI" in speech
    assert home.ai.calls == 1


# -- sensitive actions ------------------------------------------------------


async def _ask_unlock(home: Home, by_ai: bool) -> str:
    if by_ai:
        home.ai_does(("intent__HassTurnOff", {"name": "Front Door", "domain": ["lock"]}), reply="Unlocked!")
        return await home.say("Let me in through the front door", new=True)
    return await home.say("unlock the front door", new=True)


@pytest.mark.parametrize("by_ai", [False, True])
async def test_approval_runs_the_action_once(home: Home, by_ai: bool) -> None:
    """Only the phone can release it, on the local and on the AI path."""
    speech = await _ask_unlock(home, by_ai)
    assert speech == "Approve it on your phone or watch to unlock Front Door. You have 30 seconds."
    assert not home.unlock
    push = home.pushes[0].data
    assert push["message"].startswith("Unlock Front Door")
    assert push["data"]["actions"][0]["authenticationRequired"] is True

    await home.say("yes")
    assert not home.unlock, "voice can't approve"

    approve, deny = home.button("APPROVE"), home.button("DENY")
    await home.tap(approve, user="somebody-else")
    assert not home.unlock
    await home.tap(approve)
    assert len(home.unlock) == 1
    await home.tap(approve)
    await home.tap(deny)
    assert len(home.unlock) == 1
    assert not home.learner.store.entries


@pytest.mark.parametrize("by_ai", [False, True])
async def test_denied_or_expired_does_nothing(
    home: Home, by_ai: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A no, silence and a late yes all mean no."""
    await _ask_unlock(home, by_ai)
    await home.tap(home.button("DENY"))
    await home.tap(home.button("APPROVE"))
    assert not home.unlock

    home.pushes.clear()
    monkeypatch.setattr(approval.Approvals.async_request, "__kwdefaults__", {"timeout": 0.01})
    await _ask_unlock(home, by_ai)
    late = home.button("APPROVE")
    await home.hass.async_block_till_done(wait_background_tasks=True)
    await home.tap(late)
    assert not home.unlock


async def test_no_phone_means_no_action(home: Home, monkeypatch) -> None:
    """Without a way to approve, the answer is no."""
    monkeypatch.setattr(approval, "_registrations", lambda _: {})
    assert "none is available" in await home.say("unlock the front door")
    assert not home.unlock


async def test_voice_can_withdraw_an_approval(home: Home) -> None:
    """Cancel works while the phone is asking."""
    await _ask_unlock(home, by_ai=False)
    assert await home.say("cancel") == "Cancelled. I won't unlock Front Door."
    await home.tap(home.button("APPROVE"))
    assert not home.unlock


async def test_target_that_changed_is_not_run(home: Home) -> None:
    """Exposure is checked again after the approval."""
    from homeassistant.components.homeassistant.exposed_entities import async_expose_entity

    await _ask_unlock(home, by_ai=False)
    async_expose_entity(home.hass, "conversation", "lock.front_door", False)
    await home.tap(home.button("APPROVE"))
    assert not home.unlock


async def test_other_agents_are_guarded_too(home: Home) -> None:
    """The built-in agent can't go around the approval."""
    result = await conversation.async_converse(
        home.hass, "unlock the front door", None, Context(), language="en",
        agent_id=conversation.HOME_ASSISTANT_AGENT,
    )
    assert "Approve it on your phone" in result.response.speech["plain"]["speech"]
    assert not home.unlock
    await home.settle()
    await home.tap(home.button("DENY"))


async def test_script_that_unlocks_needs_approval(home: Home) -> None:
    """Wrapping a lock in a script changes nothing, whichever way it's started."""
    from homeassistant.components.homeassistant.exposed_entities import async_expose_entity

    assert await async_setup_component(
        home.hass,
        "script",
        {
            "script": {
                "welcome_home": {
                    "alias": "Welcome Home",
                    "sequence": [
                        {"if": [], "then": [{"action": "lock.unlock", "target": {"entity_id": "lock.front_door"}}]}
                    ],
                },
                "cosy": {
                    "alias": "Cosy Evening",
                    "sequence": [{"action": "light.turn_on", "target": {"entity_id": "light.piano_lamp"}}],
                },
            }
        },
    )
    for script in ("welcome_home", "cosy"):
        async_expose_entity(home.hass, "conversation", f"script.{script}", True)
    await home.hass.async_block_till_done()

    home.ai_does(("script__welcome_home", {}))
    assert "Approve it" in await home.say("Do the welcome home thing", new=True)
    assert not home.unlock
    await home.tap(home.button("APPROVE"))
    assert len(home.unlock) == 1

    home.ai_does(("script__cosy", {}))
    await home.say("I would like a cosy evening", new=True)
    assert home.lights
    assert len(home.unlock) == 1


async def test_unknown_light_is_not_called_off(home: Home) -> None:
    """After a restart a light may not have reported yet, and nobody knows if it's off."""
    from custom_components.assist_learner.adjust import plan_adjustment

    home.hass.states.async_set("light.piano_lamp", "unknown")
    data, why = plan_adjustment(home.hass.states.get("light.piano_lamp"), "warmer")
    assert data is None
    assert why == "hasn't reported its state yet"
