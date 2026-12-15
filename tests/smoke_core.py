"""Run the integration on current stable Core without the pytest harness."""

from __future__ import annotations

import asyncio
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from unittest.mock import patch

from homeassistant import loader
from homeassistant.bootstrap import async_load_base_functionality
from homeassistant.config_entries import SOURCE_USER, ConfigEntries, ConfigEntryState
from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant
from homeassistant.core_config import async_process_ha_core_config
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import config_validation as cv, entity_registry as er
from homeassistant.setup import async_setup_component
import probatio

from custom_components.flatastic.api import FlatasticApi
from custom_components.flatastic.const import DOMAIN


async def cloud_response(method: str, path: str, **_kwargs):
    """Provide canned reads at the network boundary."""
    assert method == "GET"
    if path == "/wg":
        return {
            "id": 4711,
            "name": "Smoke Test",
            "flatmates": [{"id": 1, "firstName": "Test"}],
        }
    if path == "/chores/statistics":
        return {"chore": {"1": 12}}
    assert path in {
        "/chores",
        "/shoppinglist",
        "/chores/history",
        "/cashflow",
        "/cashflow/statistics",
        "/cashflow/settlement",
    }, path
    return []


async def main() -> None:
    """Validate form serialization, setup, platform forwarding and unload with no cloud calls."""
    with TemporaryDirectory() as config_dir:
        shutil.copytree(
            Path("custom_components"),
            Path(config_dir, "custom_components"),
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        hass = HomeAssistant(config_dir)
        hass.config.skip_pip = True
        loader.async_setup(hass)
        config = {"homeassistant": {"latitude": 0.0, "longitude": 0.0, "time_zone": "UTC"}}
        hass.config_entries = ConfigEntries(hass, config)
        with (
            patch("custom_components.flatastic.async_get_clientsession"),
            patch("custom_components.flatastic.config_flow.async_get_clientsession"),
            patch.object(FlatasticApi, "_request", side_effect=cloud_response),
        ):
            try:
                await loader.async_get_custom_components(hass)
                assert await async_load_base_functionality(hass)
                assert await async_setup_component(hass, "homeassistant", config)
                await async_process_ha_core_config(hass, config["homeassistant"])
                form = await hass.config_entries.flow.async_init(
                    DOMAIN, context={"source": SOURCE_USER}
                )
                assert form["type"] is FlowResultType.FORM
                assert (
                    probatio.to_field_list(
                        form["data_schema"], custom_serializer=cv.custom_serializer
                    )[0]["name"]
                    == CONF_API_KEY
                )
                created = await hass.config_entries.flow.async_configure(
                    form["flow_id"], {CONF_API_KEY: "local-smoke-fixture"}
                )
                assert created["type"] is FlowResultType.CREATE_ENTRY, created
                entry = created["result"]
                assert entry.unique_id == "4711"
                assert entry.state is ConfigEntryState.LOADED
                assert hass.services.has_service(DOMAIN, "complete_chore")
                await hass.async_block_till_done()
                registry = er.async_get(hass)
                for platform, suffix in (
                    ("calendar", "chore_schedule"),
                    ("event", "chore_completed"),
                    ("notify", "shout"),
                    ("sensor", "user_1"),
                    ("todo", "shopping_list"),
                ):
                    assert registry.async_get_entity_id(
                        platform, DOMAIN, f"{entry.entry_id}_{suffix}"
                    ), platform
                points = registry.async_get_entity_id(
                    "sensor", DOMAIN, f"{entry.entry_id}_points_1"
                )
                assert points and hass.states.get(points).state == "12"
                options = await hass.config_entries.options.async_init(entry.entry_id)
                assert options["step_id"] == "init"
                assert await hass.config_entries.async_unload(entry.entry_id)
            finally:
                await hass.async_stop(force=True)


if __name__ == "__main__":
    asyncio.run(main())
