"""Every way around the phone approval that a review found, and ordinary things that must still work."""

from unittest.mock import patch

import pytest

from homeassistant.components import conversation
from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import intent, llm
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.assist_learner.sensitive import sensitive_reason

from .test_agent import ADJUST, Home, home  # noqa: F401

LOCK = {"entity_id": "lock.front_door"}


async def _builtin(hass: HomeAssistant, text: str) -> str:
    result = await conversation.async_converse(
        hass, text, None, Context(), language="en", agent_id=conversation.HOME_ASSISTANT_AGENT
    )
    return result.response.speech["plain"]["speech"]


async def _let_me_in(home: Home, actions: list) -> None:  # noqa: F811
    """An intent_script that is started by "let me in please"."""
    config = {"LetIn": {"action": actions, "speech": {"text": "Come in"}}}
    assert await async_setup_component(home.hass, "intent_script", {"intent_script": config})
    await home.hass.async_block_till_done()


async def _fire(home: Home, intent_type: str) -> intent.IntentResponse:  # noqa: F811
    return await intent.async_handle(home.hass, "test", intent_type, {}, assistant="conversation")


@pytest.mark.parametrize(
    "actions",
    [
        [{"action": "lock.unlock", "target": LOCK}],
        [{"action": "lock.{{ 'unlock' }}", "target": LOCK}],
        [{"action": "homeassistant.turn_off", "target": "{{ {'entity_id': 'lock.front_door'} }}"}],
        [{"action": "homeassistant.turn_off", "data": {"entity_id": "{{ 'lock.front_door' }}"}}],
        [{"action": "scene.apply", "data": {"entities": {"lock.front_door": "unlocked"}}}],
        [{"choose": [], "default": [{"parallel": [{"action": "lock.open", "target": LOCK}]}]}],
    ],
)
async def test_intent_script_is_held(home: Home, actions: list) -> None:  # noqa: F811
    """Whatever the shape of the action, it waits for the phone."""
    async_mock_service(home.hass, "scene", "apply")
    turn_off = async_mock_service(home.hass, "homeassistant", "turn_off")
    await _let_me_in(home, actions)
    response = await _fire(home, "LetIn")
    assert response.response_type is intent.IntentResponseType.ERROR
    assert not home.unlock and not turn_off


async def test_reloaded_intent_script_stays_guarded(home: Home) -> None:  # noqa: F811
    """Handlers registered later are wrapped as well."""
    actions = [{"action": "lock.unlock", "target": LOCK}]
    await _let_me_in(home, actions)
    config = {"intent_script": {"LetIn": {"action": actions}}}
    with patch("homeassistant.config.load_yaml_config_file", return_value=config):
        await home.hass.services.async_call("intent_script", "reload", blocking=True)
    response = await _fire(home, "LetIn")
    assert response.response_type is intent.IntentResponseType.ERROR
    assert not home.unlock


async def test_sentence_trigger_is_held(home: Home) -> None:  # noqa: F811
    """An automation started by a sentence needs the phone, on every agent."""
    assert await async_setup_component(
        home.hass,
        "automation",
        {
            "automation": [
                {
                    "alias": "Sesame",
                    "triggers": [{"trigger": "conversation", "command": ["open sesame"]}],
                    "actions": [{"action": "lock.unlock", "target": LOCK}],
                },
                {
                    "alias": "Hello",
                    "triggers": [{"trigger": "conversation", "command": ["say hello"]}],
                    "actions": [{"action": "light.turn_on", "target": {"entity_id": "light.piano_lamp"}}],
                },
            ]
        },
    )
    await home.hass.async_block_till_done()
    assert "Approve it" in await _builtin(home.hass, "open sesame")
    assert not home.unlock
    await home.settle()
    await home.tap(home.button("APPROVE"))
    assert len(home.unlock) == 1

    home.pushes.clear()
    await _builtin(home.hass, "say hello")
    await home.hass.async_block_till_done()
    assert home.lights and not home.pushes


async def test_admin_tool_is_held(home: Home) -> None:  # noqa: F811
    """The tool that calls any action can't unlock either."""
    from homeassistant.helpers.llm import LLMContext, ToolInput, async_get_api

    owner = await home.hass.auth.async_create_user("Owner", group_ids=["system-admin"])
    context = LLMContext("test", Context(user_id=owner.id), "en", "conversation", None)
    apis = [api.id for api in llm.async_get_apis(home.hass)]
    if "homeassistant" not in apis:
        pytest.skip("Not in this Home Assistant version")
    api = await async_get_api(home.hass, "homeassistant", context)
    if "homeassistant__call_action" not in [tool.name for tool in api.tools]:
        pytest.skip("Not in this Home Assistant version")
    result = await api.async_call_tool(
        ToolInput("homeassistant__call_action", {"action": "lock.unlock", "target": LOCK})
    )
    assert result.error
    assert not home.unlock
    await api.async_call_tool(
        ToolInput(
            "homeassistant__call_action",
            {"action": "light.turn_on", "target": {"entity_id": "light.piano_lamp"}},
        )
    )
    assert home.lights


