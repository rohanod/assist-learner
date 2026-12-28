"""Several things in one request: put together from known commands, or learned as a phrase."""

import pytest

from custom_components.assist_learner.compound import split_request

from .test_agent import ADJUST, Home, home  # noqa: F401
from .test_agent import _ask_unlock  # noqa: F401


@pytest.mark.parametrize(
    ("text", "parts"),
    [
        ("turn off the fan and the lamp", ["turn off the fan", "turn off the lamp"]),
        ("make the lamp and the ceiling warmer", ["make the lamp", "make the ceiling warmer"]),
        ("Pause the tv, then dim the lamp", ["Pause the tv", "dim the lamp"]),
        ("movie time", []),
        ("the lamp and the fan", []),
        ("don't turn off the fan and the lamp", []),
        ("turn off everything except the fan and the lamp", []),
        ("turn off the fan and play Simon and Garfunkel", []),
        ("close the blind and the shade to 20%", ["close the blind to 20%", "close the shade to 20%"]),
        ("turn off the fan and set the lamp to 20%", ["turn off the fan", "set the lamp to 20%"]),
    ],
)
def test_split(text: str, parts: list[str]) -> None:
    """Left-out verbs are filled in, and a name alone is never a command."""
    assert [options[0] for options in split_request(text)] == parts


async def test_known_commands_combine_without_ai(home: Home) -> None:  # noqa: F811
    """Built-in and saved commands work together in one sentence."""
    home.ai_does((ADJUST, {"name": "Bedside Lamp", "adjustment": "warmer"}))
    await home.say("Make the bedside lamp warmer")
    await home.say("yes")
    calls, before = home.ai.calls, len(home.lights)
    speech = await home.say("turn off the piano lamp and make the bedside lamp cooler", new=True)
    assert home.ai.calls == calls
    assert len(home.house.turn_off_calls) == 1
    assert home.lights[-1]["color_temp_kelvin"] == 4500
    assert "Made Bedside Lamp cooler" in speech
    await home.say("make the piano lamp and the bedside lamp warmer", new=True)
    assert home.ai.calls == calls
    assert len(home.lights) == before + 3
    await home.say("turn off the piano lamp and the bedside lamp", new=True)
    assert len(home.house.turn_off_calls) == 3


async def test_one_unknown_part_sends_all_of_it_to_the_ai(home: Home) -> None:  # noqa: F811
    """Nothing runs before the AI has seen the whole request."""
    home.ai_does(reply="No idea.")
    await home.say("turn off the piano lamp and frobnicate the toaster")
    assert home.ai.calls == 1
    assert not home.house.turn_off_calls
    await home.say("turn off the lights and the lamp in the bedroom", new=True)
    assert not home.house.turn_off_calls, "the room belongs to both parts"


async def test_parts_are_learned_on_their_own(home: Home) -> None:  # noqa: F811
    """Two new commands in one request become two rules that combine freely."""
    home.ai_does(
        (ADJUST, {"name": "Bedside Lamp", "adjustment": "warmer"}),
        (ADJUST, {"name": "Piano Lamp", "adjustment": "brighter"}),
    )
    speech = await home.say("make the bedside lamp warmer and make the piano lamp brighter")
    assert "“make any light warmer”" in speech
    speech = await home.say("yes")
    assert "“make any light brighter”" in speech
    await home.say("yes")
    assert len(home.rules) == 4
    calls = home.ai.calls
    await home.say("make the piano lamp cooler and the bedside lamp dimmer", new=True)
    assert home.ai.calls == calls
    assert len(home.lights) == 4


async def test_learns_a_phrase_for_several_steps(home: Home) -> None:  # noqa: F811
    """The steps are read out once, run after a yes, and saved after another."""
    home.ai_does(
        ("intent__HassTurnOff", {"name": "Piano Lamp"}),
        (ADJUST, {"name": "Bedside Lamp", "adjustment": "dimmer"}),
        reply="Enjoy the film!",
    )
    speech = await home.say("movie time")
    assert speech == (
        "I would turn off Piano Lamp (Kitchen); make Bedside Lamp (Bedroom) dimmer. "
        "Should I do that?"
    )
    assert not home.lights and not home.house.turn_off_calls
    speech = await home.say("yes")
    assert speech == (
        "Done. Should I remember “movie time” for these 2 steps, so it works without AI?"
    )
    assert len(home.lights) == len(home.house.turn_off_calls) == 1
    assert "works without AI" in await home.say("yes")
    calls = home.ai.calls
    assert await home.say("movie time", new=True) == "Done."
    assert home.ai.calls == calls
    assert len(home.lights) == len(home.house.turn_off_calls) == 2


