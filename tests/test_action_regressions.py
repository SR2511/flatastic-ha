"""Chore and shopping actions guard the scope of each remote write."""

from __future__ import annotations

import asyncio
from unittest.mock import patch

from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError, Unauthorized
import pytest

from custom_components.flatastic.const import DOMAIN

from .test_init import eid


@pytest.mark.parametrize("target_format", ["entity_id", "chore_id"])
async def test_read_only_user_cannot_remind(
    hass: HomeAssistant, api, setup, target_format, hass_read_only_user
) -> None:
    target = eid(hass, setup, "sensor", "chore_100") if target_format == "entity_id" else "100"
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            DOMAIN,
            "remind_chore",
            {target_format: target},
            blocking=True,
            context=Context(user_id=hass_read_only_user.id),
        )
    assert ("remind_chore", "100") not in api.calls


async def test_simultaneous_reminders_reserve_once(hass: HomeAssistant, api, setup) -> None:
    started = asyncio.Event()
    finish = asyncio.Event()
    original = api.remind_chore

    async def send(chore_id):
        started.set()
        await finish.wait()
        await original(chore_id)

    async def remind():
        await hass.services.async_call(DOMAIN, "remind_chore", {"chore_id": "100"}, blocking=True)

    with patch.object(api, "remind_chore", side_effect=send):
        first = asyncio.create_task(remind())
        await started.wait()
        second = asyncio.create_task(remind())
        await asyncio.sleep(0)
        finish.set()
        outcomes = await asyncio.gather(first, second, return_exceptions=True)

    assert outcomes[0] is None
    assert isinstance(outcomes[1], ServiceValidationError)
    assert outcomes[1].translation_key == "remind_cooldown"
    assert api.calls.count(("remind_chore", "100")) == 1


async def test_repeated_target_is_completed_once(hass: HomeAssistant, api, setup) -> None:
    await hass.services.async_call(
        DOMAIN,
        "complete_chore",
        {"entity_id": eid(hass, setup, "sensor", "chore_100"), "chore_id": "100"},
        blocking=True,
    )
    assert [call for call in api.calls if call[0] == "complete_chore"] == [
        ("complete_chore", "100", "1")
    ]


async def test_changed_assignment_stops_completion(hass: HomeAssistant, api, setup) -> None:
    api.chores[0]["currentUser"] = 2
    with pytest.raises(ServiceValidationError) as error:
        await hass.services.async_call(DOMAIN, "complete_chore", {"chore_id": "100"}, blocking=True)
    assert error.value.translation_key == "chore_changed"
    assert all(call[0] != "complete_chore" for call in api.calls)


async def test_unconfirmed_completion_is_not_sent_again(hass: HomeAssistant, api, setup) -> None:
    async def complete(chore_id, completed_by):
        api.calls.append(("complete_chore", chore_id, completed_by))

    with patch.object(api, "complete_chore", side_effect=complete):
        with pytest.raises(HomeAssistantError) as first:
            await hass.services.async_call(
                DOMAIN, "complete_chore", {"chore_id": "100"}, blocking=True
            )
        assert first.value.translation_key == "complete_failed"
        with pytest.raises(ServiceValidationError) as second:
            await hass.services.async_call(
                DOMAIN, "complete_chore", {"chore_id": "100"}, blocking=True
            )
    assert second.value.translation_key == "completion_already_attempted"
    assert api.calls.count(("complete_chore", "100", "1")) == 1


async def test_poll_during_checkoff_keeps_confirmed_actor(hass: HomeAssistant, api, setup) -> None:
    coordinator = setup.runtime_data
    wrote = asyncio.Event()
    polled = asyncio.Event()
    acknowledge = asyncio.Event()
    original_complete = api.complete_chore
    original_detect = coordinator._detect_completions

    async def complete(chore_id, completed_by):
        await original_complete(chore_id, completed_by)
        wrote.set()
        await acknowledge.wait()

    async def detect(previous, current):
        polled.set()
        return await original_detect(previous, current)

    with (
        patch.object(api, "complete_chore", side_effect=complete),
        patch.object(coordinator, "_detect_completions", side_effect=detect),
    ):
        checkoff = asyncio.create_task(
            hass.services.async_call(DOMAIN, "complete_chore", {"chore_id": "100"}, blocking=True)
        )
        await wrote.wait()
        poll = asyncio.create_task(coordinator.async_refresh())
        try:
            await polled.wait()
            assert not poll.done()
        finally:
            acknowledge.set()
        await asyncio.gather(checkoff, poll)

    event = hass.states.get(eid(hass, setup, "event", "chore_completed"))
    assert event.attributes["completed_by"] == "Alex"
    assert event.attributes["source"] == "home_assistant"


async def test_verified_one_off_checkoff_publishes_event(hass: HomeAssistant, api, setup) -> None:
    api.chores[0]["rotationTime"] = -2
    await setup.runtime_data.async_refresh()

    async def complete(chore_id, completed_by):
        assert (chore_id, completed_by) == ("100", "1")
        api.chores.pop(0)

    with patch.object(api, "complete_chore", side_effect=complete):
        await hass.services.async_call(DOMAIN, "complete_chore", {"chore_id": "100"}, blocking=True)
    event = hass.states.get(eid(hass, setup, "event", "chore_completed"))
    assert event.attributes["completed_by"] == "Alex"
    assert event.attributes["done_at"] is not None
    assert event.attributes["scheduled_for"] is None


async def test_shopping_toggle_observes_live_status(hass: HomeAssistant, api, setup) -> None:
    todo = eid(hass, setup, "todo", "shopping_list")
    api.shopping[0]["bought"] = 1
    await hass.services.async_call(
        "todo",
        "update_item",
        {"entity_id": todo, "item": "Milch", "status": "completed"},
        blocking=True,
    )
    assert api.shopping[0]["bought"] == 1
    assert ("toggle_shopping_item", "900") not in api.calls


async def test_clear_completed_preserves_newly_bought_item(hass: HomeAssistant, api, setup) -> None:
    todo = eid(hass, setup, "todo", "shopping_list")
    api.shopping[0]["bought"] = 1
    await hass.services.async_call(
        "todo", "remove_completed_items", {"entity_id": todo}, blocking=True
    )
    assert [item["id"] for item in api.shopping] == [900]


async def test_unconfirmed_completion_can_be_retried_after_block(
    hass: HomeAssistant, api, setup
) -> None:
    async def complete(chore_id, completed_by):
        api.calls.append(("complete_chore", chore_id, completed_by))

    from custom_components.flatastic import services

    now = [1000.0]
    with (
        patch.object(api, "complete_chore", side_effect=complete),
        patch.object(services, "monotonic", side_effect=lambda: now[0]),
    ):
        with pytest.raises(HomeAssistantError):
            await hass.services.async_call(
                DOMAIN, "complete_chore", {"chore_id": "100"}, blocking=True
            )
        now[0] += services.COMPLETION_RETRY_BLOCK + 1
        with pytest.raises(HomeAssistantError) as retry:
            await hass.services.async_call(
                DOMAIN, "complete_chore", {"chore_id": "100"}, blocking=True
            )
    assert retry.value.translation_key == "complete_failed"
    assert api.calls.count(("complete_chore", "100", "1")) == 2
