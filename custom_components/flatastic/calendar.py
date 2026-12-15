"""Calendar of chore due dates ("Putzplan")."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import FlatasticConfigEntry
from .coordinator import FlatasticCoordinator, chore_due_timestamp
from .entity import FlatasticEntity

PARALLEL_UPDATES = 0

_TEXT = {
    "en": ("Assigned to {name}", "{points} points"),
    "de": ("Zuständig: {name}", "{points} Punkte"),
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FlatasticConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([FlatasticChoreCalendar(entry.runtime_data)])


class FlatasticChoreCalendar(FlatasticEntity, CalendarEntity):
    """The known due date of each scheduled chore as an all-day event."""

    _attr_translation_key = "chore_schedule"

    def __init__(self, coordinator: FlatasticCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_chore_schedule"

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.data.feed_readable("chores")

    @property
    def extra_state_attributes(self) -> dict[str, bool]:
        return {"partial_data": self.coordinator.data.feed_is_partial("chores")}

    @property
    def event(self) -> CalendarEvent | None:
        now = dt_util.now()
        upcoming = (ev for ev in self._events() if ev.end_datetime_local > now)
        return min(upcoming, key=lambda ev: ev.start_datetime_local, default=None)

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        if start_date >= end_date:
            return []
        return sorted(
            (
                ev
                for ev in self._events()
                if ev.end_datetime_local > start_date and ev.start_datetime_local < end_date
            ),
            key=lambda ev: ev.start_datetime_local,
        )

    def _events(self) -> Iterator[CalendarEvent]:
        if not self.available:
            return
        lang = "de" if (self.hass.config.language or "").startswith("de") else "en"
        assigned, points = _TEXT[lang]
        data = self.coordinator.data
        for chore in data.chores:
            due = chore_due_timestamp(chore)
            if due is None:
                continue
            day = dt_util.as_local(dt_util.utc_from_timestamp(due)).date()
            name = data.user_name(chore.get("currentUser"))
            details = []
            if name:
                details.append(assigned.format(name=name))
            if (value := chore.get("points")) is not None:
                details.append(points.format(points=value))
            yield CalendarEvent(
                start=day,
                end=day + timedelta(days=1),
                summary=chore["title"],
                description="\n".join(details) or None,
                uid=f"{chore['id']}-{day.isoformat()}",
            )
