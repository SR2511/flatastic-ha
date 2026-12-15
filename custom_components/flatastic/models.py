"""Normalize the Flatastic response fields used by the integration."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Hashable
from math import isfinite
from typing import Any

type Record = dict[str, Any]
MAX_TIMESTAMP = 253402127999  # Leave room for local date conversion and the calendar's end date.
_ROTATION_ONCE = -2  # Flatastic removes this chore from the list when completed.


def normalize_id(value: Any) -> str | None:
    """Normalize API identifiers without accepting booleans or compound values."""
    if type(value) not in (int, str):
        return None
    result = str(value).strip()
    return result if result and result not in {".", ".."} else None


def normalize_int(value: Any) -> int | None:
    """Accept integer API values without silently truncating fractions."""
    if type(value) not in (int, str):
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _number(value: Any) -> float | None:
    if type(value) not in (int, float, str):
        return None
    try:
        result = float(value)
    except (ValueError, OverflowError):
        return None
    return result if isfinite(result) else None


def _score(value: Any) -> int | float | None:
    integer = normalize_int(value)
    return integer if integer is not None else _number(value)


def _text(value: Any) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def _timestamp(value: Any) -> int | None:
    result = normalize_int(value)
    # Keep timestamps in Python's datetime range so entity formatting is safe.
    return result if result is not None and 0 <= result <= MAX_TIMESTAMP else None


def _rotation(value: Any) -> int | None:
    result = normalize_int(value)
    return result if result is not None and _ROTATION_ONCE <= result <= MAX_TIMESTAMP else None


def _bought(value: Any) -> int | None:
    result = int(value) if isinstance(value, bool) else normalize_int(value)
    return result if result in (0, 1) else None


def _amount(value: Any) -> str | None:
    if isinstance(value, str):
        return value.strip()
    return str(value) if _number(value) is not None else None


def _person_id(value: Any) -> str | None:
    return normalize_id(value.get("id") if isinstance(value, dict) else value)


def _pick(row: Record, keys: tuple[str, ...]) -> Any:
    return next((row[key] for key in keys if row.get(key) is not None), None)


_FROM_KEYS = ("transaction_from", "from", "debtor", "fromUser", "userFrom", "payer", "fromId")
_TO_KEYS = ("transaction_to", "to", "creditor", "toUser", "userTo", "receiver", "toId")
_AMOUNT_KEYS = ("amount", "value", "sum", "balance")


def _settlement_parties(row: Record) -> tuple[str | None, str | None]:
    return _person_id(_pick(row, _FROM_KEYS)), _person_id(_pick(row, _TO_KEYS))


# Each field is normalized to its existing entity-facing name and scalar type.
_FIELDS: dict[str, dict[str, Callable[[Any], Any]]] = {
    "flatmates": {"id": normalize_id, "firstName": _text, "chorePoints": _score},
    "chore_scores": {"id": normalize_id, "points": _score},
    "chores": {
        "id": normalize_id,
        "title": _text,
        "currentUser": _person_id,
        "rotationTime": _rotation,
        "lastDoneDate": _timestamp,
        "points": normalize_int,
    },
    "shopping": {"id": normalize_id, "itemName": _text, "bought": _bought, "amount": _amount},
    "cashflow": {
        "id": normalize_id,
        "name": _text,
        "paidBy": _person_id,
        "totalSum": _number,
        "date": _timestamp,
    },
    "statistics": {"id": normalize_id, "balance": _number},
    "settlement": {"id": normalize_id, "from": _person_id, "to": _person_id, "amount": _number},
}
_REQUIRED = {
    "flatmates": {"id", "firstName"},
    "chore_scores": {"id", "points"},
    "chores": {"id", "title"},
    "shopping": {"id", "itemName", "bought"},
    "cashflow": {"name", "totalSum", "date"},
    "statistics": {"id", "balance"},
    "settlement": {"from", "to", "amount"},
}


def _identity(name: str, row: Any) -> Hashable | None:
    if not isinstance(row, dict):
        return None
    row_id = normalize_id(row.get("id"))
    if row_id is None and name == "settlement":
        src, dst = _settlement_parties(row)
        return (src, dst) if src is not None and dst is not None else None
    return row_id


def _normalize_record(name: str, row: Any) -> Record | None:
    if not isinstance(row, dict):
        return None
    if name == "settlement":
        src, dst = _settlement_parties(row)
        row = {"id": row.get("id"), "from": src, "to": dst, "amount": _pick(row, _AMOUNT_KEYS)}
    if name == "shopping" and row.get("itemName") is None and row.get("name") is not None:
        row = {**row, "itemName": row["name"]}
    normalized = {key: convert(row.get(key)) for key, convert in _FIELDS[name].items()}
    if any(
        value is None and (key in _REQUIRED[name] or row.get(key) is not None)
        for key, value in normalized.items()
    ):
        return None
    return normalized


def normalize_feed(
    name: str, rows: Any, previous: list[Record] | None = None
) -> tuple[list[Record], bool]:
    """Validate records, retaining previous values for identifiable malformed records.

    A top-level error retains the prior feed. A successful empty list clears it.
    """
    previous = previous if previous is not None else []
    if not isinstance(rows, list):
        return previous, False
    previous_by_id = {_identity(name, row): row for row in previous}
    ids = [_identity(name, row) for row in rows]
    counts = Counter(row_id for row_id in ids if row_id is not None)
    retained: set[Hashable] = set()
    records: list[Record] = []
    healthy = True
    for row_id, row in zip(ids, rows, strict=True):
        parsed = _normalize_record(name, row) if counts[row_id] <= 1 else None
        if parsed is not None:
            records.append(parsed)
            continue
        healthy = False
        if row_id is not None and row_id in previous_by_id and row_id not in retained:
            records.append(previous_by_id[row_id])
            retained.add(row_id)
    return records, healthy
