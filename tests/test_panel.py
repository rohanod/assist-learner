"""What the sidebar panel can do: edit, disable, delete, test and count."""

import pytest

from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.assist_learner.panel import async_test, snapshot

from .conftest import sentences_file
from .test_agent import ADJUST, Home, home  # noqa: F401


@pytest.fixture
async def taught(home: Home) -> Home:  # noqa: F811
    """A home that knows one rule, its opposite and one alias."""
    home.ai_does((ADJUST, {"name": "Bedside Lamp", "adjustment": "warmer"}))
    await home.say("Make the reading lamp warmer")
    await home.say("no, the piano lamp")
    await home.say("yes")
    await home.say("yes")
    assert len(home.rules) == 2
    return home


def _rule(home: Home, word: str) -> dict:  # noqa: F811
    return next(r for r in snapshot(home.hass)["rules"] if word in r["sentence"])


async def _would(home: Home, text: str) -> dict:  # noqa: F811
    return await async_test(home.hass, text, None, Context())


async def test_test_box_never_runs_anything(taught: Home) -> None:
    """Trying a sentence shows the target and leaves the light alone."""
    lights = len(taught.lights)
    result = await _would(taught, "make the bedside lamp cooler")
    assert result["outcome"] == "rule"
    assert [t["name"] for t in result["targets"]] == ["Bedside Lamp"]
    assert result["slots"] == {"adjustment": "cooler"}
    locked = await _would(taught, "unlock the front door")
    assert locked["targets"][0]["approval"] == "it is a lock"
    assert (await _would(taught, "tell me a story"))["outcome"] == "ai"
    assert len(taught.lights) == lights
    assert not taught.unlock
    assert not taught.pushes


async def test_test_box_understands_combined_commands(taught: Home) -> None:
    """The preview says the same as the agent does, and still runs nothing."""
    lights, calls = len(taught.lights), taught.ai.calls
    text = "make the bedside lamp cooler and unlock the front door"
    result = await _would(taught, text)
    assert result["outcome"] == "parts"
    first, second = result["parts"]
    assert (first["text"], first["outcome"]) == ("make the bedside lamp cooler", "rule")
    assert first["targets"][0]["approval"] is None
    assert (second["text"], second["outcome"]) == ("unlock the front door", "builtin")
    assert second["targets"][0]["approval"] == "it is a lock"
    shared = await _would(taught, "turn off the piano lamp and the bedside lamp")
    assert [p["text"] for p in shared["parts"]] == ["turn off the piano lamp", "turn off the bedside lamp"]
    woken = await _would(taught, "ok nabu, turn off the piano lamp and the bedside lamp")
    assert woken["outcome"] == "parts"
    for unclear in (
        "turn off the piano lamp and frobnicate the toaster",
        "turn off the lights and the lamp in the bedroom",
        "don't turn off the piano lamp and the bedside lamp",
    ):
        assert (await _would(taught, unclear))["outcome"] == "ai"
    assert len(taught.lights) == lights and taught.ai.calls == calls
    assert not taught.house.turn_off_calls and not taught.unlock and not taught.pushes


async def test_disabled_and_deleted_rules_stop_matching(taught: Home) -> None:
    """Off means off, and on brings it back."""
    rule = _rule(taught, "warmer")
    assert await taught.learner.async_update_rule(rule["id"], rule["rev"], None, False) is None
    assert (await _would(taught, "make the piano lamp warmer"))["outcome"] == "ai"
    assert (await _would(taught, "make the piano lamp cooler"))["outcome"] == "rule"
    rule = _rule(taught, "warmer")
    assert not rule["enabled"]
    assert await taught.learner.async_update_rule(rule["id"], rule["rev"], None, True) is None
    assert (await _would(taught, "make the piano lamp warmer"))["outcome"] == "rule"

    assert await taught.learner.async_forget(rule["id"])
    assert (await _would(taught, "make the piano lamp warmer"))["outcome"] == "ai"
    assert "warmer" not in sentences_file(taught.hass).read_text()


async def test_disabling_a_hand_edited_rule_works(taught: Home) -> None:
    """A block changed in the file is still ours to turn off."""
    path = sentences_file(taught.hass)
    path.write_text(path.read_text().replace("[please]", "[please|kindly]"))
    rule = _rule(taught, "warmer")
    assert await taught.learner.async_update_rule(rule["id"], rule["rev"], None, False) is None
    assert "warmer" not in path.read_text()


async def test_edit_is_checked_and_rolled_back(taught: Home) -> None:
    """A good edit widens the rule. A bad one changes nothing."""
    rule = _rule(taught, "warmer")
    update = taught.learner.async_update_rule
    good = "[please] (make|turn|get|warm) [the|my] {name} (warmer|up)"
    assert await update(rule["id"], rule["rev"], good, None) is None
    assert (await _would(taught, "warm the piano lamp up"))["outcome"] == "rule"

    rule = _rule(taught, "warmer")
    for bad in ("make {name} (warmer", "make {area} warmer", "please heat {name} thoroughly"):
        assert await update(rule["id"], rule["rev"], bad, None)
        assert _rule(taught, "warmer")["sentence"] == good
    assert (await _would(taught, "make the piano lamp warmer"))["outcome"] == "rule"
    assert "changed somewhere else" in await update(rule["id"], "old", good, None)


async def test_alias_edits_reach_home_assistant(taught: Home) -> None:
    """Rename, disable and delete change the real alias and nothing else."""
    registry = er.async_get(taught.hass)
    registry.async_update_entity(
        "light.piano_lamp",
        aliases=[*registry.async_get("light.piano_lamp").aliases, "grand light show"],
    )
    names = lambda: registry.async_get("light.piano_lamp").aliases  # noqa: E731
    alias = snapshot(taught.hass)["aliases"][0]
    update = taught.learner.async_update_alias
    assert "already a name" in update(alias["id"], "Bedside Lamp", None)
    assert "reading lamp" in names()
    assert update(alias["id"], "music lamp", None) is None
    assert "music lamp" in names() and "reading lamp" not in names()
    assert update(alias["id"], None, False) is None
    assert "music lamp" not in names()
    assert update(alias["id"], None, True) is None
    assert taught.learner.async_delete_alias(alias["id"])
    assert "music lamp" not in names()
    assert "grand light show" in names() and er.COMPUTED_NAME in names()


async def test_usage_is_counted(taught: Home, hass: HomeAssistant) -> None:
    """The panel shows how requests were handled."""
    await taught.say("make the bedside lamp warmer", new=True)
    data = snapshot(hass)
    assert _rule(taught, "warmer")["uses"] == 1
    assert data["history"][0]["source"] == "rule"
    day = next(iter(data["daily"].values()))
    # The misheard name was asked about without AI.
    assert day == {"rule": 1, "clarified": 1}
    taught.learner.async_clear_history()
    assert not snapshot(hass)["history"]
    assert len(taught.rules) == 2
