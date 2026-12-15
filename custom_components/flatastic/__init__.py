"""The Flatastic integration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_API_KEY, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import FlatasticApi
from .const import CONF_CLIENT_VERSION, DEFAULT_CLIENT_VERSION, DOMAIN
from .coordinator import FlatasticCoordinator
from .services import async_setup_services

PLATFORMS = [
    Platform.CALENDAR,
    Platform.EVENT,
    Platform.NOTIFY,
    Platform.SENSOR,
    Platform.TODO,
]

type FlatasticConfigEntry = ConfigEntry[FlatasticCoordinator]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the integration-wide actions."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: FlatasticConfigEntry) -> bool:
    """Set up Flatastic from a config entry."""
    api = FlatasticApi(
        entry.data[CONF_API_KEY],
        async_get_clientsession(hass),
        entry.options.get(CONF_CLIENT_VERSION, DEFAULT_CLIENT_VERSION),
    )
    coordinator = FlatasticCoordinator(hass, entry, api)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: FlatasticConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
