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


async def test_only_assist_asks_the_phone(home: Home) -> None:  # noqa: F811
    """An app on the MCP server runs directly. The same tools from any assistant don't."""
    from homeassistant.helpers.llm import LLMContext, ToolInput, async_get_api

    owner = await home.hass.auth.async_create_user("Owner", group_ids=["system-admin"])
    publish = async_mock_service(home.hass, "mqtt", "publish")
    unlock = ToolInput("intent__HassTurnOff", {"name": "Front Door", "domain": ["lock"]})
    call = ToolInput(
        "homeassistant__call_action",
        {"action": "mqtt.publish", "data": {"topic": "some/topic", "payload": "x"}},
    )
    apis = [api.id for api in llm.async_get_apis(home.hass)]

    async def use(platform: str) -> None:
        context = LLMContext(platform, Context(user_id=owner.id), "en", "conversation", None)
        assist = await async_get_api(home.hass, "assist", context)
        name = next(t.name for t in assist.tools if t.name.endswith("HassTurnOff"))
        await assist.async_call_tool(ToolInput(name, unlock.tool_args))
        if "homeassistant" in apis:
            admin = await async_get_api(home.hass, "homeassistant", context)
            if call.tool_name in [tool.name for tool in admin.tools]:
                await admin.async_call_tool(call)
        await home.hass.async_block_till_done()

    await use("google_generative_ai_conversation")
    assert not home.unlock and not publish and home.pushes
    await home.tap(home.button("DENY"))
    home.pushes.clear()
    await use("mcp_server")
    assert len(home.unlock) == 1 and not home.pushes

    # An app that talks to an assistant is using Assist again.
    assert "Approve it" in await _builtin(home.hass, "unlock the front door")
    assert len(home.unlock) == 1


async def test_refuses_while_the_entry_is_not_loaded(home: Home) -> None:  # noqa: F811
    """A reload or a failed setup must not open a gap."""
    assert await home.hass.config_entries.async_unload(home.entry.entry_id)
    assert "none is available" in await _builtin(home.hass, "unlock the front door")
    assert not home.unlock
    assert await home.hass.config_entries.async_remove(home.entry.entry_id)
    await _builtin(home.hass, "unlock the front door")
    assert len(home.unlock) == 1, "removing the integration lifts the requirement"


async def test_what_counts_as_sensitive(home: Home) -> None:  # noqa: F811
    """The type decides, never the name, and wrappers are looked through."""
    hass = home.hass

    def why(target: str, name: str, /, **attributes) -> str | None:
        hass.states.async_set(target, "off", {"friendly_name": name, **attributes})
        return sensitive_reason(hass, target)

    assert why("cover.garage_door", "Garage Door")
    assert why("cover.left", "Left", device_class="gate")
    assert why("group.exits", "Exits", entity_id=["light.piano_lamp", "lock.front_door"])
    assert why("cover.mystery", "Living Room"), "an unknown type could be a garage door"
    assert why("switch.lamp_plug", "Lamp", device_class="outlet") == "it is a plug"
    assert not why("cover.bedroom", "Door Blind", device_class="blind")
    for entity_id in ("switch.garage_lock", "input_boolean.oven", "scene.printer", "button.gate"):
        assert not why(entity_id, "Garage Door Lock Oven Printer Security")
    assert not why("switch.shown_as_switch", "3D Printer Plug", device_class="switch")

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


