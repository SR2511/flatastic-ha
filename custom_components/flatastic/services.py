"""Actions: complete and remind chores.

Both actions take the chore sensor as target (``entity_id``). The raw
Flatastic ``chore_id`` is still accepted so existing dashboards keep working.
"""

from __future__ import annotations

from asyncio import get_running_loop
import math
from time import monotonic, time
from typing import TYPE_CHECKING, NamedTuple

from homeassistant.auth.permissions.const import POLICY_CONTROL
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceValidationError,
    Unauthorized,
    UnknownUser,
)
from homeassistant.helpers import config_validation as cv, entity_registry as er

from ._compat import vol
from .api import FlatasticConnectionError, FlatasticError, FlatasticWriteAmbiguousError
from .const import (
    ATTR_CHORE_ID,
    ATTR_COMPLETED_BY,
    CONF_PERSONS,
    CONF_REMIND_COOLDOWN,
    DEFAULT_REMIND_COOLDOWN,
    DOMAIN,
    ROTATION_ONCE,
    SERVICE_COMPLETE_CHORE,
    SERVICE_REMIND_CHORE,
)
from .models import normalize_feed
from .mutations import ChoreState, ConfirmedCheckoff, mutation_state

# After an unconfirmed write, block a second write for the same chore state for this long.
COMPLETION_RETRY_BLOCK = 120  # seconds

if TYPE_CHECKING:
    from .coordinator import FlatasticCoordinator

_TARGET = {
    vol.Optional(ATTR_ENTITY_ID): cv.entity_ids,
    vol.Optional(ATTR_CHORE_ID): vol.Coerce(str),
}

COMPLETE_CHORE_SCHEMA = vol.Schema({**_TARGET, vol.Optional(ATTR_COMPLETED_BY): cv.string})
REMIND_CHORE_SCHEMA = vol.Schema(_TARGET)


class ChoreTarget(NamedTuple):
    coordinator: FlatasticCoordinator
    chore_id: str
    entity_id: str


class CompletionRequest(NamedTuple):
    chore_id: str
    expected: ChoreState
    previous_done_at: int
    completed_by: str


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the integration's actions (once, not per config entry)."""

    async def _complete(call: ServiceCall) -> None:
        targets = _resolve_chores(hass, call)
        await _authorize_targets(hass, call, targets)
        who = call.data.get(ATTR_COMPLETED_BY)
        requests = [
            (target.coordinator, _prepare_completion(target.coordinator, target.chore_id, who))
            for target in targets
        ]
        for coordinator, request in requests:
            await _async_write_completion(coordinator, request)

    async def _remind(call: ServiceCall) -> None:
        targets = _resolve_chores(hass, call)
        await _authorize_targets(hass, call, targets)
        for coordinator, chore_id, _ in targets:
            await async_remind_chore(coordinator, chore_id)

    hass.services.async_register(
        DOMAIN, SERVICE_COMPLETE_CHORE, _complete, schema=COMPLETE_CHORE_SCHEMA
    )
    hass.services.async_register(DOMAIN, SERVICE_REMIND_CHORE, _remind, schema=REMIND_CHORE_SCHEMA)


def _loaded_coordinators(hass: HomeAssistant) -> list[FlatasticCoordinator]:
    coordinators = [
        entry.runtime_data
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.state is ConfigEntryState.LOADED
    ]
    if not coordinators:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_loaded")
    return coordinators


