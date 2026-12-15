"""Event entity: fires whenever a chore is done, in the app or from Home Assistant."""

from __future__ import annotations

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import FlatasticConfigEntry
from .const import EVENT_TYPE_COMPLETED
from .coordinator import FlatasticCoordinator
from .entity import FlatasticEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FlatasticConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([FlatasticChoreCompletedEvent(entry.runtime_data)])


class FlatasticChoreCompletedEvent(FlatasticEntity, EventEntity):
    """One entity per flat. Event data: chore, who and points.

    The event fires when a refresh observes the completion in Flatastic.
    """

    _attr_translation_key = "chore_completed"
    _attr_event_types = [EVENT_TYPE_COMPLETED]

    def __init__(self, coordinator: FlatasticCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_chore_completed"
        self._seen: dict[tuple[str, int | None, int | None], None] = {}

    @callback
    def _handle_coordinator_update(self) -> None:
        if not self.coordinator.last_update_success:
            super()._handle_coordinator_update()
            return

        data = self.coordinator.data
        published = False
        for done in data.completions:
            key = (done.chore_id, done.scheduled_for, done.done_at)
            if key in self._seen:
                continue
            self._seen[key] = None
            self._trigger_event(
                EVENT_TYPE_COMPLETED,
                {
                    "chore": done.title,
                    "chore_id": done.chore_id,
                    "completed_by": data.user_name(done.user_id),
                    "completed_by_id": done.user_id,
                    "points": done.points,
                    "done_at": dt_util.utc_from_timestamp(done.done_at).isoformat()
                    if done.done_at is not None
                    else None,
                    "scheduled_for": dt_util.utc_from_timestamp(done.scheduled_for).isoformat()
                    if done.scheduled_for is not None
                    else None,
                    "source": done.source,
                },
            )
            self.async_write_ha_state()
            published = True
        if len(self._seen) > 500:
            # Keep the most recent keys; dicts preserve insertion order.
            self._seen = dict.fromkeys(list(self._seen)[-100:])
        if not published:
            super()._handle_coordinator_update()
