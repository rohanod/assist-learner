"""Relative light changes: warmer, cooler, brighter, dimmer.

Home Assistant can only set absolute values by voice. A learned sentence needs
the change itself, worked out from each light's state when it runs.
"""

from typing import Any, override

import voluptuous as vol

from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import intent
from homeassistant.util import color as color_util

INTENT_ADJUST_LIGHT = "AssistLearnerAdjustLight"
WARMER, COOLER, BRIGHTER, DIMMER = "warmer", "cooler", "brighter", "dimmer"
ADJUSTMENTS = (WARMER, COOLER, BRIGHTER, DIMMER)

STEP_KELVIN = 500
STEP_PERCENT = 15
_MIN_BRIGHTNESS = 3  # About 1%, so dimming never switches a light off.


def _current_kelvin(state: State) -> int | None:
    if (kelvin := state.attributes.get("color_temp_kelvin")) is not None:
        return int(kelvin)
    if (xy := state.attributes.get("xy_color")) is not None:
        return color_util.color_xy_to_temperature(*xy)
    return None


def plan_adjustment(
    state: State, adjustment: str, amount: int | None = None
) -> tuple[dict[str, Any] | None, str | None]:
    """Return (light.turn_on data, None), or (None, why nothing can change)."""
    if state.state == "unavailable":
        return None, "isn't responding"
    if state.state == "off":
        return None, "is off"
    if state.state != "on":
        # Right after a restart, for example.
        return None, "hasn't reported its state yet"
    attributes = state.attributes
    modes = {str(mode) for mode in attributes.get("supported_color_modes") or ()}

    if adjustment in (WARMER, COOLER):
        low, high = attributes.get("min_color_temp_kelvin"), attributes.get("max_color_temp_kelvin")
        if "color_temp" not in modes or low is None or high is None:
            return None, "can't change its colour temperature"
        current = _current_kelvin(state)
        if current is None:
            return None, "doesn't report its colour temperature"
        step = round((high - low) * amount / 100) if amount else STEP_KELVIN
        current = max(low, min(high, current))
        target = max(low, min(high, current + (-step if adjustment == WARMER else step)))
        if target == current:
            return None, f"is already as {adjustment.removesuffix('er')} as it goes"
        return {"color_temp_kelvin": target}, None

    brightness = attributes.get("brightness")
    if brightness is None or not (modes - {"onoff"}):
        return None, "can't be dimmed"
    step = round(255 * (amount or STEP_PERCENT) / 100)
    target = brightness + (step if adjustment == BRIGHTER else -step)
    target = max(min(_MIN_BRIGHTNESS, brightness), min(255, target))
    if target == brightness:
        return None, f"is already as {'bright' if adjustment == BRIGHTER else 'dim'} as it goes"
    return {"brightness": target}, None


def _join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


class AdjustLightHandler(intent.DynamicServiceIntentHandler):
    """Moves each matched light one step from where it is now."""

    def __init__(self) -> None:
        """Initialize."""
        super().__init__(
            INTENT_ADJUST_LIGHT,
            required_domains={"light"},
            platforms={"light"},
            required_slots={
                "adjustment": intent.IntentSlotInfo(
                    description="The direction of the change",
                    value_schema=vol.In(ADJUSTMENTS),
                )
            },
            optional_slots={
                "amount": intent.IntentSlotInfo(
                    description="How far to move, in percent. Leave out unless the user said it",
                    value_schema=vol.All(vol.Coerce(int), vol.Range(1, 100)),
                )
            },
            description=(
                "Makes lights warmer, cooler, brighter or dimmer relative to how they are now. "
                "Always use this for relative requests and never work out an absolute value"
            ),
        )

    @override
    def get_domain_and_service(self, intent_obj: intent.Intent, state: State) -> tuple[str, str]:
        """Every change is a light.turn_on with new values."""
        return ("light", "turn_on")

    @override
    async def async_handle_states(
        self,
        intent_obj: intent.Intent,
        match_result: intent.MatchTargetsResult,
        match_constraints: intent.MatchTargetsConstraints,
        match_preferences: intent.MatchTargetsPreferences | None = None,
    ) -> intent.IntentResponse:
        """Drop the lights that can't change, then run the rest."""
        adjustment = intent_obj.slots["adjustment"]["value"]
        amount = (intent_obj.slots.get("amount") or {}).get("value")
        able, refused = [], []
        for state in match_result.states:
            _, why = plan_adjustment(state, adjustment, amount)
            (refused if why else able).append((state, why))
        if not able:
            response = intent_obj.create_response()
            state, why = refused[0]
            response.async_set_error(
                intent.IntentResponseErrorCode.FAILED_TO_HANDLE,
                f"{state.name} {why}."
                if len(refused) == 1
                else f"None of those lights can get {adjustment} right now.",
            )
            return response

        match_result.states = [state for state, _ in able]
        response = await super().async_handle_states(
            intent_obj, match_result, match_constraints, match_preferences
        )
        response.async_set_speech(
            f"Made {_join([state.name for state, _ in able])} {adjustment}."
        )
        return response

    @override
    async def async_call_service(
        self, domain: str, service: str, intent_obj: intent.Intent, state: State
    ) -> None:
        """Work out the new value from the light's state at this moment."""
        hass: HomeAssistant = intent_obj.hass
        data, why = plan_adjustment(
            hass.states.get(state.entity_id) or state,
            intent_obj.slots["adjustment"]["value"],
            (intent_obj.slots.get("amount") or {}).get("value"),
        )
        if data is None:
            raise intent.IntentHandleError(f"{state.name} {why}")
        await self._run_then_background(
            hass.async_create_task(
                hass.services.async_call(
                    domain,
                    service,
                    {"entity_id": state.entity_id, **data},
                    context=intent_obj.context,
                    blocking=True,
                ),
                f"{INTENT_ADJUST_LIGHT} {state.entity_id}",
            )
        )
