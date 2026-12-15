"""Shared base entity."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import FlatasticCoordinator


class FlatasticEntity(CoordinatorEntity[FlatasticCoordinator]):
    """All entities of a config entry belong to one device: the flat."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: FlatasticCoordinator) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=coordinator.data.wg.get("name") or "Flatastic",
            manufacturer="Flatastic",
            entry_type=DeviceEntryType.SERVICE,
            configuration_url="https://www.flatastic-app.com/webapp/",
        )


class FlatmateEntity(FlatasticEntity):
    """Entity that belongs to one flatmate."""

    def __init__(self, coordinator: FlatasticCoordinator, user_id: str) -> None:
        super().__init__(coordinator)
        self._user_id = user_id
        self._attr_translation_placeholders = {"flatmate": self._first_name}

    @property
    def _user(self) -> dict | None:
        return self.coordinator.data.user(self._user_id)

    @property
    def _first_name(self) -> str:
        user = self._user
        return str(user.get("firstName")) if user else f"User {self._user_id}"

    @property
    def available(self) -> bool:
        return (
            super().available
            and self.coordinator.data.feed_healthy("wg")
            and self._user is not None
        )
