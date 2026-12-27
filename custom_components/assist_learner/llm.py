"""Offers the relative light change to AI agents that use the Assist API."""

from homeassistant.components.llm import LLMTools
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import intent
from homeassistant.helpers.llm import LLM_API_ASSIST, IntentTool, LLMContext, ToolAnnotations

from .adjust import INTENT_ADJUST_LIGHT
from .const import DOMAIN


@callback
def async_get_tools(
    hass: HomeAssistant, llm_context: LLMContext, api_id: str
) -> LLMTools | None:
    """Return the adjust tool while the integration is loaded."""
    if api_id != LLM_API_ASSIST:
        return None
    handler = next(
        (h for h in intent.async_get(hass) if h.intent_type == INTENT_ADJUST_LIGHT), None
    )
    if handler is None:
        return None
    return LLMTools(
        tools=[
            IntentTool(
                f"{DOMAIN}__{INTENT_ADJUST_LIGHT}",
                handler,
                title="Adjust light",
                integration=DOMAIN,
                annotations=ToolAnnotations(destructive=False, open_world=False),
            )
        ]
    )