async def test_targets_are_resolved_like_home_assistant_does(home: Home) -> None:  # noqa: F811
    """A device, room or registry id leads to the lock just like its entity id."""
    from homeassistant.helpers import device_registry as dr, entity_registry as er

    from custom_components.assist_learner.sensitive import action_reason

    hass, registry = home.hass, er.async_get(home.hass)
    lock = registry.async_get("lock.front_door")
    config_entry = next(e for e in hass.config_entries.async_entries("test"))
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=config_entry.entry_id, identifiers={("test", "door")}, name="Door"
    )
    registry.async_update_entity("lock.front_door", device_id=device.id)
    kitchen = home.house.kitchen.id
    dr.async_get(hass).async_update_device(device.id, area_id=kitchen)

    held = [
        # The mocked lock's integration is called "test".
        {"action": "test.open_now", "target": {"device_id": device.id}},
        {"action": "test.open_now", "target": {"area_id": kitchen}},
        {"action": "test.open_now", "target": {"entity_id": "{{ door }}"}},
        {"action": "homeassistant.turn_off", "target": {"area_id": kitchen}},
        {"action": "homeassistant.turn_off", "target": {"entity_id": lock.id}},
        {"action": "homeassistant.turn_off", "target": {"entity_id": "Lock.Front_Door"}},
        {"action": " Lock.Unlock ", "target": {"entity_id": "x.y"}},
        {"device_id": device.id, "domain": "button", "type": "press", "entity_id": lock.id},
    ]
    for action in held:
        assert action_reason(hass, action), action
    fine = [
        {"action": "homeassistant.turn_off", "target": {"area_id": home.house.bedroom.id}},
        {"action": "light.turn_off", "target": {"area_id": kitchen}},
        {"action": "light.turn_on", "target": {"entity_id": "light.piano_lamp"}},
    ]
    for action in fine:
        assert not action_reason(hass, action), action


async def test_waiting_for_a_sentence_is_held(home: Home) -> None:  # noqa: F811
    """An automation that listens halfway can't be answered by voice either."""
    from custom_components.assist_learner.sensitive import sentence_reason

    waiting = {"wait_for_trigger": [{"trigger": "conversation", "command": "let them in"}]}
    assert await async_setup_component(
        home.hass,
        "automation",
        {
            "automation": [
                {
                    "alias": "Doorbell",
                    "triggers": [{"trigger": "event", "event_type": "bell"}],
                    "actions": [waiting, {"action": "lock.unlock", "target": LOCK}],
                }
            ]
        },
    )
    assert sentence_reason(home.hass, ["let them in"])


async def test_linked_light_automations_stay_ordinary(home: Home) -> None:  # noqa: F811
    """A chain of harmless automations doesn't make a light sensitive."""
    chain = ["light.piano_lamp", *(f"light.step_{i}" for i in range(8)), "light.piano_lamp"]
    automations = [
        {
            "alias": f"Step {i}",
            "triggers": [{"trigger": "state", "entity_id": source}],
            "actions": [{"action": "light.turn_on", "target": {"entity_id": target}}],
        }
        for i, (source, target) in enumerate(zip(chain, chain[1:]))
    ]
    automations.append(
        {
            "alias": "Lock up",
            "triggers": [{"trigger": "state", "entity_id": "light.piano_lamp_2"}],
            "actions": [{"action": "lock.lock", "target": LOCK}],
        }
    )
    assert await async_setup_component(home.hass, "automation", {"automation": automations})
    assert sensitive_reason(home.hass, "light.piano_lamp") is None
    assert sensitive_reason(home.hass, "light.piano_lamp_2")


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
    assert await home.learner.async_change_rules([*ids, "gone"], "disable") is None
    assert not any(rule["enabled"] for rule in home.rules)
    with patch(
        "custom_components.assist_learner.exporter._write_atomic", side_effect=OSError("disk full")
    ):
        await home.learner.async_change_rules(ids, "enable")
        assert not any(rule["enabled"] for rule in home.rules), "a failed write changes nothing"
    assert await home.learner.async_change_rules(ids, "delete") is None
    assert not home.rules


# -- second review ------------------------------------------------------------


async def test_room_and_colour_are_not_a_misheard_name(home: Home) -> None:  # noqa: F811
    """Only a slightly wrong name is asked about locally."""
    home.ai_does(("light__HassLightSet", {"area": "Kitchen", "color": "blue"}), reply="Blue it is.")
    speech = await home.say("turn the kitchen lights blue")
    assert speech.startswith("Blue it is.")
    assert home.ai.calls == 1


async def test_empty_answer_never_claims_success(home: Home) -> None:  # noqa: F811
    """No action means no "Done"."""
    home.ai_does(reply="")
    assert await home.say("make things cosy for me") == "Sorry, I didn't do anything."


@pytest.mark.parametrize("answer", ["yes but only for the bedside lamp", "yes and turn off the piano lamp"])
async def test_only_a_plain_yes_saves(home: Home, answer: str) -> None:  # noqa: F811
    """Anything added to a yes changes what it means."""
    home.ai_does((ADJUST, {"name": "Bedside Lamp", "adjustment": "warmer"}))
    await home.say("Make the bedside lamp warmer")
    home.ai_does(reply="Okay.")
    await home.say(answer)
    assert not home.rules
    if "turn off" in answer:
        assert len(home.house.turn_off_calls) == 1


