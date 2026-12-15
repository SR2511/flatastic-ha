"""Sensors: chores, flatmates, points, balances and the settlement."""

from __future__ import annotations

import time
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import STATE_HOME, EntityCategory
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util import dt as dt_util

from . import FlatasticConfigEntry
from .const import (
    CHORE_STATES,
    CONF_PERSONS,
    ROTATION_IF_NEEDED,
    STATE_IF_NEEDED,
    STATE_OVERDUE,
    STATE_UNSCHEDULED,
    STATE_UPCOMING,
)
from .coordinator import FlatasticCoordinator, chore_due_timestamp
from .entity import FlatasticEntity, FlatmateEntity

PARALLEL_UPDATES = 0

# Flatastic stores a symbol; Home Assistant wants an ISO 4217 code.
_CURRENCY_CODES = {"€": "EUR", "$": "USD", "£": "GBP", "Fr.": "CHF", "CHF": "CHF"}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FlatasticConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    known_users: set[str] = set()
    known_chores: set[str] = set()

    @callback
    def _add_new() -> None:
        new: list[SensorEntity] = []
        for user in coordinator.data.users:
            uid = str(user.get("id"))
            if uid not in known_users:
                known_users.add(uid)
                new += [
                    FlatasticUserSensor(coordinator, uid),
                    FlatasticPointsSensor(coordinator, uid),
                    FlatasticBalanceSensor(coordinator, uid),
                ]
        for chore in coordinator.data.chores:
            cid = str(chore.get("id"))
            if cid not in known_chores:
                known_chores.add(cid)
                new.append(FlatasticChoreSensor(coordinator, cid))
        if new:
            async_add_entities(new)

    async_add_entities([FlatasticSettlementSensor(coordinator)])
    _add_new()
    entry.async_on_unload(coordinator.async_add_listener(_add_new))


def _assigned(coordinator: FlatasticCoordinator, user_id: str) -> list[dict[str, Any]]:
    return [c for c in coordinator.data.chores if str(c.get("currentUser")) == user_id]


class FlatasticUserSensor(FlatmateEntity, SensorEntity):
    """Number of overdue chores of a flatmate.

    Dashboards find flatmates by the ``user_id`` attribute.
    """

    _attr_icon = "mdi:account"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "chores"
    _unrecorded_attributes = frozenset({"assigned_chores", "person_entity", "home"})

    def __init__(self, coordinator: FlatasticCoordinator, user_id: str) -> None:
        super().__init__(coordinator, user_id)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_user_{user_id}"
        self._person: str | None = coordinator.config_entry.options.get(CONF_PERSONS, {}).get(
            user_id
        )

    @property
    def name(self) -> str:
        return self._first_name

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self._person:
            self.async_on_remove(
                async_track_state_change_event(self.hass, [self._person], self._person_changed)
            )

    @callback
    def _person_changed(self, event: Event[EventStateChangedData]) -> None:
        self.async_write_ha_state()

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.data.feed_readable("chores")

    @property
    def native_value(self) -> int:
        now = time.time()
        return sum(
            1
            for chore in _assigned(self.coordinator, self._user_id)
            if (due := chore_due_timestamp(chore)) is not None and now > due
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data
        person_state = self.hass.states.get(self._person) if self._person else None
        return {
            "user_id": self._user_id,
            "chore_points": data.chore_points(self._user_id),
            "assigned_chores": [c.get("title") for c in _assigned(self.coordinator, self._user_id)],
            "person_entity": self._person,
            "home": (person_state.state == STATE_HOME) if person_state else None,
            "partial_data": self.coordinator.data.feed_is_partial("chores"),
        }


class FlatasticPointsSensor(FlatmateEntity, SensorEntity):
    """Chore points of a flatmate, recorded for long-term statistics."""

    _attr_translation_key = "points"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: FlatasticCoordinator, user_id: str) -> None:
        super().__init__(coordinator, user_id)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_points_{user_id}"

    @property
    def native_value(self) -> int | float | None:
        return self.coordinator.data.chore_points(self._user_id)


