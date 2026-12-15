"""Fixtures: a fake Flatastic API with a small flat."""

from __future__ import annotations

import copy
import time
from typing import Any
from unittest.mock import patch

from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.flatastic.api import FlatasticAuthError
from custom_components.flatastic.const import DOMAIN

DAY = 86400

pytest_plugins = ["pytest_homeassistant_custom_component"]


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Load custom_components/ in every test."""
    return


class FakeFlatasticApi:
    """In-memory stand-in for FlatasticApi that records every write."""

    def __init__(self, *_args: Any, **_kwargs: Any) -> None:
        now = int(time.time())
        self.wg: dict[str, Any] = {
            "id": 4711,
            "name": "AWG Test 1",
            "currency": "€",
            "flatmates": [
                {"id": 1, "firstName": "Alex", "chorePoints": 40, "email": "j@x.de"},
                {"id": 2, "firstName": "Sam", "chorePoints": 55},
                {"id": 3, "firstName": "Stephan", "chorePoints": 61},
            ],
        }
        self.chores: list[dict[str, Any]] = [
            # overdue by 5 days, assigned to Alex
            {
                "id": 100,
                "title": "Staubsaugen",
                "currentUser": 1,
                "rotationTime": 7 * DAY,
                "lastDoneDate": now - 12 * DAY,
                "points": 2,
            },
            # due in 3 days, assigned to Sam
            {
                "id": 101,
                "title": "Bad putzen",
                "currentUser": 2,
                "rotationTime": 7 * DAY,
                "lastDoneDate": now - 4 * DAY,
                "points": 3,
            },
            # if needed, assigned to Stephan
            {
                "id": 102,
                "title": "Müll rausbringen",
                "currentUser": 3,
                "rotationTime": -1,
                "lastDoneDate": now - 2 * DAY,
                "points": 1,
            },
        ]
        self.shopping: list[dict[str, Any]] = [
            {"id": 900, "itemName": "Milch", "bought": 0, "amount": "2"},
            {"id": 901, "itemName": "Brot", "bought": 1, "amount": "1"},
            {"id": 902, "itemName": "Käse", "bought": 1},
        ]
        self.chore_scores: list[dict[str, Any]] = []
        self.statistics = [{"id": 1, "balance": -12.5}, {"id": 2, "balance": 12.5}]
        self.cashflow = [{"name": "Klopapier", "paidBy": 2, "totalSum": 5.0, "date": now}]
        self.settlement = [{"from": 1, "to": 2, "amount": 12.5}]
        self.history: list[dict[str, Any]] = []
        self.calls: list[tuple] = []
        self.fail: Exception | None = None
        self.history_error: Exception | None = None

    def _check(self) -> None:
        if self.fail is not None:
            raise self.fail

    async def get_wg(self) -> dict[str, Any]:
        self._check()
        self.calls.append(("get_wg",))
        return copy.deepcopy(self.wg)

    async def get_chores(self) -> list[dict[str, Any]]:
        self._check()
        return copy.deepcopy(self.chores)

    async def get_chore_scores(self) -> list[dict[str, Any]]:
        self._check()
        return copy.deepcopy(self.chore_scores)

    async def get_shopping_list(self) -> list[dict[str, Any]]:
        self._check()
        return copy.deepcopy(self.shopping)

    async def get_cashflow(self) -> list[dict[str, Any]]:
        self.calls.append(("get_cashflow",))
        return copy.deepcopy(self.cashflow)

    async def get_cashflow_statistics(self) -> list[dict[str, Any]]:
        return copy.deepcopy(self.statistics)

    async def get_settlement(self) -> list[dict[str, Any]]:
        return copy.deepcopy(self.settlement)

    async def get_chore_history(self) -> list[dict[str, Any]]:
        self.calls.append(("get_chore_history",))
        if self.history_error:
            raise self.history_error
        return copy.deepcopy(self.history)

    async def complete_chore(self, chore_id, completed_by) -> None:
        self.calls.append(("complete_chore", str(chore_id), str(completed_by)))
        chore = next(c for c in self.chores if str(c["id"]) == str(chore_id))
        chore["lastDoneDate"] = int(time.time())
        chore["currentUser"] = 3 if chore["currentUser"] != 3 else 1

    async def remind_chore(self, chore_id) -> None:
        self.calls.append(("remind_chore", str(chore_id)))

    async def add_shopping_item(self, name: str, amount: str = "1"):
        self.calls.append(("add_shopping_item", name, amount))
        self.shopping.append({"id": 999, "itemName": name, "bought": 0, "amount": amount})
        return {"id": 999}

    async def toggle_shopping_item(self, item_id: str) -> None:
        self.calls.append(("toggle_shopping_item", item_id))
        for item in self.shopping:
            if str(item["id"]) == item_id:
                item["bought"] = 0 if item["bought"] else 1

    async def delete_shopping_item(self, item_id: str) -> None:
        self.calls.append(("delete_shopping_item", item_id))
        self.shopping = [i for i in self.shopping if str(i["id"]) != item_id]

    async def delete_bought_items(self) -> None:
        self.calls.append(("delete_bought_items",))
        self.shopping = [i for i in self.shopping if not i["bought"]]

    async def post_shout(self, text: str) -> None:
        self.calls.append(("post_shout", text))


@pytest.fixture
def api() -> FakeFlatasticApi:
    return FakeFlatasticApi()


@pytest.fixture
def entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="AWG Test 1",
        unique_id="4711",
        data={CONF_API_KEY: "secret-key"},
        options={},
    )


@pytest.fixture
async def setup(hass: HomeAssistant, api: FakeFlatasticApi, entry: MockConfigEntry):
    """Set up the integration with the fake API; returns the entry."""
    entry.add_to_hass(hass)
    with (
        patch("custom_components.flatastic.FlatasticApi", return_value=api),
        patch("custom_components.flatastic.config_flow.FlatasticApi", return_value=api),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        yield entry


__all__ = ["DAY", "FakeFlatasticApi", "FlatasticAuthError"]
