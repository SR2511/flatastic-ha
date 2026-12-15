"""Serialize Flatastic mutations within each Home Assistant config entry."""

from __future__ import annotations

from asyncio import Future, Lock
from collections import defaultdict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from homeassistant.util.hass_dict import HassKey

if TYPE_CHECKING:
    from .coordinator import FlatasticCoordinator

type ChoreState = tuple[str | None, int | None]


@dataclass(frozen=True, slots=True)
class ConfirmedCheckoff:
    """The actor and local time of a verified change to a Flatastic occurrence."""

    previous_marker: int
    new_marker: int | None
    user_id: str
    done_at: int


@dataclass(slots=True)
class ChoreMutation:
    """In-flight work and the most recent attempt for one chore."""

    lock: Lock = field(default_factory=Lock)
    last_reminder: float | None = None
    last_completion: ChoreState | None = None
    last_completion_at: float = 0.0
    checkoff: Future[ConfirmedCheckoff | None] | None = None


@dataclass(slots=True)
class MutationState:
    """Flat-local state shared by services and entities across a reload."""

    chores: defaultdict[str, ChoreMutation] = field(
        default_factory=lambda: defaultdict(ChoreMutation)
    )
    shopping: Lock = field(default_factory=Lock)


_DATA: HassKey[dict[str, MutationState]] = HassKey("flatastic_mutations")


def mutation_state(coordinator: FlatasticCoordinator) -> MutationState:
    """Get write state for the entry without sharing it with another flat."""
    entries = coordinator.hass.data.setdefault(_DATA, {})
    entry_id = coordinator.config_entry.entry_id
    if entry_id not in entries:
        entries[entry_id] = MutationState()
    return entries[entry_id]
