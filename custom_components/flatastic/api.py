"""Async client for the unofficial Flatastic web API.

Flatastic has no public API. The endpoints used here are the ones the
Flatastic web app calls, as documented by community projects. Endpoints
marked "unverified" are known to exist but their exact behaviour (payload,
who gets credited, which push is sent) has not been confirmed on a live
account; see the README.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

import aiohttp

from .const import API_VERSION, BASE_URL, DEFAULT_CLIENT_VERSION
from .models import normalize_id

REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=20)

# Answers that mean "your client is too old" rather than "your key is wrong".
_OUTDATED_RE = re.compile(r"version|outdated|update", re.IGNORECASE)


class FlatasticError(Exception):
    """Base error for the Flatastic client."""


class FlatasticAuthError(FlatasticError):
    """The API key was rejected."""


class FlatasticConnectionError(FlatasticError):
    """The API could not be reached or returned an unusable answer."""


class FlatasticClientRejectedError(FlatasticConnectionError):
    """The API rejected the client headers (x-client-version too old)."""


class FlatasticWriteAmbiguousError(FlatasticConnectionError):
    """A mutation may have succeeded without a usable confirmation."""

    def __init__(self) -> None:
        super().__init__(
            "The change may have been applied. Check the current Flatastic state before retrying."
        )


class FlatasticApi:
    """Thin wrapper around the Flatastic REST endpoints."""

    def __init__(
        self,
        api_key: str,
        session: aiohttp.ClientSession,
        client_version: str = DEFAULT_CLIENT_VERSION,
    ) -> None:
        self._session = session
        self._headers = {
            "accept": "application/json, text/plain, */*",
            "cache-control": "no-cache",
            "pragma": "no-cache",
            "x-api-version": API_VERSION,
            "x-client-version": client_version or DEFAULT_CLIENT_VERSION,
            "x-api-key": api_key,
        }

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,
        expect_json: bool = True,
        mutating: bool = False,
    ) -> Any:
        mutating = mutating or method != "GET"
        attempted = False

        async def send_once(
            request: aiohttp.ClientRequest, handler: aiohttp.ClientHandlerType
        ) -> aiohttp.ClientResponse:
            # Per-request middlewares need aiohttp >= 3.12 (bundled since HA 2025.6).
            # aiohttp runs request middleware inside its persistent-connection retry loop.
            nonlocal attempted
            if attempted:
                raise FlatasticWriteAmbiguousError
            attempted = True
            return await handler(request)

        try:
            async with self._session.request(
                method,
                f"{BASE_URL}{path}",
                headers=self._headers,
                params=params,
                json=json,
                timeout=REQUEST_TIMEOUT,
                allow_redirects=False,
                raise_for_status=False,
                middlewares=(send_once,) if mutating else None,
            ) as resp:
                if resp.status in (401, 403):
                    raise FlatasticAuthError(
                        f"Flatastic rejected the credentials (HTTP {resp.status})"
                    )
                if not 200 <= resp.status < 300:
                    if mutating and (resp.status < 400 or resp.status == 408 or resp.status >= 500):
                        raise FlatasticWriteAmbiguousError
                    if resp.status == 426 or (
                        400 <= resp.status < 500
                        and resp.status != 404
                        and _OUTDATED_RE.search((await resp.text())[:200])
                    ):
                        raise FlatasticClientRejectedError(
                            f"Flatastic rejected the client version (HTTP {resp.status})"
                        )
                    raise FlatasticConnectionError(f"Flatastic returned HTTP {resp.status}")
                if not expect_json or resp.status == 204:
                    return None
                try:
                    return await resp.json(content_type=None)
                except ValueError:
                    if mutating:
                        raise FlatasticWriteAmbiguousError from None
                    raise FlatasticConnectionError("Flatastic returned invalid JSON") from None
        except (aiohttp.ClientError, TimeoutError, UnicodeError):
            if mutating:
                raise FlatasticWriteAmbiguousError from None
            raise FlatasticConnectionError("Could not read the Flatastic response") from None

    # ---- flat ---------------------------------------------------------------

    async def get_wg(self) -> dict[str, Any]:
        """Return flat info including the list of flatmates."""
        data = await self._request("GET", "/wg")
        if not isinstance(data, dict) or normalize_id(data.get("id")) is None:
            raise FlatasticConnectionError("Flatastic returned no valid flat identifier")
        return data

    # ---- chores -------------------------------------------------------------

    async def get_chores(self) -> list[Any]:
        return _as_list(await self._request("GET", "/chores"))

    async def get_chore_scores(self) -> list[dict[str, Any]]:
        """Return the web app's chore totals as records keyed by flatmate ID."""
        data = await self._request("GET", "/chores/statistics")
        scores = data.get("chore") if isinstance(data, dict) else None
        if not isinstance(scores, dict):
            raise FlatasticConnectionError("Flatastic did not return chore statistics")
        return [{"id": user_id, "points": points} for user_id, points in scores.items()]

    async def get_chore_history(self) -> list[Any]:
        """Completion history (unverified; may need Flatastic Premium)."""
        return _as_list(await self._request("GET", "/chores/history"))

    async def complete_chore(self, chore_id: str | int, completed_by: str | int) -> None:
        """Mark a chore done with the default rotation and explicit credit."""
        await self._request(
            "GET",
            "/chores/next",
            params={"id": chore_id, "completedBy": completed_by},
            expect_json=False,
            mutating=True,
        )

    async def remind_chore(self, chore_id: str | int) -> None:
        """Send Flatastic's own reminder push to the assignee (unverified)."""
        await self._request(
            "GET", "/chores/remind", params={"id": chore_id}, expect_json=False, mutating=True
        )

    # ---- shopping list ------------------------------------------------------

    async def get_shopping_list(self) -> list[Any]:
        return _as_list(await self._request("GET", "/shoppinglist"))

    async def add_shopping_item(self, name: str, amount: str = "1") -> dict[str, Any] | None:
        payload = {"name": name, "amount": amount or "1", "priority": 3, "bought": 0}
        data = await self._request("POST", "/shoppinglist", json=payload)
        return data if isinstance(data, dict) else None

    async def toggle_shopping_item(self, item_id: str) -> None:
        await self._request(
            "GET",
            "/shoppinglist/toggle_item",
            params={"item_id": item_id},
            expect_json=False,
            mutating=True,
        )

    async def delete_shopping_item(self, item_id: str) -> None:
        normalized_id = normalize_id(item_id)
        if normalized_id is None:
            raise FlatasticConnectionError("Flatastic shopping item has no valid identifier")
        path = f"/shoppinglist/item/{quote(normalized_id, safe='')}"
        await self._request("DELETE", path, expect_json=False)

    # ---- money --------------------------------------------------------------

    async def get_cashflow(self) -> list[Any]:
        return _as_list(await self._request("GET", "/cashflow"))

    async def get_cashflow_statistics(self) -> list[Any]:
        return _as_list(await self._request("GET", "/cashflow/statistics"))

    async def get_settlement(self) -> list[Any]:
        """Who owes whom (unverified)."""
        data = await self._request("GET", "/cashflow/settlement")
        if isinstance(data, dict):
            data = data.get("settlement")
        return _as_list(data)

    # ---- shouts (WG board) --------------------------------------------------

    async def get_shouts(self) -> list[Any]:
        return _as_list(await self._request("GET", "/shouts"))

    async def post_shout(self, text: str) -> None:
        """Post a message on the shared WG board."""
        await self._request("POST", "/shouts", json={"shout": text}, expect_json=False)


def _as_list(data: Any) -> list[Any]:
    """Reject error objects while preserving malformed rows for reconciliation."""
    if not isinstance(data, list):
        raise FlatasticConnectionError("Flatastic did not return a list")
    return data
