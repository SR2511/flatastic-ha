"""Diagnostics for polling and the recognized response fields."""

from __future__ import annotations

from collections import Counter
from typing import Any

from homeassistant.core import HomeAssistant

from . import FlatasticConfigEntry

_FEEDS = (
    "wg",
    "chores",
    "shopping",
    "chore_scores",
    "cashflow",
    "statistics",
    "settlement",
    "history",
)
_FIELDS = {
    "wg": ("id", "name", "currency", "flatmates"),
    "users": ("id", "firstName", "chorePoints"),
    "chores": ("id", "title", "currentUser", "rotationTime", "lastDoneDate", "points"),
    "chore_scores": ("id", "points"),
    "shopping": ("id", "itemName", "bought", "amount"),
    "cashflow": ("id", "name", "paidBy", "totalSum", "date"),
    "statistics": ("id", "balance"),
    "settlement": ("id", "from", "to", "amount"),
}
_VALUE_TYPES = {
    type(None): "null",
    bool: "bool",
    int: "int",
    float: "float",
    str: "str",
    list: "list",
    dict: "dict",
}


def _summarize(rows: list[dict[str, Any]], fields: tuple[str, ...]) -> dict[str, Any]:
    summaries = {}
    for field in fields:
        counts = Counter(
            _VALUE_TYPES.get(type(row[field]), "other") for row in rows if field in row
        )
        summaries[field] = {
            "types": dict(counts),
            "missing": len(rows) - counts.total() + counts["null"],
        }
    return {"count": len(rows), "fields": summaries}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: FlatasticConfigEntry
) -> dict[str, Any]:
    coordinator = entry.runtime_data
    data = coordinator.data
    rows = {
        "wg": [data.wg] if data.wg else [],
        "users": data.users,
        "chores": data.chores,
        "chore_scores": data.chore_scores,
        "shopping": data.shopping,
        "cashflow": data.cashflow,
        "statistics": data.statistics,
        "settlement": data.settlement,
    }
    feeds = {}
    for name in _FEEDS:
        status = data.feed_status.get(name)
        last_success = status.last_success if status else None
        feeds[name] = {
            "healthy": data.feed_healthy(name),
            "partial": data.feed_is_partial(name),
            "last_success": last_success.isoformat() if last_success else None,
        }
    return {
        "coordinator": {
            "last_update_success": coordinator.last_update_success,
            "update_interval": str(coordinator.update_interval),
            "cash_updated": data.cash_updated.isoformat() if data.cash_updated else None,
        },
        "feeds": feeds,
        "data": {name: _summarize(rows[name], fields) for name, fields in _FIELDS.items()},
        "completion_count": len(data.completions),
    }