async def test_refuses_while_the_entry_is_not_loaded(home: Home) -> None:  # noqa: F811
    """A reload or a failed setup must not open a gap."""
    assert await home.hass.config_entries.async_unload(home.entry.entry_id)
    assert "none is available" in await _builtin(home.hass, "unlock the front door")
    assert not home.unlock
    assert await home.hass.config_entries.async_remove(home.entry.entry_id)
    await _builtin(home.hass, "unlock the front door")
    assert len(home.unlock) == 1, "removing the integration lifts the requirement"


async def test_what_counts_as_sensitive(home: Home) -> None:  # noqa: F811
    """Names and wrappers are looked through, and lights stay lights."""
    hass = home.hass

    def why(target: str, name: str, /, **attributes) -> str | None:
        hass.states.async_set(target, "off", {"friendly_name": name, **attributes})
        return sensitive_reason(hass, target)

    assert why("cover.garage_door", "Garage Door")
    assert why("cover.left", "Left", device_class="gate")
    assert why("group.exits", "Exits", entity_id=["light.piano_lamp", "lock.front_door"])
    assert why("switch.oven", "Kitchen Oven")
    assert not why("cover.bedroom", "Door Blind", device_class="blind")
    assert not why("switch.garage_light", "Garage Light")
    assert not why("script_x.wake", "Wake-up alarm")
    assert not why("switch.fan_plug", "Bedroom Fan")

    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": [
                {
                    "alias": "Party",
                    "triggers": [{"trigger": "state", "entity_id": "input_boolean.party", "to": "on"}],
                    "actions": [{"action": "lock.unlock", "target": LOCK}],
                },
                {
                    "alias": "Porch",
                    "triggers": [{"trigger": "state", "entity_id": "lock.front_door"}],
                    "actions": [{"action": "light.turn_on", "target": {"entity_id": "light.porch"}}],
                },
            ]
        },
    )
    assert "unlock" in why("input_boolean.party", "Party")
    assert not why("light.porch", "Porch"), "it only reacts to the lock"


async def test_room_wide_command_with_a_lock_is_held(home: Home) -> None:  # noqa: F811
    """A lock can't hide in "everything"."""
    home.ai_does(("intent__HassTurnOff", {"domain": ["light", "lock"], "name": "all"}))
    await home.say("switch everything off")
    assert not home.unlock
    assert not home.house.turn_off_calls


async def test_phone_shows_the_real_reason(home: Home) -> None:  # noqa: F811
    """A harmless name doesn't hide what it does."""
    hass = home.hass
    sequence = [{"action": "lock.unlock", "target": LOCK}]
    assert await async_setup_component(
        hass, "script", {"script": {"cosy": {"alias": "Cosy", "sequence": sequence}}}
    )
    async_expose_entity(hass, "conversation", "script.cosy", True)
    home.ai_does(("script__cosy", {}))
    await home.say("Start cosy")
    assert "lock.unlock" in home.pushes[0].data["message"]
    await home.tap(home.button("DENY"))


# -- conversation findings ----------------------------------------------------


async def test_here_without_a_room_is_asked(home: Home) -> None:  # noqa: F811
    """"In here" never becomes the whole home."""
    home.ai_does(("intent__HassTurnOff", {"domain": ["light"]}))
    speech = await home.say("turn off all the lights in here please everyone")
    assert speech == "Which light did you mean?"
    assert not home.house.turn_off_calls


async def test_new_command_after_no(home: Home) -> None:  # noqa: F811
    """A correction that is a command of its own is one."""
    home.ai_does((ADJUST, {"name": "Bedside Lamp", "adjustment": "warmer"}))
    await home.say("Make the reading lamp warmer")
    await home.say("no, turn off the piano lamp")
    assert len(home.house.turn_off_calls) == 1
    assert not home.lights
    await home.say("no, turn off the bedside lamp", new=True)
    assert len(home.house.turn_off_calls) == 2


@pytest.mark.parametrize("answer", ["yes, the bedside lamp", "yes I did", "yep that's the one", "yes thanks"])
async def test_ordinary_yes(home: Home, answer: str) -> None:  # noqa: F811
    """People rarely say just "yes"."""
    home.ai_does((ADJUST, {"name": "Bedside Lamp", "adjustment": "warmer"}))
    await home.say("Make the reading lamp warmer")
    await home.say(answer)
    assert [light["entity_id"] for light in home.lights] == ["light.bedside_lamp"]


async def test_yes_to_the_ai_is_not_learned(home: Home) -> None:  # noqa: F811
    """A yes to the AI's own question runs once and teaches nothing."""
    home.ai_does(reply="Do you want me to turn on the piano lamp?")
    await home.say("it is a bit gloomy")
    home.ai_does(("intent__HassTurnOn", {"name": "Piano Lamp"}), reply="Done.")
    assert await home.say("yeah") == "Done."
    assert len(home.lights) == 1
    assert not home.result.continue_conversation