async def test_refused_plan_does_nothing(home: Home) -> None:  # noqa: F811
    """No means none of the steps."""
    home.ai_does(
        ("intent__HassTurnOff", {"name": "Piano Lamp"}),
        ("intent__HassTurnOff", {"name": "Bedside Lamp"}),
    )
    await home.say("time for bed")
    assert await home.say("no") == "OK, I didn't do that."
    assert not home.house.turn_off_calls and not home.rules


async def test_lock_in_several_steps_still_waits(home: Home) -> None:  # noqa: F811
    """A yes covers the lights. The lock needs the phone, and nothing is learned."""
    home.ai_does(
        ("intent__HassTurnOff", {"name": "Piano Lamp"}),
        ("intent__HassTurnOff", {"name": "Front Door", "domain": ["lock"]}),
    )
    await home.say("time to go")
    speech = await home.say("yes")
    assert "Approve it on your phone" in speech and "remember" not in speech
    assert len(home.house.turn_off_calls) == 1
    assert not home.unlock
    await home.tap(home.button("APPROVE"))
    assert len(home.unlock) == 1

    speech = await home.say("turn off the bedside lamp and unlock the front door", new=True)
    assert "Approve it on your phone" in speech
    assert len(home.house.turn_off_calls) == 2 and len(home.unlock) == 1
    await home.tap(home.button("DENY", push=-1))
    assert not home.rules


@pytest.mark.parametrize("both", ["", " and the bedside lamp"])
async def test_dont_is_not_a_command(home: Home, both: str) -> None:  # noqa: F811
    """"Don't turn off" never turns anything off."""
    home.ai_does(reply="Okay, I won't.")
    await home.say(f"don't turn off the piano lamp{both}")
    assert not home.house.turn_off_calls
    assert home.ai.calls == 1


async def test_same_name_in_two_rooms(home: Home) -> None:  # noqa: F811
    """A shared name goes to the AI in a combination, and works in a plan."""
    from homeassistant.helpers import entity_registry as er

    registry = er.async_get(home.hass)
    registry.async_update_entity("light.piano_lamp", name="Lamp")
    registry.async_update_entity("light.bedside_lamp", name="Lamp")
    await home.hass.async_block_till_done()
    home.ai_does(reply="Which one?")
    await home.say("turn off the lamp and the kitchen ceiling")
    assert not home.house.turn_off_calls

    home.ai_does(
        ("intent__HassTurnOff", {"name": "Lamp", "area": "Kitchen"}),
        ("intent__HassTurnOff", {"name": "Bedroom Lamp"}),
    )
    assert "Lamp (Kitchen)" in await home.say("movie time", new=True)
    assert "2 steps" in await home.say("yes")
    assert len(home.house.turn_off_calls) == 2


async def test_waiting_lock_is_mentioned_with_a_plan(home: Home) -> None:  # noqa: F811
    """The question about the lamps doesn't hide that the phone is asking too."""
    home.ai_does(
        ("intent__HassTurnOff", {"name": "Front Door", "domain": ["lock"]}),
        ("intent__HassTurnOff", {"name": "Piano Lamp"}),
        ("intent__HassTurnOff", {"name": "Bedside Lamp"}),
    )
    speech = await home.say("good night and unlock the front door")
    assert "Approve it on your phone" in speech and "Should I do that?" in speech
    speech = await home.say("yes")
    assert "remember" not in speech
    assert len(home.house.turn_off_calls) == 2 and not home.unlock
    await home.tap(home.button("DENY"))


async def test_plan_is_honest_about_failures(home: Home) -> None:  # noqa: F811
    """A step that fails is said, and the phrase isn't offered."""
    home.hass.states.async_set("light.bedside_lamp", "off", {"friendly_name": "Bedside Lamp"})
    home.ai_does(
        ("intent__HassTurnOff", {"name": "Piano Lamp"}),
        (ADJUST, {"name": "Bedside Lamp", "adjustment": "dimmer"}),
    )
    await home.say("movie time")
    assert await home.say("yes") == "Only part of that worked."


@pytest.mark.parametrize("text", ["please stop", "sleepy time in here"])
async def test_phrases_that_must_not_be_saved(home: Home, text: str) -> None:  # noqa: F811
    """A stop word and "here" can't stand for fixed steps."""
    home.ai_does(
        ("intent__HassTurnOff", {"name": "Piano Lamp"}),
        ("intent__HassTurnOff", {"name": "Bedside Lamp"}),
    )
    await home.say(text)
    assert "remember" not in await home.say("yes")
