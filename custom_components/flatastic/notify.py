"""Notify entity for posting to the shared Flatastic WG board."""

from __future__ import annotations

from homeassistant.components.notify import NotifyEntity, NotifyEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import FlatasticConfigEntry
from .api import FlatasticError
from .const import DOMAIN
from .coordinator import FlatasticCoordinator
from .entity import FlatasticEntity

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FlatasticConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([FlatasticShoutNotify(entry.runtime_data)])


class FlatasticShoutNotify(FlatasticEntity, NotifyEntity):
    """Posts the message (and optional title) as a shout."""

    _attr_translation_key = "wg_board"
    _attr_supported_features = NotifyEntityFeature.TITLE

    def __init__(self, coordinator: FlatasticCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_shout"

    async def async_send_message(self, message: str, title: str | None = None) -> None:
        text = f"{title}: {message}" if title else message
        if not text.strip():
            return
        try:
            await self.coordinator.api.post_shout(text)
        except FlatasticError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="shout_failed",
                translation_placeholders={"error": str(err)},
            ) from err
