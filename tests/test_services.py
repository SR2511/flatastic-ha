"""complete_chore and remind_chore, the completion event, and the cooldown."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.flatastic.const import CONF_PERSONS, CONF_REMIND_COOLDOWN, DOMAIN

from .test_init import eid


async def test_remind_by_chore_id_and_target(hass: HomeAssistant, api, setup) -> None:
    await hass.services.async_call(DOMAIN, "remind_chore", {"chore_id": "100"}, blocking=True)
    target = eid(hass, setup, "sensor", "chore_101")
    await hass.services.async_call(DOMAIN, "remind_chore", {"entity_id": target}, blocking=True)
    assert ("remind_chore", "100") in api.calls
    assert ("remind_chore", "101") in api.calls


async def test_remind_cooldown(hass: HomeAssistant, api, setup) -> None:
    await hass.services.async_call(DOMAIN, "remind_chore", {"chore_id": "100"}, blocking=True)
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(DOMAIN, "remind_chore", {"chore_id": "100"}, blocking=True)
    assert err.value.translation_key == "remind_cooldown"
    assert err.value.translation_placeholders["minutes"] == "30"
    assert str(err.value) == "Staubsaugen was reminded recently. Try again in 30 min"
    assert api.calls.count(("remind_chore", "100")) == 1


async def test_remind_cooldown_off(hass: HomeAssistant, api, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, options={CONF_REMIND_COOLDOWN: 0})
    with patch("custom_components.flatastic.FlatasticApi", return_value=api):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    for _ in range(2):
        await hass.services.async_call(DOMAIN, "remind_chore", {"chore_id": "100"}, blocking=True)
    assert api.calls.count(("remind_chore", "100")) == 2


async def test_target_must_be_a_chore(hass: HomeAssistant, setup) -> None:
    user_sensor = eid(hass, setup, "sensor", "user_1")
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            DOMAIN, "remind_chore", {"entity_id": user_sensor}, blocking=True
        )
    assert err.value.translation_key == "not_a_chore"


async def test_unknown_chore(hass: HomeAssistant, setup) -> None:
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(DOMAIN, "remind_chore", {"chore_id": "555"}, blocking=True)
    assert err.value.translation_key == "chore_not_found"


async def test_needs_a_target(hass: HomeAssistant, setup) -> None:
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(DOMAIN, "remind_chore", {}, blocking=True)
    assert err.value.translation_key == "chore_target_required"


async def test_complete_defaults_to_assignee(hass: HomeAssistant, api, setup) -> None:
    await hass.services.async_call(DOMAIN, "complete_chore", {"chore_id": "100"}, blocking=True)
    assert ("complete_chore", "100", "1") in api.calls


@pytest.mark.parametrize("who", ["Sam", "sam", "2"])
async def test_complete_for_someone_else(hass: HomeAssistant, api, setup, who) -> None:
    target = eid(hass, setup, "sensor", "chore_100")
    await hass.services.async_call(
        DOMAIN, "complete_chore", {"entity_id": target, "completed_by": who}, blocking=True
    )
    # completedBy credits Sam (2), and Flatastic controls rotation.
    assert ("complete_chore", "100", "2") in api.calls


async def test_complete_by_flatmate_sensor(hass: HomeAssistant, api, setup) -> None:
    await hass.services.async_call(
        DOMAIN,
        "complete_chore",
        {"chore_id": "100", "completed_by": eid(hass, setup, "sensor", "user_3")},
        blocking=True,
    )
    assert ("complete_chore", "100", "3") in api.calls


async def test_complete_by_person(hass: HomeAssistant, api, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, options={CONF_PERSONS: {"2": "person.sam"}})
    hass.states.async_set("person.sam", "home")
    with patch("custom_components.flatastic.FlatasticApi", return_value=api):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    await hass.services.async_call(
        DOMAIN,
        "complete_chore",
        {"chore_id": "100", "completed_by": "person.sam"},
        blocking=True,
    )
    assert ("complete_chore", "100", "2") in api.calls

    sam = hass.states.get(eid(hass, entry, "sensor", "user_2"))
    assert sam.attributes["person_entity"] == "person.sam"
    assert sam.attributes["home"] is True
    hass.states.async_set("person.sam", "not_home")
    await hass.async_block_till_done()
    assert hass.states.get(sam.entity_id).attributes["home"] is False


async def test_complete_unknown_flatmate(hass: HomeAssistant, api, setup) -> None:
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            DOMAIN,
            "complete_chore",
            {"chore_id": "100", "completed_by": "Nobody"},
            blocking=True,
        )
    assert err.value.translation_key == "unknown_flatmate"
    assert not [c for c in api.calls if c[0] == "complete_chore"]


async def test_confirmed_ha_checkoff_uses_actor_and_checkoff_time(
    hass: HomeAssistant, api, setup
) -> None:
    event_id = eid(hass, setup, "event", "chore_completed")
    sensor_id = eid(hass, setup, "sensor", "chore_101")
    assert hass.states.get(event_id).state == "unknown"

    checked_at = dt_util.utcnow().replace(microsecond=0)
    scheduled_for = api.chores[1]["lastDoneDate"] + api.chores[1]["rotationTime"]

    async def fixed_weekday_checkoff(chore_id, completed_by):
        assert (chore_id, completed_by) == ("101", "2")
        api.chores[1].update(lastDoneDate=scheduled_for, currentUser=3)

    with patch.object(api, "complete_chore", side_effect=fixed_weekday_checkoff):
        await hass.services.async_call(
            DOMAIN, "complete_chore", {"chore_id": "101", "completed_by": "Sam"}, blocking=True
        )
    await hass.async_block_till_done()
    state = hass.states.get(event_id)
    assert state.attributes["event_type"] == "completed"
    assert state.attributes["chore"] == "Bad putzen"
    assert state.attributes["completed_by"] == "Sam"
    assert state.attributes["completed_by_id"] == "2"
    assert state.attributes["points"] == 3
    assert state.attributes["source"] == "home_assistant"
    done_at = dt_util.parse_datetime(state.attributes["done_at"])
    assert checked_at <= done_at <= checked_at + timedelta(seconds=5)
    assert (
        state.attributes["scheduled_for"] == dt_util.utc_from_timestamp(scheduled_for).isoformat()
    )

    sensor = hass.states.get(sensor_id).attributes
    assert sensor["last_done"] == state.attributes["done_at"]
    assert sensor["last_scheduled_occurrence"] == state.attributes["scheduled_for"]
    assert sensor["assigned_person"] == "Stephan"
    assert sensor["assigned_person_id"] == "3"
    due = scheduled_for + api.chores[1]["rotationTime"]
    assert sensor["due_date"] == dt_util.utc_from_timestamp(due).isoformat()

    with patch("custom_components.flatastic.FlatasticApi", return_value=api):
        assert await hass.config_entries.async_reload(setup.entry_id)
        await hass.async_block_till_done()
    assert hass.states.get(sensor_id).attributes["last_done"] == done_at.isoformat()

    # Undo and repeat the same scheduled occurrence in the app without an actor.
    api.chores[1].update(lastDoneDate=scheduled_for - api.chores[1]["rotationTime"], currentUser=2)
    await setup.runtime_data.async_refresh()
    api.chores[1].update(lastDoneDate=scheduled_for, currentUser=3)
    await setup.runtime_data.async_refresh()
    assert hass.states.get(event_id).attributes["completed_by"] is None
    assert hass.states.get(sensor_id).attributes["last_done"] is None


async def test_completion_event_from_app_without_history_has_no_author(
    hass: HomeAssistant, api, setup
) -> None:
    event_id = eid(hass, setup, "event", "chore_completed")
    chore = api.chores[1]  # Bad putzen, Sam
    chore["lastDoneDate"] += 100
    chore["currentUser"] = 3
    await setup.runtime_data.async_refresh()
    await hass.async_block_till_done()
    state = hass.states.get(event_id)
    assert state.attributes["completed_by"] is None
    assert state.attributes["completed_by_id"] is None
    assert state.attributes["source"] == "unknown"
    assert state.attributes["done_at"] is None
    assert (
        state.attributes["scheduled_for"]
        == dt_util.utc_from_timestamp(chore["lastDoneDate"]).isoformat()
    )


async def test_completion_event_from_history(hass: HomeAssistant, api, setup) -> None:
    event_id = eid(hass, setup, "event", "chore_completed")
    chore = api.chores[1]
    chore["lastDoneDate"] += 100
    chore["currentUser"] = 3
    api.history = [{"choreId": 101, "completedBy": 1, "date": chore["lastDoneDate"]}]
    await setup.runtime_data.async_refresh()
    await hass.async_block_till_done()
    state = hass.states.get(event_id)
    assert state.attributes["completed_by"] == "Alex"
    assert state.attributes["source"] == "history"


async def test_history_can_recover_after_auth_error(hass: HomeAssistant, api, setup) -> None:
    from custom_components.flatastic.api import FlatasticAuthError

    api.history_error = FlatasticAuthError("premium")
    for _ in range(2):
        api.chores[1]["lastDoneDate"] += 100
        await setup.runtime_data.async_refresh()
        await hass.async_block_till_done()
    assert api.calls.count(("get_chore_history",)) == 2
    assert setup.runtime_data.last_update_success


async def test_no_event_on_first_poll(hass: HomeAssistant, setup) -> None:
    registry = er.async_get(hass)
    assert hass.states.get(eid(hass, setup, "event", "chore_completed")).state == "unknown"
    assert registry.async_get(eid(hass, setup, "event", "chore_completed"))