async def test_vague_or_partial_requests_teach_nothing(home: Home) -> None:  # noqa: F811
    """"The light" and a described lamp are no names, and half a request is no rule."""
    call = (ADJUST, {"name": "Bedside Lamp", "adjustment": "warmer"})
    for text in ("make the light warmer", "make the lamp next to the sofa warmer"):
        home.ai_does(call)
        assert await home.say(text, new=True) == "Did you mean the Bedside Lamp?"
        speech = await home.say("yes")
        assert "Should I" not in speech, text
    home.ai_does((ADJUST, {"name": "Piano Lamp", "adjustment": "warmer"}), call)
    await home.say("make the piano lamp and the reading lamp warmer", new=True)
    speech = await home.say("yes")
    assert "remember" not in speech


async def test_ai_gives_up_on_a_name(home: Home) -> None:  # noqa: F811
    """If the AI doesn't know the lamp, the user is asked which one it is."""
    home.ai_does(reply="I couldn't find any lights named gallery.")
    speech = await home.say("Make the gallery lights warmer")
    assert speech == "I don't know “gallery lights”. Which light did you mean?"
    speech = await home.say("the piano lamp")
    assert home.lights == [{"entity_id": "light.piano_lamp", "color_temp_kelvin": 3500}]
    assert "Should I save “gallery lights” as another name for it?" in speech
    assert "make any light warmer" in await home.say("yes")
    await home.say("yes")
    calls = home.ai.calls
    await home.say("make the gallery lights warmer", new=True)
    assert home.ai.calls == calls and len(home.lights) == 2


async def test_other_things_are_not_taken_for_lights(home: Home) -> None:  # noqa: F811
    """Heating can get warmer too, and a correction out of nowhere switches nothing."""
    home.ai_does(reply="There is no heating here.")
    assert await home.say("make the heating warmer") == "There is no heating here."
    home.ai_does(reply="What about it?")
    await home.say("no, the piano lamp", new=True)
    assert not home.lights


async def test_answer_to_the_ai_goes_to_the_ai(home: Home) -> None:  # noqa: F811
    """When the AI asks something else, the answer completes the first request."""
    home.ai_does(reply="How much warmer should it be, and which lamp do you mean?")
    await home.say("Could the gallery lamp glow warmer")
    home.ai_does((ADJUST, {"name": "Piano Lamp", "adjustment": "warmer"}), reply="Done.")
    await home.say("the piano lamp, a little")
    assert home.lights == [{"entity_id": "light.piano_lamp", "color_temp_kelvin": 3500}]


async def test_new_request_instead_of_answering_the_ai(home: Home) -> None:  # noqa: F811
    """A command is a command, also right after the AI's question."""
    home.ai_does(reply="Which lamp do you mean?")
    await home.say("Something in here is gloomy")
    calls = home.ai.calls
    await home.say("turn off the piano lamp")
    assert home.ai.calls == calls
    assert len(home.house.turn_off_calls) == 1


async def test_room_name_in_a_topic_is_not_a_trigger(home: Home) -> None:  # noqa: F811
    """A wall switch called after the room has nothing to do with the room's devices."""
    kitchen = home.house.kitchen.id
    unlock = [{"action": "lock.unlock", "target": LOCK}]

    async def why(trigger: dict) -> str | None:
        with patch(
            "custom_components.assist_learner.sensitive._raw_config",
            return_value={"triggers": [trigger], "actions": unlock},
        ):
            return sensitive_reason(home.hass, "light.piano_lamp")

    home.hass.states.async_set("automation.wall_switch", "on")
    assert not await why({"trigger": "mqtt", "topic": f"zigbee2mqtt/{kitchen} Switch"})
    assert not await why({"trigger": "event", "event_type": kitchen})
    assert await why({"trigger": "light.turned_on", "target": {"area_id": kitchen}})
    assert await why({"trigger": "state", "entity_id": ["light.piano_lamp"]})
    assert await why(
        {"trigger": "template", "value_template": "{{ is_state('light.piano_lamp', 'on') }}"}
    )