def _resolve_chores(hass: HomeAssistant, call: ServiceCall) -> list[ChoreTarget]:
    """Resolve each target to an available, registered Flatastic chore."""
    coordinators = _loaded_coordinators(hass)
    by_entry = {c.config_entry.entry_id: c for c in coordinators}
    registry = er.async_get(hass)

    entity_ids = list(call.data.get(ATTR_ENTITY_ID, []))
    if (chore_id := call.data.get(ATTR_CHORE_ID)) is not None:
        owners = [c for c in coordinators if c.data.chore(chore_id) is not None]
        if len(owners) > 1:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="ambiguous_chore",
                translation_placeholders={"chore": chore_id},
            )
        if not owners:
            raise _chore_not_found(chore_id)
        owner = owners[0]
        unique_id = f"{owner.config_entry.entry_id}_chore_{chore_id}"
        if (entity_id := registry.async_get_entity_id("sensor", DOMAIN, unique_id)) is None:
            raise _chore_not_found(chore_id)
        entity_ids.append(entity_id)

    result: list[ChoreTarget] = []
    for entity_id in dict.fromkeys(entity_ids):
        entity = registry.async_get(entity_id)
        coordinator = by_entry.get(entity.config_entry_id) if entity else None
        prefix = f"{coordinator.config_entry.entry_id}_chore_" if coordinator else ""
        if (
            entity is None
            or entity.domain != "sensor"
            or entity.platform != DOMAIN
            or coordinator is None
            or entity.disabled_by is not None
            or not entity.unique_id.startswith(prefix)
        ):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="not_a_chore",
                translation_placeholders={"entity_id": entity_id},
            )
        chore_id = entity.unique_id.removeprefix(prefix)
        if coordinator.data.chore(chore_id) is None:
            raise _chore_not_found(chore_id)
        if not coordinator.last_update_success or not coordinator.data.feed_readable("wg"):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="flat_unavailable"
            )
        result.append(ChoreTarget(coordinator, chore_id, entity.entity_id))
    if not result:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="chore_target_required"
        )
    return result


async def _authorize_targets(
    hass: HomeAssistant, call: ServiceCall, targets: list[ChoreTarget]
) -> None:
    if call.context.user_id is None:
        return
    user = await hass.auth.async_get_user(call.context.user_id)
    if user is None:
        raise UnknownUser(context=call.context, permission=POLICY_CONTROL)
    for target in targets:
        if not user.permissions.check_entity(target.entity_id, POLICY_CONTROL):
            raise Unauthorized(
                context=call.context, entity_id=target.entity_id, permission=POLICY_CONTROL
            )


def _resolve_flatmate(coordinator: FlatasticCoordinator, value: str) -> dict | None:
    """Accept a Flatastic user id, a first name, a flatmate sensor or a mapped person."""
    data = coordinator.data
    hass = coordinator.hass
    value = value.strip()
    if user := data.user(value):
        return user
    if value.startswith("sensor."):
        entity = er.async_get(hass).async_get(value)
        prefix = f"{coordinator.config_entry.entry_id}_user_"
        if (
            entity
            and entity.platform == DOMAIN
            and entity.config_entry_id == coordinator.config_entry.entry_id
            and entity.unique_id.startswith(prefix)
        ):
            return data.user(entity.unique_id.removeprefix(prefix))
        return None
    if value.startswith("person."):
        persons: dict[str, str] = coordinator.config_entry.options.get(CONF_PERSONS, {})
        matches = [
            user for uid, pid in persons.items() if pid == value and (user := data.user(uid))
        ]
    else:
        matches = [
            user
            for user in data.users
            if str(user.get("firstName", "")).casefold() == value.casefold()
        ]
    if len(matches) > 1:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="ambiguous_flatmate",
            translation_placeholders={"flatmate": value},
        )
    return matches[0] if matches else None


def _chore_not_found(chore_id: str) -> ServiceValidationError:
    return ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key="chore_not_found",
        translation_placeholders={"chore": chore_id},
    )


def _chore_state(chore: dict) -> ChoreState:
    assigned = chore.get("currentUser")
    done_at = chore.get("lastDoneDate")
    return (
        str(assigned) if assigned is not None else None,
        int(done_at) if done_at is not None else None,
    )


async def _live_chore(coordinator: FlatasticCoordinator, chore_id: str) -> dict | None:
    rows, healthy = normalize_feed("chores", await coordinator.api.get_chores())
    chore = next((row for row in rows if row["id"] == chore_id), None)
    if chore is None and not healthy:
        raise FlatasticConnectionError("The latest chore response is incomplete")
    return chore