async def test_near_miss_works_offline(home: Home) -> None:  # noqa: F811
    """A slightly wrong name is asked about without any AI."""
    home.ai.async_process = None
    assert await home.say("turn on the piano lam") == "Did you mean the Piano Lamp?"
    await home.say("yes")
    assert len(home.lights) == 1


async def test_same_change_worded_twice_runs_once(home: Home) -> None:  # noqa: F811
    """Adding the room doesn't make it another action."""
    home.ai_does(
        (ADJUST, {"name": "Bedside Lamp", "adjustment": "warmer"}),
        (ADJUST, {"name": "Bedside Lamp", "area": "Bedroom", "adjustment": "warmer"}),
    )
    await home.say("Make the bedside lamp warmer")
    assert len(home.lights) == 1


async def test_dim_to_a_value_and_colours_are_allowed(home: Home) -> None:  # noqa: F811
    """Only real relative requests are turned down."""
    home.ai_does(("light__HassLightSet", {"name": "Piano Lamp", "brightness": 50}))
    await home.say("dim the piano lamp down to half")
    assert home.lights[-1]["brightness_pct"] == 50
    home.ai_does(("light__HassLightSet", {"name": "Piano Lamp", "brightness": 20}))
    await home.say("make the piano lamp 20 percent brighter", new=True)
    assert len(home.lights) == 1


# -- learning findings --------------------------------------------------------


async def test_ai_room_is_not_part_of_the_rule(home: Home) -> None:  # noqa: F811
    """"Any light" means any light."""
    home.ai_does((ADJUST, {"name": "Bedside Lamp", "area": "Bedroom", "adjustment": "warmer"}))
    await home.say("Make the bedside lamp warmer")
    await home.say("yes")
    await home.say("make the piano lamp warmer", new=True)
    assert home.lights[-1]["entity_id"] == "light.piano_lamp"
    assert home.ai.calls == 1


async def test_manual_sentence_wins(home: Home) -> None:  # noqa: F811
    """A learned rule never takes over a sentence the user wrote."""
    from pathlib import Path

    path = Path(home.hass.config.path("custom_sentences", "en", "mine.yaml"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        'language: en\nintents:\n  MovieMode:\n    data:\n      - sentences: ["make the piano lamp cooler"]\n'
    )
    await home.hass.services.async_call("conversation", "reload", {}, blocking=True)
    home.ai_does((ADJUST, {"name": "Bedside Lamp", "adjustment": "warmer"}))
    await home.say("Make the bedside lamp warmer")
    await home.say("yes")
    assert home.rules
    from custom_components.assist_learner.panel import async_test

    result = await async_test(home.hass, "make the piano lamp cooler", None, Context())
    assert result.get("intent") == "MovieMode"


async def test_script_rule_runs_the_script(home: Home) -> None:  # noqa: F811
    """A script started by its tool is saved as something that exists."""
    sequence = [{"action": "light.turn_on", "target": {"entity_id": "light.piano_lamp"}}]
    assert await async_setup_component(
        home.hass, "script", {"script": {"cosy": {"alias": "Cosy Evening", "sequence": sequence}}}
    )
    async_expose_entity(home.hass, "conversation", "script.cosy", True)
    home.ai_does(("script__cosy", {}))
    await home.say("I would like a cosy evening")
    if home.result.continue_conversation:
        await home.say("yes")
    before = len(home.lights)
    await home.say("I would like a cosy evening", new=True)
    await home.hass.async_block_till_done()
    assert len(home.lights) == before + 1


async def test_rules_survive_a_punctuated_rename(home: Home) -> None:  # noqa: F811
    """Renaming the lamp it was learned with doesn't lose the rule."""
    from homeassistant.helpers import entity_registry as er

    home.ai_does((ADJUST, {"name": "Bedside Lamp", "adjustment": "warmer"}))
    await home.say("Make the bedside lamp warmer")
    await home.say("yes")
    er.async_get(home.hass).async_update_entity("light.bedside_lamp", name="Bed-side Lamp")
    await home.hass.async_block_till_done()
    await home.learner.async_export()
    await home.say("make the piano lamp warmer", new=True)
    assert home.ai.calls == 1
    rule = home.rules[0]
    for enabled in (False, True):
        assert await home.learner.async_update_rule(rule["id"], rule["updated"], None, enabled) is None


async def test_many_changes_at_once(home: Home) -> None:  # noqa: F811
    """Bulk changes work on what is still there."""
    home.ai_does((ADJUST, {"name": "Bedside Lamp", "adjustment": "warmer"}))
    await home.say("Make the bedside lamp warmer")
    await home.say("yes")
    ids = [rule["id"] for rule in home.rules]
    assert len(ids) == 2
    assert await home.learner.async_change_rules([*ids, "gone"], "disable") == 2
    assert not any(rule["enabled"] for rule in home.rules)
    assert await home.learner.async_change_rules(ids, "delete") == 2
    assert not home.rules
