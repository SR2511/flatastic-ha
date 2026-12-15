"""The HTTP client: endpoints, payloads and error mapping."""

from __future__ import annotations

from collections.abc import AsyncIterator
from unittest.mock import patch

import aiohttp
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.flatastic.api import (
    FlatasticApi,
    FlatasticAuthError,
    FlatasticClientRejectedError,
    FlatasticConnectionError,
)
from custom_components.flatastic.const import BASE_URL


@pytest.fixture
async def client(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> AsyncIterator[FlatasticApi]:
    async with aioclient_mock.create_session(hass.loop) as session:
        yield FlatasticApi("key-1", session, "9.9.9")


async def test_headers_and_wg(client, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(f"{BASE_URL}/wg", json={"id": 1, "flatmates": []})
    assert (await client.get_wg())["id"] == 1
    headers = aioclient_mock.mock_calls[0][3]
    assert headers["x-api-key"] == "key-1"
    assert headers["x-client-version"] == "9.9.9"


async def test_wg_must_be_an_object(client, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(f"{BASE_URL}/wg", json=[])
    with pytest.raises(FlatasticConnectionError):
        await client.get_wg()


async def test_chore_scores_use_the_web_app_totals(
    client, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(f"{BASE_URL}/chores/statistics", json={"chore": {"3": "71.5", "4": 0}})
    assert await client.get_chore_scores() == [
        {"id": "3", "points": "71.5"},
        {"id": "4", "points": 0},
    ]


async def test_missing_chore_totals_are_an_error(
    client, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(f"{BASE_URL}/chores/statistics", json={"error": "Unavailable"})
    with pytest.raises(FlatasticConnectionError):
        await client.get_chore_scores()


@pytest.mark.parametrize("value", [None, "", True, [], {}])
async def test_wg_requires_stable_id(client, aioclient_mock: AiohttpClientMocker, value) -> None:
    aioclient_mock.get(f"{BASE_URL}/wg", json={"id": value, "flatmates": []})
    with pytest.raises(FlatasticConnectionError):
        await client.get_wg()


@pytest.mark.parametrize(
    ("status", "text", "error"),
    [
        (401, "", FlatasticAuthError),
        (403, "", FlatasticAuthError),
        (426, "", FlatasticClientRejectedError),
        (400, "Please update to the latest app version", FlatasticClientRejectedError),
        (400, "bad request", FlatasticConnectionError),
        (404, "version", FlatasticConnectionError),
        (500, "oops", FlatasticConnectionError),
    ],
)
async def test_error_mapping(
    client, aioclient_mock: AiohttpClientMocker, status, text, error
) -> None:
    aioclient_mock.get(f"{BASE_URL}/chores", status=status, text=text)
    with pytest.raises(error):
        await client.get_chores()


async def test_invalid_json_and_timeout(client, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(f"{BASE_URL}/chores", text="<html>")
    with pytest.raises(FlatasticConnectionError):
        await client.get_chores()
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{BASE_URL}/chores", exc=TimeoutError())
    with pytest.raises(FlatasticConnectionError):
        await client.get_chores()


async def test_non_list_answer_is_an_error(client, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(f"{BASE_URL}/shoppinglist", json={"error": "x"})
    with pytest.raises(FlatasticConnectionError):
        await client.get_shopping_list()


async def test_empty_list_is_valid(client, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(f"{BASE_URL}/shoppinglist", json=[])
    assert await client.get_shopping_list() == []


async def test_settlement_wrapper_must_be_named(
    client, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(f"{BASE_URL}/cashflow/settlement", json={"errors": ["private"]})
    with pytest.raises(FlatasticConnectionError):
        await client.get_settlement()


async def test_response_secrets_omitted_from_errors(client, aioclient_mock: AiohttpClientMocker):
    aioclient_mock.get(f"{BASE_URL}/chores", status=400, text="update version key-1")
    with pytest.raises(FlatasticClientRejectedError) as info:
        await client.get_chores()
    assert "key-1" not in str(info.value)


async def test_redirect_is_rejected(hass, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(
        f"{BASE_URL}/chores",
        status=302,
        headers={"Location": "https://example.test/receive-key"},
    )
    session = aioclient_mock.create_session(hass.loop)
    with (
        patch.object(session, "request", wraps=session.request) as request,
        pytest.raises(FlatasticConnectionError),
    ):
        await FlatasticApi("key-1", session).get_chores()
    assert request.call_args.kwargs["allow_redirects"] is False


async def test_legacy_get_write_is_not_replayed(monkeypatch) -> None:
    attempts = []

    async def disconnected(_connector, request, **_kwargs):
        attempts.append(dict(request.url.query))
        raise aiohttp.ServerDisconnectedError("private request context")

    monkeypatch.setattr(aiohttp.TCPConnector, "connect", disconnected)
    async with aiohttp.ClientSession() as session:
        with pytest.raises(FlatasticConnectionError, match="may have been applied") as info:
            await FlatasticApi("key-1", session).complete_chore(100, 2)
    assert attempts == [{"id": "100", "completedBy": "2"}]
    assert "private request context" not in str(info.value)


async def test_chore_writes(client, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(f"{BASE_URL}/chores/next", text="")
    aioclient_mock.get(f"{BASE_URL}/chores/remind", text="")
    await client.complete_chore(100, 2)
    await client.remind_chore(100)
    complete_url = aioclient_mock.mock_calls[0][1]
    assert complete_url.query == {"id": "100", "completedBy": "2"}
    assert aioclient_mock.mock_calls[1][1].query == {"id": "100"}


async def test_shopping_writes(client, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.post(f"{BASE_URL}/shoppinglist", json={"id": 5})
    aioclient_mock.get(f"{BASE_URL}/shoppinglist/toggle_item", text="")
    aioclient_mock.delete(f"{BASE_URL}/shoppinglist/item/5", text="")
    assert await client.add_shopping_item("Milch", "2") == {"id": 5}
    await client.toggle_shopping_item("5")
    await client.delete_shopping_item("5")
    assert aioclient_mock.mock_calls[0][2]["name"] == "Milch"
    assert aioclient_mock.mock_calls[0][2]["amount"] == "2"
    assert aioclient_mock.mock_calls[1][1].query == {"item_id": "5"}
    assert aioclient_mock.call_count == 3


async def test_money_and_shouts(client, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(f"{BASE_URL}/cashflow", json=[{"name": "x"}])
    aioclient_mock.get(f"{BASE_URL}/cashflow/statistics", json=[{"id": 1}])
    aioclient_mock.get(f"{BASE_URL}/cashflow/settlement", json={"settlement": [{"from": 1}]})
    aioclient_mock.get(f"{BASE_URL}/chores/history", json=[{"choreId": 1}])
    aioclient_mock.get(f"{BASE_URL}/shouts", json=[{"shout": "hi"}])
    aioclient_mock.post(f"{BASE_URL}/shouts", text="")
    assert await client.get_cashflow() == [{"name": "x"}]
    assert await client.get_cashflow_statistics() == [{"id": 1}]
    assert await client.get_settlement() == [{"from": 1}]
    assert await client.get_chore_history() == [{"choreId": 1}]
    assert await client.get_shouts() == [{"shout": "hi"}]
    await client.post_shout("Müll wird morgen abgeholt")
    assert aioclient_mock.mock_calls[-1][2] == {"shout": "Müll wird morgen abgeholt"}
