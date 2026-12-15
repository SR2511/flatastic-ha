"""Setup and entities."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.flatastic.api import (
    FlatasticAuthError,
    FlatasticClientRejectedError,
    FlatasticError,
)
from custom_components.flatastic.const import DOMAIN


def eid(hass: HomeAssistant, entry: MockConfigEntry, platform: str, suffix: str) -> str:
    """Entity id for a unique id suffix."""
    entity_id = er.async_get(hass).async_get_entity_id(
        platform, DOMAIN, f"{entry.entry_id}_{suffix}"
    )
    assert entity_id, f"{platform} {suffix} not registered"
    return entity_id


async def test_chore_sensors(hass: HomeAssistant, setup) -> None:
    entry = setup
    state = hass.states.get(eid(hass, entry, "sensor", "chore_100"))
    assert state.state == "overdue"
    assert state.attributes["chore_id"] == "100"
    assert "next_person" not in state.attributes
    assert state.attributes["points"] == 2
    assert state.attributes["title"] == "Staubsaugen"
    assert hass.states.get(eid(hass, entry, "sensor", "chore_101")).state == "upcoming"
    assert hass.states.get(eid(hass, entry, "sensor", "chore_102")).state == "if_needed"


async def test_chore_without_known_due_is_unscheduled(hass: HomeAssistant, api, setup) -> None:
    api.chores[1].pop("lastDoneDate")
    await setup.runtime_data.async_refresh()
    await hass.async_block_till_done()

    state = hass.states.get(eid(hass, setup, "sensor", "chore_101"))
    assert state.state == "unscheduled"
    assert state.attributes["due_date"] is None
    assert state.attributes["last_done"] is None


async def test_partial_chore_feed_keeps_items_readable(hass: HomeAssistant, api, setup) -> None:
    api.chores[0]["points"] = "invalid"
    api.chores[1]["title"] = "Updated chore"
    await setup.runtime_data.async_refresh()
    await hass.async_block_till_done()

    retained = hass.states.get(eid(hass, setup, "sensor", "chore_100"))
    assert retained.state == "overdue"
    assert retained.attributes["points"] == 2
    assert retained.attributes["partial_data"] is True
    updated = hass.states.get(eid(hass, setup, "sensor", "chore_101"))
    assert updated.attributes["title"] == "Updated chore"
    assert updated.attributes["partial_data"] is True
    flatmate = hass.states.get(eid(hass, setup, "sensor", "user_1"))
    assert flatmate.state == "1"
    assert flatmate.attributes["partial_data"] is True
    calendar = hass.states.get(eid(hass, setup, "calendar", "chore_schedule"))
    assert calendar.attributes["message"] == "Updated chore"
    assert calendar.attributes["partial_data"] is True


async def test_flatmate_sensors(hass: HomeAssistant, setup) -> None:
    entry = setup
    alex = hass.states.get(eid(hass, entry, "sensor", "user_1"))
    assert alex.state == "1"
    assert alex.attributes["user_id"] == "1"
    assert alex.attributes["assigned_chores"] == ["Staubsaugen"]
    assert alex.attributes["person_entity"] is None
    assert not {"balance", "currency", "recent_cashflow"} & alex.attributes.keys()

    points = hass.states.get(eid(hass, entry, "sensor", "points_2"))
    assert points.state == "55"
    assert points.attributes["state_class"] == "measurement"
    # The dashboard finds flatmates by the user_id attribute: new sensors must not carry it.
    assert "user_id" not in points.attributes


async def test_live_chore_points_feed_updates_both_sensors(hass: HomeAssistant, api, setup) -> None:
    api.wg["flatmates"][2].pop("chorePoints")
    api.chore_scores = [{"id": "3", "points": "71.5"}]
    await setup.runtime_data.async_refresh()

    points = hass.states.get(eid(hass, setup, "sensor", "points_3"))
    flatmate = hass.states.get(eid(hass, setup, "sensor", "user_3"))
    assert float(points.state) == 71.5
    assert flatmate.attributes["chore_points"] == 71.5

    api.chore_scores[0]["points"] = 0
    await setup.runtime_data.async_refresh()
    assert float(hass.states.get(points.entity_id).state) == 0


async def test_failed_chore_scores_keep_the_last_value(hass: HomeAssistant, api, setup) -> None:
    api.wg["flatmates"][2].pop("chorePoints")
    api.chore_scores = [{"id": "3", "points": 72}]
    await setup.runtime_data.async_refresh()

    with patch.object(api, "get_chore_scores", side_effect=FlatasticError("Scores unavailable")):
        await setup.runtime_data.async_refresh()

    assert hass.states.get(eid(hass, setup, "sensor", "points_3")).state == "72"
    assert setup.runtime_data.last_update_success
    assert not setup.runtime_data.data.feed_healthy("chore_scores")


async def test_money_entities_disabled_by_default(hass: HomeAssistant, setup) -> None:
    entry = setup
    registry = er.async_get(hass)
    for suffix in ("balance_1", "balance_2", "balance_3", "settlement"):
        entity = registry.async_get(eid(hass, entry, "sensor", suffix))
        assert entity.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    chores = registry.async_get(eid(hass, entry, "todo", "chores_1"))
    assert chores.disabled_by is er.RegistryEntryDisabler.INTEGRATION


async def test_balance_and_settlement_when_enabled(
    hass: HomeAssistant, api, entry: MockConfigEntry
) -> None:
    registry = er.async_get(hass)
    entry.add_to_hass(hass)
    for suffix in ("balance_1", "balance_2", "balance_3", "settlement"):
        registry.async_get_or_create(
            "sensor", DOMAIN, f"{entry.entry_id}_{suffix}", config_entry=entry
        )
    with patch("custom_components.flatastic.FlatasticApi", return_value=api):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)

    balance = hass.states.get(eid(hass, entry, "sensor", "balance_1"))
    assert balance.state == "-12.5"
    assert balance.attributes["unit_of_measurement"] == "EUR"
    paid = hass.states.get(eid(hass, entry, "sensor", "balance_2"))
    assert paid.attributes["recent_cashflow"] == ["Klopapier: 5.0 €"]
    missing = hass.states.get(eid(hass, entry, "sensor", "balance_3"))
    assert missing.state == STATE_UNKNOWN
    settlement = hass.states.get(eid(hass, entry, "sensor", "settlement"))
    assert settlement.state == "1"
    assert settlement.attributes["transfers"] == [
        {"from": "Alex", "to": "Sam", "amount": 12.5, "currency": "€"}
    ]


async def test_failed_finance_feeds_are_unavailable(
    hass: HomeAssistant, api, entry: MockConfigEntry, freezer
) -> None:
    registry = er.async_get(hass)
    entry.add_to_hass(hass)
    for suffix in ("balance_2", "settlement"):
        registry.async_get_or_create(
            "sensor", DOMAIN, f"{entry.entry_id}_{suffix}", config_entry=entry
        )
    with patch("custom_components.flatastic.FlatasticApi", return_value=api):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)

    freezer.tick(timedelta(minutes=31))
    with (
        patch.object(api, "get_cashflow", side_effect=FlatasticError("cashflow failed")),
        patch.object(api, "get_settlement", side_effect=FlatasticError("settlement failed")),
    ):
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)

    balance = hass.states.get(eid(hass, entry, "sensor", "balance_2"))
    assert balance.state == "12.5"
    assert "recent_cashflow" not in balance.attributes
    settlement = hass.states.get(eid(hass, entry, "sensor", "settlement"))
    assert settlement.state == STATE_UNAVAILABLE
    assert "transfers" not in settlement.attributes

    freezer.tick(timedelta(minutes=31))
    with patch.object(api, "get_cashflow_statistics", side_effect=FlatasticError("stats failed")):
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)

    balance = hass.states.get(eid(hass, entry, "sensor", "balance_2"))
    assert balance.state == STATE_UNAVAILABLE
    assert "recent_cashflow" not in balance.attributes


async def test_unload(hass: HomeAssistant, setup) -> None:
    assert await hass.config_entries.async_unload(setup.entry_id)
    assert setup.state is ConfigEntryState.NOT_LOADED


async def test_auth_error_starts_reauth(hass: HomeAssistant, api, entry) -> None:
    api.fail = FlatasticAuthError("401")
    entry.add_to_hass(hass)
    with patch("custom_components.flatastic.FlatasticApi", return_value=api):
        assert not await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert flows and flows[0]["context"]["source"] == SOURCE_REAUTH


async def test_client_rejected_raises_repair(hass: HomeAssistant, api, setup) -> None:
    issues = ir.async_get(hass)
    issue_id = f"client_rejected_{setup.entry_id}"

    api.fail = FlatasticClientRejectedError("HTTP 400: please update your app version")
    coordinator = setup.runtime_data
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert issues.async_get_issue(DOMAIN, issue_id) is not None
    assert not coordinator.last_update_success

    api.fail = None
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert issues.async_get_issue(DOMAIN, issue_id) is None
