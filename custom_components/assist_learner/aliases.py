"""Second names for entities, saved as Home Assistant's own aliases."""

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import area_registry as ar, entity_registry as er, floor_registry as fr

from . import targets as tg
from .normalize import STOP_PHRASES, TEMPLATE_CHARS, normalize_text

_MAX_WORDS = 4


@callback
def alias_problem(
    hass: HomeAssistant, entity_id: str, alias: str, *, ignore: str | None = None
) -> str | None:
    """Return why an alias can't be saved, or None. `ignore` is the name it replaces."""
    wanted = normalize_text(alias)
    if any(char in TEMPLATE_CHARS for char in alias) or not 2 <= len(wanted) <= 40:
        return "Use a name of 2 to 40 letters without brackets."
    if len(wanted.split()) > _MAX_WORDS:
        return "Use a name of up to four words."
    if wanted in STOP_PHRASES or tg.is_generic(wanted):
        return f"“{alias}” is too general to be a name."
    if er.async_get(hass).async_get(entity_id) is None:
        return "This entity can't have other names because it has no unique ID."

    for state in hass.states.async_all():
        for name in tg.entity_names(hass, state.entity_id):
            if normalize_text(name) != wanted:
                continue
            if state.entity_id != entity_id:
                return f"“{alias}” is already a name for {state.name}."
            if ignore is None or normalize_text(ignore) != wanted:
                return f"{state.name} already answers to “{alias}”."
    places = [*ar.async_get(hass).async_list_areas(), *fr.async_get(hass).async_list_floors()]
    for place in places:
        if any(normalize_text(name) == wanted for name in (place.name, *(place.aliases or ()))):
            return f"“{alias}” is already the name of a room or floor."
    return None


@callback
def add_alias(hass: HomeAssistant, entity_id: str, alias: str) -> bool:
    """Append an alias, keeping every existing name. Returns whether it is there now."""
    registry = er.async_get(hass)
    if (entry := registry.async_get(entity_id)) is None:
        return False
    # An empty list means "its own name", which has to be spelled out once there are others.
    current = list(entry.aliases) or [er.COMPUTED_NAME]
    if alias not in current:
        registry.async_update_entity(entity_id, aliases=[*current, alias])
    entry = registry.async_get(entity_id)
    return entry is not None and all(name in entry.aliases for name in (*current, alias))


@callback
def remove_alias(hass: HomeAssistant, entity_id: str, alias: str) -> bool:
    """Remove one alias and leave the others alone, including later edits."""
    registry = er.async_get(hass)
    if (entry := registry.async_get(entity_id)) is None or alias not in entry.aliases:
        return False
    registry.async_update_entity(entity_id, aliases=[a for a in entry.aliases if a != alias])
    return True