class FlatasticBalanceSensor(FlatmateEntity, SensorEntity):
    """Expense balance of a flatmate. Disabled by default: money is private."""

    _attr_translation_key = "balance"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 2
    _attr_entity_registry_enabled_default = False
    _unrecorded_attributes = frozenset({"recent_cashflow"})

    def __init__(self, coordinator: FlatasticCoordinator, user_id: str) -> None:
        super().__init__(coordinator, user_id)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_balance_{user_id}"

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.data.finance_available("statistics")

    @property
    def native_unit_of_measurement(self) -> str:
        currency = self.coordinator.data.currency
        return _CURRENCY_CODES.get(currency, currency)

    @property
    def native_value(self) -> float | None:
        return self.coordinator.data.balance(self._user_id)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data
        if not self.available or not data.finance_available("cashflow"):
            return {}
        recent = sorted(
            (entry for entry in data.cashflow if entry["paidBy"] == self._user_id),
            key=lambda entry: entry["date"],
            reverse=True,
        )[:3]
        return {
            "recent_cashflow": [
                f"{entry['name']}: {entry['totalSum']} {data.currency}" for entry in recent
            ]
        }


class FlatasticChoreSensor(FlatasticEntity, SensorEntity):
    """Schedule state of one chore."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = CHORE_STATES
    _attr_translation_key = "chore"

    def __init__(self, coordinator: FlatasticCoordinator, chore_id: str) -> None:
        super().__init__(coordinator)
        self._chore_id = chore_id
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_chore_{chore_id}"

    @property
    def _chore(self) -> dict[str, Any] | None:
        return self.coordinator.data.chore(self._chore_id)

    @property
    def available(self) -> bool:
        return (
            super().available
            and self.coordinator.data.feed_readable("chores")
            and self._chore is not None
        )

    @property
    def name(self) -> str:
        chore = self._chore
        return str(chore.get("title")) if chore else f"Chore {self._chore_id}"

    @property
    def native_value(self) -> str | None:
        chore = self._chore
        if chore is None:
            return None
        if chore.get("rotationTime") == ROTATION_IF_NEEDED:
            return STATE_IF_NEEDED
        due = chore_due_timestamp(chore)
        if due is None:
            return STATE_UNSCHEDULED
        return STATE_OVERDUE if time.time() > due else STATE_UPCOMING

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        chore = self._chore
        if chore is None:
            return {}
        data = self.coordinator.data
        due = chore_due_timestamp(chore)
        rotation = chore.get("rotationTime")
        marker = chore["lastDoneDate"]
        last_done = data.chore_completed_at(chore)
        assignee_id = chore["currentUser"]
        assignee = data.user_name(assignee_id)
        return {
            "chore_id": self._chore_id,
            "title": chore.get("title"),
            "assigned_person": assignee,
            "assigned_person_id": assignee_id,
            "due_date": dt_util.utc_from_timestamp(due).isoformat() if due is not None else None,
            "last_done": dt_util.utc_from_timestamp(last_done).isoformat()
            if last_done is not None
            else None,
            "last_scheduled_occurrence": dt_util.utc_from_timestamp(marker).isoformat()
            if marker
            else None,
            "periodicity_days": round(rotation / 86400, 2) if rotation and rotation > 0 else None,
            "points": chore.get("points"),
            "partial_data": data.feed_is_partial("chores"),
        }


class FlatasticSettlementSensor(FlatasticEntity, SensorEntity):
    """Open transfers that settle all expenses. Disabled by default."""

    _attr_translation_key = "settlement"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _unrecorded_attributes = frozenset({"transfers"})

    def __init__(self, coordinator: FlatasticCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_settlement"

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.data.finance_available("settlement")

    @property
    def native_value(self) -> int | None:
        return len(self.coordinator.data.settlement) if self.available else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        if not self.available:
            return {}
        data = self.coordinator.data
        return {
            "transfers": [
                {
                    "from": data.user_name(entry["from"]) or entry["from"],
                    "to": data.user_name(entry["to"]) or entry["to"],
                    "amount": round(abs(entry["amount"]), 2),
                    "currency": data.currency,
                }
                for entry in data.settlement
            ]
        }
