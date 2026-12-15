"""Config, reauth and options flow."""

from __future__ import annotations

from unittest.mock import patch

from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest

from custom_components.flatastic.api import (
    FlatasticAuthError,
    FlatasticClientRejectedError,
    FlatasticConnectionError,
)
from custom_components.flatastic.const import (
    CONF_CASH_INTERVAL,
    CONF_CLIENT_VERSION,
    CONF_PERSONS,
    CONF_REMIND_COOLDOWN,
    CONF_SCAN_INTERVAL,
    DEFAULT_CLIENT_VERSION,
    DOMAIN,
)

PATCH = "custom_components.flatastic.config_flow.FlatasticApi"
OPTIONS_INPUT = {
    CONF_SCAN_INTERVAL: 5,
    CONF_CASH_INTERVAL: 60,
    CONF_REMIND_COOLDOWN: 15,
    CONF_CLIENT_VERSION: "2.4.0",
}


async def test_user_flow(hass: HomeAssistant, api) -> None:
    with (
        patch(PATCH, return_value=api),
        patch("custom_components.flatastic.FlatasticApi", return_value=api),
    ):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
        assert result["type"] is FlowResultType.FORM
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_API_KEY: "k"}
        )
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "AWG Test 1"
    assert result["result"].unique_id == "4711"


async def test_user_flow_errors(hass: HomeAssistant, api) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    for exc, error in (
        (FlatasticAuthError("x"), "invalid_auth"),
        (FlatasticConnectionError("x"), "cannot_connect"),
        (RuntimeError("x"), "unknown"),
    ):
        api.fail = exc
        with patch(PATCH, return_value=api):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {CONF_API_KEY: "k"}
            )
        assert result["errors"] == {"base": error}


async def test_user_flow_accepts_override_after_version_rejection(hass: HomeAssistant, api) -> None:
    rejected_api = type(api)()
    rejected_api.fail = FlatasticClientRejectedError("version rejected")
    with (
        patch(PATCH, side_effect=[rejected_api, rejected_api, api]) as create_api,
        patch("custom_components.flatastic.FlatasticApi", return_value=api),
    ):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_API_KEY: "k"}
        )
        assert result["step_id"] == "client_version"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_CLIENT_VERSION: "2.3.21"}
        )
        assert result["errors"] == {"base": "client_rejected"}
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_CLIENT_VERSION: " 2.4.0 "}
        )
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].options[CONF_CLIENT_VERSION] == "2.4.0"
    assert [call.args[2] for call in create_api.call_args_list] == [
        DEFAULT_CLIENT_VERSION,
        "2.3.21",
        "2.4.0",
    ]


@pytest.mark.parametrize("invalid_id", [None, "", " ", False, {}, ".", ".."])
async def test_user_flow_requires_a_stable_flat_id(hass: HomeAssistant, api, invalid_id) -> None:
    api.wg["id"] = invalid_id
    with (
        patch(PATCH, return_value=api),
        patch("custom_components.flatastic.FlatasticApi", return_value=api),
    ):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_API_KEY: "k"}
        )
    assert result["errors"] == {"base": "cannot_connect"}
    assert not hass.config_entries.async_entries(DOMAIN)


async def test_already_configured(hass: HomeAssistant, api, setup) -> None:
    with patch(PATCH, return_value=api):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_API_KEY: "k"}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth(hass: HomeAssistant, api, setup) -> None:
    result = await setup.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    with (
        patch(PATCH, return_value=api),
        patch("custom_components.flatastic.FlatasticApi", return_value=api),
        patch.object(
            hass.config_entries, "async_reload", wraps=hass.config_entries.async_reload
        ) as reload_entry,
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_API_KEY: "new-key"}
        )
        await hass.async_block_till_done()
    assert result["reason"] == "reauth_successful"
    assert setup.data[CONF_API_KEY] == "new-key"
    reload_entry.assert_awaited_once_with(setup.entry_id)


async def test_reauth_checks_saved_version_before_accepting_override(
    hass: HomeAssistant, api, setup
) -> None:
    hass.config_entries.async_update_entry(
        setup, options={CONF_CLIENT_VERSION: "2.4.0", CONF_PERSONS: {"2": "person.sam"}}
    )
    await hass.async_block_till_done()
    result = await setup.start_reauth_flow(hass)
    rejected_api = type(api)()
    rejected_api.fail = FlatasticClientRejectedError("version rejected")
    with patch(PATCH, side_effect=[rejected_api, api]) as create_api:
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_API_KEY: "new-key"}
        )
        assert result["step_id"] == "client_version"
        assert setup.data[CONF_API_KEY] != "new-key"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_CLIENT_VERSION: "2.5.0"}
        )
        await hass.async_block_till_done()
    assert result["reason"] == "reauth_successful"
    assert setup.data[CONF_API_KEY] == "new-key"
    assert setup.options == {CONF_CLIENT_VERSION: "2.5.0", CONF_PERSONS: {"2": "person.sam"}}
    assert [call.args[2] for call in create_api.call_args_list] == ["2.4.0", "2.5.0"]


async def test_reauth_wrong_flat(hass: HomeAssistant, api, setup) -> None:
    result = await setup.start_reauth_flow(hass)
    api.wg = {**api.wg, "id": 9999}
    with patch(PATCH, return_value=api):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_API_KEY: "other"}
        )
    assert result["reason"] == "wrong_flat"


async def test_options_flow(hass: HomeAssistant, api, setup) -> None:
    hass.states.async_set("person.sam", "home")
    result = await hass.config_entries.options.async_init(setup.entry_id)
    assert result["step_id"] == "init"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        OPTIONS_INPUT,
    )
    assert result["step_id"] == "persons"
    assert set(result["data_schema"].schema) == {"person_1", "person_2", "person_3"}
    with patch("custom_components.flatastic.FlatasticApi", return_value=api):
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"person_2": "person.sam"}
        )
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup.options == {
        **OPTIONS_INPUT,
        CONF_PERSONS: {"2": "person.sam"},
    }


async def test_options_preserve_person_links_without_roster(
    hass: HomeAssistant, api, entry
) -> None:
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, options={CONF_PERSONS: {"2": "person.sam"}})
    result = await hass.config_entries.options.async_init(entry.entry_id)
    with patch("custom_components.flatastic.FlatasticApi", return_value=api):
        result = await hass.config_entries.options.async_configure(result["flow_id"], OPTIONS_INPUT)
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_PERSONS] == {"2": "person.sam"}
