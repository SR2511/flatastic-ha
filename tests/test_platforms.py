"""To-do lists, calendar, notify and diagnostics."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

from homeassistant.components.notify import NotifyEntityFeature
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.diagnostics import (
    get_diagnostics_for_config_entry,
)

from custom_components.flatastic.const import DOMAIN

from .test_init import eid


async def _items(hass: HomeAssistant, entity_id: str) -> list[dict]:
    result = await hass.services.async_call(
        "todo",
        "get_items",
        {"entity_id": entity_id},
        blocking=True,
        return_response=True,
    )
    return result[entity_id]["items"]


async def test_shopping_list(hass: HomeAssistant, api, setup) -> None:
    todo = eid(hass, setup, "todo", "shopping_list")
    assert hass.states.get(todo).state == "1"  # one item not yet bought
    items = await _items(hass, todo)
    milk = next(i for i in items if i["summary"] == "Milch")
    assert milk["description"] == "2"
    bread = next(i for i in items if i["summary"] == "Brot")
    assert "description" not in bread or bread["description"] is None

    await hass.services.async_call(
        "todo", "add_item", {"entity_id": todo, "item": "Eier", "description": "10"}, blocking=True
    )
    assert ("add_shopping_item", "Eier", "10") in api.calls

    await hass.services.async_call(
        "todo",
        "update_item",
        {"entity_id": todo, "item": "Milch", "status": "completed"},
        blocking=True,
    )
    assert ("toggle_shopping_item", "900") in api.calls


async def test_shopping_list_rename_refused(hass: HomeAssistant, api, setup) -> None:
    todo = eid(hass, setup, "todo", "shopping_list")
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            "todo",
            "update_item",
            {"entity_id": todo, "item": "Milch", "rename": "Hafermilch"},
            blocking=True,
        )
    assert not [c for c in api.calls if c[0] == "toggle_shopping_item"]


async def test_clear_bought_items_by_id(hass: HomeAssistant, api, setup) -> None:
    todo = eid(hass, setup, "todo", "shopping_list")
    await hass.services.async_call(
        "todo", "remove_completed_items", {"entity_id": todo}, blocking=True
    )
    assert ("delete_bought_items",) not in api.calls
    assert sorted(call[1] for call in api.calls if call[0] == "delete_shopping_item") == [
        "901",
        "902",
    ]

    await hass.services.async_call(
        "todo", "remove_item", {"entity_id": todo, "item": "Milch"}, blocking=True
    )
    assert ("delete_shopping_item", "900") in api.calls


async def test_flatmate_chore_list(hass: HomeAssistant, api, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    er.async_get(hass).async_get_or_create(
        "todo", DOMAIN, f"{entry.entry_id}_chores_2", config_entry=entry
    )
    with patch("custom_components.flatastic.FlatasticApi", return_value=api):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    todo = eid(hass, entry, "todo", "chores_2")
    items = await _items(hass, todo)
    assert [i["summary"] for i in items] == ["Bad putzen"]
    assert items[0]["due"]
    assert items[0]["description"] == "Sam"

    await hass.services.async_call(
        "todo",
        "update_item",
        {"entity_id": todo, "item": "Bad putzen", "status": "completed"},
        blocking=True,
    )
    # credited to Sam (2), who it was assigned to
    assert ("complete_chore", "101", "2") in api.calls
    event = hass.states.get(eid(hass, entry, "event", "chore_completed"))
    assert event.attributes["completed_by"] == "Sam"


async def test_calendar(hass: HomeAssistant, setup) -> None:
    cal = eid(hass, setup, "calendar", "chore_schedule")
    state = hass.states.get(cal)
    assert state.attributes["message"] == "Bad putzen"

    start = dt_util.now() - timedelta(days=10)
    end = dt_util.now() + timedelta(days=20)
    result = await hass.services.async_call(
        "calendar",
        "get_events",
        {"entity_id": cal, "start_date_time": start, "end_date_time": end},
        blocking=True,
        return_response=True,
    )
    events = result[cal]["events"]
    summaries = [e["summary"] for e in events]
    # Each chore appears only on its next known due date.
    assert summaries.count("Staubsaugen") == 1
    assert summaries.count("Bad putzen") == 1
    assert "Müll rausbringen" not in summaries
    first = next(e for e in events if e["summary"] == "Bad putzen")
    assert "Sam" in first["description"]


async def test_calendar_exclusive_range_bounds(hass: HomeAssistant, api, setup) -> None:
    cal = eid(hass, setup, "calendar", "chore_schedule")
    chore = api.chores[1]
    due = dt_util.as_local(
        dt_util.utc_from_timestamp(chore["lastDoneDate"] + chore["rotationTime"])
    )
    starts = due.replace(hour=0, minute=0, second=0, microsecond=0)
    ends = starts + timedelta(days=1)

    async def summaries(start, end) -> list[str]:
        result = await hass.services.async_call(
            "calendar",
            "get_events",
            {"entity_id": cal, "start_date_time": start, "end_date_time": end},
            blocking=True,
            return_response=True,
        )
        return [event["summary"] for event in result[cal]["events"]]

    assert await summaries(starts - timedelta(days=1), starts) == []
    assert await summaries(ends, ends + timedelta(days=1)) == []
    assert await summaries(starts + timedelta(hours=12), ends) == ["Bad putzen"]


async def test_each_detected_completion_is_published(hass: HomeAssistant, api, setup) -> None:
    event_id = eid(hass, setup, "event", "chore_completed")
    observed = []

    @callback
    def record_change(event) -> None:
        observed.append(event.data["new_state"].attributes)

    unsubscribe = async_track_state_change_event(hass, [event_id], record_change)
    try:
        done_at = int(dt_util.utcnow().timestamp())
        for chore in api.chores[:2]:
            chore["lastDoneDate"] = done_at
        await setup.runtime_data.async_refresh()
        await hass.async_block_till_done()
    finally:
        unsubscribe()

    assert [(attrs["chore"], attrs["event_type"]) for attrs in observed] == [
        ("Staubsaugen", "completed"),
        ("Bad putzen", "completed"),
    ]
    assert all(
        attrs["completed_by"] is None and attrs["completed_by_id"] is None for attrs in observed
    )


async def test_notify_posts_shout(hass: HomeAssistant, api, setup) -> None:
    notify = eid(hass, setup, "notify", "shout")
    assert hass.states.get(notify).attributes["supported_features"] & NotifyEntityFeature.TITLE
    await hass.services.async_call(
        "notify",
        "send_message",
        {"entity_id": notify, "title": "Waschmaschine", "message": "fertig"},
        blocking=True,
    )
    assert ("post_shout", "Waschmaschine: fertig") in api.calls


async def test_diagnostics_redacted(hass: HomeAssistant, hass_client, api, setup) -> None:
    api.chores[0]["private-note"] = "private payload"
    await setup.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    diag = await get_diagnostics_for_config_entry(hass, hass_client, setup)
    text = str(diag)
    for private in (
        "secret-key",
        "j@x.de",
        "AWG Test 1",
        "Alex",
        "Staubsaugen",
        "Milch",
        "Klopapier",
        "private-note",
        "private payload",
    ):
        assert private not in text
    assert diag["data"]["chores"]["count"] == 3
    assert diag["data"]["chores"]["fields"]["title"] == {"types": {"str": 3}, "missing": 0}
    assert diag["data"]["shopping"]["fields"]["amount"]["missing"] == 1
    assert diag["data"]["settlement"]["fields"]["amount"] == {"types": {"float": 1}, "missing": 0}
    assert diag["feeds"]["cashflow"]["healthy"]