def _prepare_completion(
    coordinator: FlatasticCoordinator, chore_id: str, completed_by: str | None
) -> CompletionRequest:
    chore = coordinator.data.chore(chore_id)
    if chore is None:
        raise _chore_not_found(chore_id)
    if not coordinator.last_update_success or not coordinator.data.feed_readable("wg"):
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="flat_unavailable")
    expected = _chore_state(chore)
    assigned, last_done = expected
    if last_done is None:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="chore_changed")
    if completed_by:
        user = _resolve_flatmate(coordinator, completed_by)
    else:
        user = coordinator.data.user(assigned)
    if user is None:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="unknown_flatmate",
            translation_placeholders={"flatmate": str(completed_by or assigned)},
        )
    return CompletionRequest(chore_id, expected, last_done, str(user["id"]))


async def async_complete_chore(
    coordinator: FlatasticCoordinator, chore_id: str, completed_by: str | None
) -> None:
    """Mark a chore done, credited to ``completed_by`` (default: the assignee)."""
    await _async_write_completion(
        coordinator, _prepare_completion(coordinator, chore_id, completed_by)
    )


async def _async_write_completion(
    coordinator: FlatasticCoordinator, request: CompletionRequest
) -> None:
    chore_id, expected, last_done, who = request
    mutation = mutation_state(coordinator).chores[chore_id]
    async with mutation.lock:
        checkoff = None
        try:
            live = await _live_chore(coordinator, chore_id)
            if live is None or _chore_state(live) != expected:
                await coordinator.async_request_refresh()
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="chore_changed"
                )
            if (
                mutation.last_completion == expected
                and monotonic() - mutation.last_completion_at < COMPLETION_RETRY_BLOCK
            ):
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="completion_already_attempted"
                )
            mutation.last_completion = expected
            mutation.last_completion_at = monotonic()
            checkoff = mutation.checkoff = get_running_loop().create_future()
            checked_at = int(time())
            try:
                await coordinator.api.complete_chore(chore_id, who)
            except FlatasticError as err:
                if not isinstance(err, FlatasticWriteAmbiguousError):
                    mutation.last_completion = None
                raise
            try:
                updated = await _live_chore(coordinator, chore_id)
            except FlatasticError as err:
                raise FlatasticWriteAmbiguousError from err
            if updated is None and live.get("rotationTime") == ROTATION_ONCE:
                # The web client removes one-off chores after completion.
                checkoff.set_result(ConfirmedCheckoff(last_done, None, who, checked_at))
                return
            new_marker = updated["lastDoneDate"] if updated is not None else None
            if new_marker is None or new_marker <= last_done:
                raise FlatasticWriteAmbiguousError
            checkoff.set_result(ConfirmedCheckoff(last_done, new_marker, who, checked_at))
        except FlatasticError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="complete_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        finally:
            if checkoff is not None:
                if not checkoff.done():
                    checkoff.set_result(None)
                if mutation.last_completion == expected:
                    await coordinator.async_request_refresh()


async def async_remind_chore(coordinator: FlatasticCoordinator, chore_id: str) -> None:
    """Trigger Flatastic's reminder push to the assignee, with a cooldown."""
    chore = coordinator.data.chore(chore_id)
    if chore is None:
        raise _chore_not_found(chore_id)
    if not coordinator.data.feed_healthy("chores"):
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="flat_unavailable")
    cooldown = 60 * int(
        coordinator.config_entry.options.get(CONF_REMIND_COOLDOWN, DEFAULT_REMIND_COOLDOWN)
    )
    mutation = mutation_state(coordinator).chores[chore_id]
    async with mutation.lock:
        now = monotonic()
        previous = mutation.last_reminder
        if cooldown and previous is not None and (remaining := cooldown - (now - previous)) > 0:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="remind_cooldown",
                translation_placeholders={
                    "chore": str(chore.get("title") or chore_id),
                    "minutes": str(math.ceil(remaining / 60)),
                },
            )
        mutation.last_reminder = now
        try:
            await coordinator.api.remind_chore(chore_id)
        except FlatasticError as err:
            if not isinstance(err, FlatasticWriteAmbiguousError):
                mutation.last_reminder = previous
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="remind_failed",
                translation_placeholders={"error": str(err)},
            ) from err
