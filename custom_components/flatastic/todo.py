"""To-do lists: the shopping list, and (optional) one chore list per flatmate."""

from __future__ import annotations

from homeassistant.components.todo import (
    TodoItem,
    TodoItemStatus,
    TodoListEntity,
    TodoListEntityFeature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import FlatasticConfigEntry
from .api import FlatasticConnectionError, FlatasticError, FlatasticWriteAmbiguousError
from .const import DOMAIN
from .coordinator import FlatasticCoordinator, chore_due_timestamp
from .entity import FlatasticEntity, FlatmateEntity
from .models import normalize_feed
from .mutations import mutation_state
from .services import async_complete_chore

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FlatasticConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    known: set[str] = set()

    @callback
    def _add_new() -> None:
        new = []
        for user in coordinator.data.users:
            uid = str(user.get("id"))
            if uid not in known:
                known.add(uid)
                new.append(FlatasticFlatmateChores(coordinator, uid))
        if new:
            async_add_entities(new)

    async_add_entities([FlatasticShoppingList(coordinator)])
    _add_new()
    entry.async_on_unload(coordinator.async_add_listener(_add_new))


def _amount(raw: dict) -> str | None:
    amount = str(raw.get("amount") or "").strip()
    return None if amount in ("", "1") else amount


def _shopping_write(error: FlatasticError) -> HomeAssistantError:
    return HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key="shopping_failed",
        translation_placeholders={"error": str(error)},
    )


class FlatasticShoppingList(FlatasticEntity, TodoListEntity):
    """Flatastic shopping list. The item description holds the amount."""

    _attr_icon = "mdi:cart"
    _attr_translation_key = "shopping_list"
    _attr_supported_features = (
        TodoListEntityFeature.CREATE_TODO_ITEM
        | TodoListEntityFeature.UPDATE_TODO_ITEM
        | TodoListEntityFeature.DELETE_TODO_ITEM
        | TodoListEntityFeature.SET_DESCRIPTION_ON_ITEM
    )

    def __init__(self, coordinator: FlatasticCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_shopping_list"

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.data.feed_readable("shopping")

    @property
    def extra_state_attributes(self) -> dict[str, bool]:
        return {"partial_data": self.coordinator.data.feed_is_partial("shopping")}

    @property
    def todo_items(self) -> list[TodoItem]:
        items: list[TodoItem] = []
        for raw in self.coordinator.data.shopping:
            name = raw.get("itemName")
            if not name:
                continue
            items.append(
                TodoItem(
                    uid=str(raw["id"]),
                    summary=name,
                    description=_amount(raw),
                    status=(
                        TodoItemStatus.NEEDS_ACTION
                        if int(raw.get("bought", 0) or 0) == 0
                        else TodoItemStatus.COMPLETED
                    ),
                )
            )
        return items

    async def async_create_todo_item(self, item: TodoItem) -> None:
        async with mutation_state(self.coordinator).shopping:
            try:
                await self.coordinator.api.add_shopping_item(
                    item.summary or "", item.description or "1"
                )
            except FlatasticError as err:
                raise _shopping_write(err) from err
            finally:
                await self.coordinator.async_request_refresh()

    async def _live_item(self, uid: str) -> dict | None:
        rows, healthy = normalize_feed("shopping", await self.coordinator.api.get_shopping_list())
        item = next((row for row in rows if row["id"] == uid), None)
        if item is None and not healthy:
            raise FlatasticConnectionError("The latest shopping response is incomplete")
        return item

    async def async_update_todo_item(self, item: TodoItem) -> None:
        current = next((i for i in self.todo_items if i.uid == item.uid), None)
        if current is None:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="item_gone")
        if (item.summary and item.summary != current.summary) or (
            (item.description or None) != current.description
        ):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="item_not_editable"
            )
        if item.status is None:
            return
        async with mutation_state(self.coordinator).shopping:
            try:
                live = await self._live_item(current.uid)
                if live is None:
                    raise ServiceValidationError(
                        translation_domain=DOMAIN, translation_key="item_gone"
                    )
                bought = item.status == TodoItemStatus.COMPLETED
                if bought != bool(live["bought"]):
                    await self.coordinator.api.toggle_shopping_item(current.uid)
                    try:
                        updated = await self._live_item(current.uid)
                    except FlatasticError as err:
                        raise FlatasticWriteAmbiguousError from err
                    if updated is None or bool(updated["bought"]) != bought:
                        raise FlatasticWriteAmbiguousError
            except FlatasticError as err:
                raise _shopping_write(err) from err
            finally:
                await self.coordinator.async_request_refresh()

    async def async_delete_todo_items(self, uids: list[str]) -> None:
        async with mutation_state(self.coordinator).shopping:
            try:
                for uid in dict.fromkeys(uids):
                    await self.coordinator.api.delete_shopping_item(uid)
            except FlatasticError as err:
                raise _shopping_write(err) from err
            finally:
                await self.coordinator.async_request_refresh()


class FlatasticFlatmateChores(FlatmateEntity, TodoListEntity):
    """Chores currently assigned to one flatmate.

    Ticking an item marks the chore done, credited to this flatmate. After the
    rotation the chore moves to the next person's list. Disabled by default.
    """

    _attr_icon = "mdi:broom"
    _attr_translation_key = "flatmate_chores"
    _attr_supported_features = TodoListEntityFeature.UPDATE_TODO_ITEM
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator: FlatasticCoordinator, user_id: str) -> None:
        super().__init__(coordinator, user_id)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_chores_{user_id}"

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.data.feed_readable("chores")

    @property
    def extra_state_attributes(self) -> dict[str, bool]:
        return {"partial_data": self.coordinator.data.feed_is_partial("chores")}

    @property
    def todo_items(self) -> list[TodoItem]:
        items: list[TodoItem] = []
        for chore in self.coordinator.data.chores:
            if str(chore.get("currentUser")) != self._user_id:
                continue
            due = chore_due_timestamp(chore)
            items.append(
                TodoItem(
                    uid=str(chore.get("id")),
                    summary=str(chore.get("title") or ""),
                    description=self._first_name,
                    status=TodoItemStatus.NEEDS_ACTION,
                    due=dt_util.as_local(dt_util.utc_from_timestamp(due)).date()
                    if due is not None
                    else None,
                )
            )
        items.sort(key=lambda i: (i.due is None, i.due or dt_util.now().date(), i.summary))
        return items

    async def async_update_todo_item(self, item: TodoItem) -> None:
        current = next((row for row in self.todo_items if row.uid == item.uid), None)
        if current is None:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="item_gone")
        if item.summary != current.summary:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="item_not_editable"
            )
        if item.status != TodoItemStatus.COMPLETED:
            return
        await async_complete_chore(self.coordinator, str(item.uid), self._user_id)
