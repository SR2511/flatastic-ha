"""Data update coordinator for Flatastic."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import FlatasticApi, FlatasticAuthError, FlatasticClientRejectedError, FlatasticError
from .const import (
    CONF_CLIENT_VERSION,
    DEFAULT_CLIENT_VERSION,
    DOMAIN,
    ISSUE_CLIENT_REJECTED,
    ROTATION_ONCE,
    SOURCE_HISTORY,
    SOURCE_HOME_ASSISTANT,
    SOURCE_UNKNOWN,
    cash_interval,
    scan_interval,
)
from .models import MAX_TIMESTAMP, Record, normalize_feed, normalize_id, normalize_int
from .mutations import mutation_state

_LOGGER = logging.getLogger(__name__)

_CORE_FEEDS = ("wg", "chores", "shopping")
_FINANCE_FEEDS = ("cashflow", "statistics", "settlement")
_FEEDS = (*_CORE_FEEDS, "chore_scores", *_FINANCE_FEEDS, "history")


def chore_due_timestamp(chore: Record) -> int | None:
    """Return a due time when the schedule and last completion are known."""
    rotation = normalize_int(chore.get("rotationTime"))
    last_done = normalize_int(chore.get("lastDoneDate"))
    if rotation is None or last_done is None or min(rotation, last_done) <= 0:
        return None
    due = last_done + rotation
    return due if due <= MAX_TIMESTAMP else None


@dataclass(frozen=True, slots=True)
class Completion:
    """A chore that was done since the previous poll."""

    chore_id: str
    title: str
    user_id: str | None
    points: int | None
    done_at: int | None
    scheduled_for: int | None
    source: str


@dataclass(frozen=True, slots=True)
class FeedStatus:
    """Health and most recent fully successful response for one endpoint."""

    healthy: bool = False
    last_success: datetime | None = None
    partial: bool = False


@dataclass(slots=True)
class FlatasticData:
    """Snapshot of the normalized records polled from Flatastic."""

    wg: Record = field(default_factory=dict)
    chores: list[Record] = field(default_factory=list)
    chore_scores: list[Record] = field(default_factory=list)
    shopping: list[Record] = field(default_factory=list)
    cashflow: list[Record] = field(default_factory=list)
    statistics: list[Record] = field(default_factory=list)
    settlement: list[Record] = field(default_factory=list)
    cash_updated: datetime | None = None
    completions: list[Completion] = field(default_factory=list)
    completion_times: dict[str, dict[str, int]] = field(default_factory=dict)
    feed_status: dict[str, FeedStatus] = field(
        default_factory=lambda: dict.fromkeys(_FEEDS, FeedStatus())
    )

    def feed_healthy(self, name: str) -> bool:
        return self.feed_status[name].healthy

    def feed_is_partial(self, name: str) -> bool:
        return self.feed_status[name].partial

    def feed_readable(self, name: str) -> bool:
        status = self.feed_status[name]
        return status.healthy or status.partial

    def finance_available(self, name: str) -> bool:
        return name in _FINANCE_FEEDS and self.feed_healthy(name)

    @property
    def users(self) -> list[Record]:
        return self.wg.get("flatmates", [])

    @property
    def currency(self) -> str:
        return self.wg.get("currency") or "€"

    def user(self, user_id: str | int | None) -> Record | None:
        if user_id is None:
            return None
        return next((u for u in self.users if str(u.get("id")) == str(user_id)), None)

    def user_name(self, user_id: str | int | None) -> str | None:
        user = self.user(user_id)
        return user.get("firstName") if user else None

    def chore_points(self, user_id: str) -> int | float | None:
        for score in self.chore_scores:
            if score["id"] == user_id:
                return score["points"]
        user = self.user(user_id)
        return user.get("chorePoints") if user is not None else None

    def chore(self, chore_id: str | int | None) -> Record | None:
        if chore_id is None:
            return None
        return next((c for c in self.chores if str(c.get("id")) == str(chore_id)), None)

    def chore_completed_at(self, chore: Record) -> int | None:
        recorded = self.completion_times.get(chore["id"])
        if recorded is not None and recorded["marker"] == chore["lastDoneDate"]:
            return recorded["done_at"]
        return None

    def balance(self, user_id: str) -> float | None:
        if self.finance_available("statistics"):
            for entry in self.statistics:
                if entry["id"] == str(user_id):
                    return round(entry["balance"], 2)
        return None


class FlatasticCoordinator(DataUpdateCoordinator[FlatasticData]):
    """Poll chore, shopping, and finance feeds for one flat."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, api: FlatasticApi) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=scan_interval(entry.options),
        )
        self.api = api
        self._cash_interval: timedelta = cash_interval(entry.options)
        self._finance_tasks: dict[str, asyncio.Task[None]] = {}
        self._stop_finance_timer: Callable[[], None] | None = None
        self._completion_store = Store[dict[str, dict[str, int]]](
            hass, 1, f"{DOMAIN}.{entry.entry_id}.chore_completion_times", private=True
        )
        self._completion_times: dict[str, dict[str, int]] = {}
        entry.async_on_unload(self._stop_finance_updates)

    async def _async_setup(self) -> None:
        self._completion_times = await self._completion_store.async_load() or {}

    async def _async_update_data(self) -> FlatasticData:
        previous = self.data or FlatasticData()
        results = await asyncio.gather(
            self.api.get_wg(),
            self.api.get_chores(),
            self.api.get_shopping_list(),
            self.api.get_chore_scores(),
            return_exceptions=True,
        )
        for result in results:
            if isinstance(result, BaseException) and not isinstance(result, FlatasticError):
                raise result

        wg, raw_chores, raw_shopping, raw_scores = results
        if any(
            isinstance(result, FlatasticClientRejectedError)
            for result in (wg, raw_chores, raw_shopping)
        ):
            self._raise_client_issue()

        expected_id = previous.wg.get("id") or self.config_entry.unique_id
        wg_id = normalize_id(wg.get("id")) if isinstance(wg, dict) else None
        if isinstance(wg, FlatasticAuthError):
            self._stop_finance_updates()
            self._invalidate_feeds(_FEEDS)
            raise ConfigEntryAuthFailed(str(wg)) from wg
        if wg_id is not None and expected_id is not None and wg_id != expected_id:
            self._stop_finance_updates()
            self._invalidate_feeds(_FEEDS)
            raise UpdateFailed("Flatastic returned a different flat")
        if wg_id is None and not previous.wg:
            raise UpdateFailed("Flatastic did not return valid flat data")
        if wg_id is None and not any(
            isinstance(response, list) for response in (raw_chores, raw_shopping)
        ):
            self._invalidate_feeds(_CORE_FEEDS)
            raise UpdateFailed("Flatastic core feeds are unavailable")

        data = replace(previous, completions=[], feed_status=previous.feed_status.copy())
        wg_healthy = False
        if isinstance(wg, dict) and wg_id is not None:
            users, wg_healthy = normalize_feed("flatmates", wg.get("flatmates"), previous.users)
            data.wg = {
                "id": wg_id,
                "name": _metadata(wg, previous.wg, "name"),
                "currency": _metadata(wg, previous.wg, "currency"),
                "flatmates": users,
            }
        self._record_health(
            data,
            "wg",
            wg_healthy,
            partial=isinstance(wg, dict) and isinstance(wg.get("flatmates"), list),
        )

        for name, result in (
            ("chores", raw_chores),
            ("shopping", raw_shopping),
            ("chore_scores", raw_scores),
        ):
            rows, healthy = normalize_feed(name, result, getattr(previous, name))
            setattr(data, name, rows)
            self._record_health(data, name, healthy, partial=isinstance(result, list))

        if all(data.feed_healthy(name) for name in _CORE_FEEDS):
            ir.async_delete_issue(self.hass, DOMAIN, self._issue_id)

        data.completions = await self._detect_completions(previous, data)
        await self._update_completion_times(data)
        self._copy_finance(data)
        if wg_id is not None and self._stop_finance_timer is None:
            self._stop_finance_timer = async_track_time_interval(
                self.hass, self._start_finance_updates, self._cash_interval, cancel_on_shutdown=True
            )
            self._start_finance_updates()
        return data

    async def _update_completion_times(self, data: FlatasticData) -> None:
        records = self._completion_times.copy()
        if data.feed_healthy("chores"):
            records = {
                cid: records[cid]
                for chore in data.chores
                if (cid := chore["id"]) in records
                and records[cid]["marker"] == chore["lastDoneDate"]
            }
        for done in data.completions:
            if done.done_at is not None and done.scheduled_for is not None:
                records[done.chore_id] = {"marker": done.scheduled_for, "done_at": done.done_at}
        if records != self._completion_times:
            await self._completion_store.async_save(records)
            self._completion_times = records
        data.completion_times = self._completion_times

    def _record_health(
        self, data: FlatasticData, name: str, healthy: bool, *, partial: bool = False
    ) -> None:
        if healthy:
            data.feed_status[name] = FeedStatus(True, dt_util.utcnow())
        else:
            data.feed_status[name] = replace(data.feed_status[name], healthy=False, partial=partial)

    def _invalidate_feeds(self, names: tuple[str, ...]) -> None:
        if self.data is not None:
            self.data = replace(self.data, completions=[], feed_status=self.data.feed_status.copy())
            for name in names:
                self._record_health(self.data, name, False)

    def _copy_finance(self, data: FlatasticData) -> None:
        # A finance result may have arrived while processing completions.
        if self.data is not None:
            for name in _FINANCE_FEEDS:
                setattr(data, name, getattr(self.data, name))
                data.feed_status[name] = self.data.feed_status[name]
            data.cash_updated = self.data.cash_updated

    @callback
    def _start_finance_updates(self, _now: datetime | None = None) -> None:
        pollers = (self.api.get_cashflow, self.api.get_cashflow_statistics, self.api.get_settlement)
        for name, poll in zip(_FINANCE_FEEDS, pollers, strict=True):
            task = self._finance_tasks.get(name)
            if task is not None and not task.done():
                continue
            self._finance_tasks[name] = self.config_entry.async_create_background_task(
                self.hass, self._update_finance(name, poll), f"Flatastic {name}", eager_start=False
            )

    @callback
    def _stop_finance_updates(self) -> None:
        if self._stop_finance_timer is not None:
            self._stop_finance_timer()
            self._stop_finance_timer = None
        for task in self._finance_tasks.values():
            task.cancel()

    async def _update_finance(self, name: str, poll: Callable[[], Awaitable[list[Any]]]) -> None:
        try:
            response = await poll()
        except FlatasticError:
            response = None
        if self.data is None:
            return
        data = replace(self.data, completions=[], feed_status=self.data.feed_status.copy())
        rows, healthy = normalize_feed(name, response, getattr(data, name))
        setattr(data, name, rows)
        self._record_health(data, name, healthy)
        if healthy:
            data.cash_updated = data.feed_status[name].last_success
        # Notify listeners without resetting the core polling cadence or clearing its errors.
        self.data = data
        self.async_update_listeners()

    async def _detect_completions(
        self, previous: FlatasticData, current: FlatasticData
    ) -> list[Completion]:
        after = {chore["id"]: chore for chore in current.chores}
        mutations = mutation_state(self).chores
        completions: list[Completion] = []
        history_needed: dict[str, int] = {}
        for chore in previous.chores:
            cid, old = chore["id"], chore["lastDoneDate"]
            latest = after.get(cid)
            marker = latest["lastDoneDate"] if latest is not None else None
            removed_once = (
                latest is None
                and chore["rotationTime"] == ROTATION_ONCE
                and current.feed_healthy("chores")
            )
            mutation = mutations.get(cid)
            pending = mutation.checkoff if mutation is not None else None
            if old is None or (not removed_once and (marker is None or marker <= old)):
                # Keep the check-off available to overlapping polls until an undo.
                if (
                    mutation is not None
                    and pending is not None
                    and pending.done()
                    and marker is not None
                    and old is not None
                    and marker < old
                    and (checkoff := pending.result()) is not None
                    and checkoff.new_marker == old
                ):
                    mutation.checkoff = None
                continue

            # A poll can see the write before the action's verification GET returns.
            checkoff = await asyncio.shield(pending) if pending is not None else None
            record = latest if latest is not None else chore
            if checkoff is not None and (checkoff.previous_marker, checkoff.new_marker) == (
                old,
                marker,
            ):
                completions.append(
                    Completion(
                        chore_id=cid,
                        title=record["title"],
                        user_id=checkoff.user_id,
                        points=record["points"],
                        done_at=checkoff.done_at,
                        scheduled_for=marker,
                        source=SOURCE_HOME_ASSISTANT,
                    )
                )
            elif marker is not None:
                history_needed[cid] = old
                completions.append(
                    Completion(
                        chore_id=cid,
                        title=record["title"],
                        user_id=None,
                        points=record["points"],
                        done_at=None,
                        scheduled_for=marker,
                        source=SOURCE_UNKNOWN,
                    )
                )

        if not history_needed:
            return completions

        try:
            history = await self.api.get_chore_history()
        except FlatasticError:
            history = None
        history_list = history if isinstance(history, list) else []
        history_healthy = isinstance(history, list) and all(
            isinstance(entry, dict) for entry in history
        )
        self._record_health(current, "history", history_healthy)
        for index, done in enumerate(completions):
            if done.chore_id not in history_needed or done.scheduled_for is None:
                continue
            match = _completion_from_history(
                history_list, done.chore_id, history_needed[done.chore_id], done.scheduled_for
            )
            if match is not None:
                user_id, done_at = match
                completions[index] = replace(
                    done, user_id=user_id, done_at=done_at, source=SOURCE_HISTORY
                )
        return completions

    @property
    def _issue_id(self) -> str:
        return f"{ISSUE_CLIENT_REJECTED}_{self.config_entry.entry_id}"

    def _raise_client_issue(self) -> None:
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            self._issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key=ISSUE_CLIENT_REJECTED,
            translation_placeholders={
                "title": self.config_entry.title,
                "version": self.config_entry.options.get(
                    CONF_CLIENT_VERSION, DEFAULT_CLIENT_VERSION
                ),
            },
        )


