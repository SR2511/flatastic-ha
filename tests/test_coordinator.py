"""Independent feed updates and completion attribution."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from unittest.mock import patch

from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.flatastic.api import FlatasticConnectionError
from custom_components.flatastic.const import CONF_CASH_INTERVAL, CONF_SCAN_INTERVAL


async def test_malformed_chore_retains_identifiable_record(hass, api, setup) -> None:
    coordinator = setup.runtime_data
    original = coordinator.data.chore("100")
    api.chores[0]["lastDoneDate"] = "invalid"
    api.chores[1]["title"] = "A new title"
    api.chores.append(None)
    api.shopping.clear()

    await coordinator.async_refresh()

    assert coordinator.data.chore("100") == original
    assert coordinator.data.chore("101")["title"] == "A new title"
    assert not coordinator.data.feed_status["chores"].healthy
    assert coordinator.data.feed_status["chores"].last_success is not None
    assert coordinator.data.feed_status["shopping"].healthy
    assert coordinator.data.shopping == []


async def test_invalid_top_level_keeps_last_shopping_list(api, setup) -> None:
    coordinator = setup.runtime_data
    original = coordinator.data.shopping
    api.shopping = {"error": "private"}

    await coordinator.async_refresh()

    assert coordinator.last_update_success
    assert coordinator.data.shopping == original
    assert not coordinator.data.feed_status["shopping"].healthy


async def test_one_off_chore_is_valid_without_a_recurring_schedule(api, setup) -> None:
    coordinator = setup.runtime_data
    api.chores[0]["rotationTime"] = -2
    api.chores[0]["lastDoneDate"] = 0

    await coordinator.async_refresh()

    assert coordinator.data.feed_healthy("chores")
    assert coordinator.data.chore("100")["rotationTime"] == -2


async def test_public_web_settlement_shape_is_normalized(hass, api, entry) -> None:
    api.settlement = [{"transaction_from": "1", "transaction_to": 2, "amount": "12.50"}]
    entry.add_to_hass(hass)
    with patch("custom_components.flatastic.FlatasticApi", return_value=api):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)

    data = entry.runtime_data.data
    assert data.finance_available("settlement")
    assert data.settlement == [{"id": None, "from": "1", "to": "2", "amount": 12.5}]


async def test_expense_creator_is_not_assumed_the_payer(hass, api, entry) -> None:
    api.cashflow = [{"id": 12, "creatorId": 2, "name": "Receipt", "totalSum": "12.5", "date": 100}]
    entry.add_to_hass(hass)
    with patch("custom_components.flatastic.FlatasticApi", return_value=api):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)

    data = entry.runtime_data.data
    assert data.finance_available("cashflow")
    assert data.cashflow[0]["paidBy"] is None


async def test_changed_flat_never_publishes_other_flats_records(api, setup) -> None:
    coordinator = setup.runtime_data
    original = coordinator.data.chores
    api.wg["id"] = 9911
    api.chores.clear()

    await coordinator.async_refresh()

    assert not coordinator.last_update_success
    assert coordinator.data.chores == original


async def test_core_publishes_while_finance_is_in_flight(hass, api, setup, freezer) -> None:
    coordinator = setup.runtime_data
    await hass.async_block_till_done(wait_background_tasks=True)
    assert coordinator.data.balance("1") == -12.5
    freezer.tick(timedelta(minutes=31))
    started, release, published = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def blocked_statistics():
        started.set()
        await release.wait()
        raise FlatasticConnectionError("offline")

    updated_title = "Updated while finance is busy"
    api.chores[0]["title"] = updated_title

    def observe_core_update():
        if coordinator.data.chore("100")["title"] == updated_title:
            published.set()

    unsubscribe = coordinator.async_add_listener(observe_core_update)
    with patch.object(api, "get_cashflow_statistics", side_effect=blocked_statistics):
        try:
            async_fire_time_changed(hass)
            await asyncio.wait_for(started.wait(), timeout=5)
            await asyncio.wait_for(published.wait(), timeout=5)
            assert coordinator.data.balance("1") == -12.5
        finally:
            release.set()
            unsubscribe()
        await hass.async_block_till_done(wait_background_tasks=True)

    assert coordinator.data.finance_available("cashflow")
    assert not coordinator.data.finance_available("statistics")
    assert coordinator.data.feed_status["statistics"].last_success is not None
    assert coordinator.data.balance("1") is None


async def test_finance_refreshes_between_regular_polls(hass, api, entry, freezer) -> None:
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry, options={CONF_SCAN_INTERVAL: 60, CONF_CASH_INTERVAL: 5}
    )
    with patch("custom_components.flatastic.FlatasticApi", return_value=api):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
    freezer.tick(timedelta(minutes=6))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert api.calls.count(("get_wg",)) == 1
    assert api.calls.count(("get_cashflow",)) == 2


async def test_completion_requires_attribution_after_previous_timestamp(api, setup) -> None:
    coordinator = setup.runtime_data
    old = api.chores[0]["lastDoneDate"]
    api.chores[0]["lastDoneDate"] = old + 15
    api.chores[0]["currentUser"] = 2
    api.history = [
        {"choreId": 100, "completedBy": 3, "date": old},
        {"choreId": 100, "currentUser": 3, "date": old + 15},
        {"title": api.chores[0]["title"], "userId": 3, "completedAt": old + 15},
    ]
    await coordinator.async_refresh()

    (done,) = coordinator.data.completions
    assert done.user_id is None
    assert done.source == "unknown"

    api.chores[0]["lastDoneDate"] = old + 35
    api.history.append({"choreId": 100, "userId": 3, "completedAt": old + 35})
    await coordinator.async_refresh()

    (done,) = coordinator.data.completions
    assert done.user_id == "3"
    assert done.source == "history"