_CHORE_KEYS = ("choreId", "chore_id", "taskId")
_USER_KEYS = ("userId", "completedBy", "doneBy")
_DATE_KEYS = ("completedAt", "date", "doneDate", "time")


def _completion_from_history(
    history: list[Any], chore_id: str, old: int, marker: int
) -> tuple[str, int] | None:
    """Find an explicit completer and completion time near a changed schedule marker."""
    latest = max(old + 1, marker - 600)
    authors: set[str] = set()
    for entry in history:
        if not isinstance(entry, dict):
            continue
        cid = _first(entry, _CHORE_KEYS)
        if isinstance(entry.get("chore"), dict):
            cid = cid or entry["chore"].get("id")
        if normalize_id(cid) != chore_id:
            continue
        user = _first(entry, _USER_KEYS)
        if isinstance(user, dict):
            user = user.get("id")
        user = normalize_id(user)
        when = normalize_int(_first(entry, _DATE_KEYS))
        if user is None or when is None or not latest <= when <= marker:
            continue
        if when > latest:
            authors.clear()
            latest = when
        authors.add(user)
    return (next(iter(authors)), latest) if len(authors) == 1 else None


def _first(entry: Record, keys: tuple[str, ...]) -> Any:
    return next((entry[key] for key in keys if entry.get(key) is not None), None)


def _metadata(wg: Record, previous: Record, field_name: str) -> str | None:
    value = wg.get(field_name)
    return value.strip() if isinstance(value, str) else previous.get(field_name)
