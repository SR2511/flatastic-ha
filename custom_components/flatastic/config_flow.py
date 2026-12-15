"""Config and options flow for Flatastic."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from string import punctuation
from typing import Any

from homeassistant.config_entries import (
    SOURCE_REAUTH,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_API_KEY
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from ._compat import vol
from .api import (
    FlatasticApi,
    FlatasticAuthError,
    FlatasticClientRejectedError,
    FlatasticConnectionError,
)
from .const import (
    CONF_CASH_INTERVAL,
    CONF_CLIENT_VERSION,
    CONF_PERSONS,
    CONF_REMIND_COOLDOWN,
    CONF_SCAN_INTERVAL,
    DEFAULT_CASH_INTERVAL,
    DEFAULT_CLIENT_VERSION,
    DEFAULT_REMIND_COOLDOWN,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_CASH_INTERVAL,
    MAX_REMIND_COOLDOWN,
    MAX_SCAN_INTERVAL,
    MIN_CASH_INTERVAL,
    MIN_SCAN_INTERVAL,
)
from .models import normalize_id

_LOGGER = logging.getLogger(__name__)
_MARKDOWN_ESCAPE = str.maketrans({char: f"&#{ord(char)};" for char in punctuation})

API_KEY_SCHEMA = vol.Schema(
    {vol.Required(CONF_API_KEY): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))}
)
CLIENT_VERSION_SCHEMA = vol.Schema({vol.Required(CONF_CLIENT_VERSION): TextSelector()})


def _minutes(low: int, high: int) -> NumberSelector:
    return NumberSelector(
        NumberSelectorConfig(
            min=low, max=high, step=1, unit_of_measurement="min", mode=NumberSelectorMode.BOX
        )
    )


class FlatasticConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up a flat with an API key."""

    VERSION = 1

    def __init__(self) -> None:
        self._pending_api_key: str | None = None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is None:
            return self._show_credentials_form("user")
        return await self._async_check_credentials(
            user_input[CONF_API_KEY], DEFAULT_CLIENT_VERSION, "user"
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is None:
            return self._show_credentials_form("reauth_confirm")
        version = self._get_reauth_entry().options.get(CONF_CLIENT_VERSION, DEFAULT_CLIENT_VERSION)
        return await self._async_check_credentials(
            user_input[CONF_API_KEY], version, "reauth_confirm"
        )

    async def async_step_client_version(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Retry credential validation using the Flatastic web app version."""
        if user_input is None:
            return self._show_credentials_form("client_version")
        version = user_input[CONF_CLIENT_VERSION].strip()
        if not version or not version.isascii() or not version.isprintable():
            return self._show_credentials_form("client_version", "invalid_client_version")
        if self._pending_api_key is None:
            return self._show_credentials_form(
                "reauth_confirm" if self.source == SOURCE_REAUTH else "user"
            )
        return await self._async_check_credentials(self._pending_api_key, version, "client_version")

    def _show_credentials_form(self, step_id: str, error: str | None = None) -> ConfigFlowResult:
        return self.async_show_form(
            step_id=step_id,
            data_schema=CLIENT_VERSION_SCHEMA if step_id == "client_version" else API_KEY_SCHEMA,
            errors={"base": error} if error else {},
        )

    async def _async_check_credentials(
        self, api_key: str, version: str, step_id: str
    ) -> ConfigFlowResult:
        api = FlatasticApi(api_key, async_get_clientsession(self.hass), version)
        try:
            wg = await api.get_wg()
        except FlatasticClientRejectedError:
            self._pending_api_key = api_key
            error = "client_rejected" if step_id == "client_version" else None
            return self._show_credentials_form("client_version", error)
        except FlatasticAuthError:
            self._pending_api_key = None
            step_id = "reauth_confirm" if self.source == SOURCE_REAUTH else "user"
            return self._show_credentials_form(step_id, "invalid_auth")
        except FlatasticConnectionError:
            return self._show_credentials_form(step_id, "cannot_connect")
        except Exception as err:
            _LOGGER.warning("Could not validate Flatastic credentials: %s", type(err).__name__)
            return self._show_credentials_form(step_id, "unknown")

        flat_id = normalize_id(wg.get("id")) if isinstance(wg, dict) else None
        if flat_id is None:
            return self._show_credentials_form(step_id, "cannot_connect")

        self._pending_api_key = None
        options = {CONF_CLIENT_VERSION: version} if step_id == "client_version" else {}
        data = {CONF_API_KEY: api_key}
        if self.source == SOURCE_REAUTH:
            entry = self._get_reauth_entry()
            if entry.unique_id != flat_id:
                return self.async_abort(reason="wrong_flat")
            return self.async_update_reload_and_abort(
                entry, data_updates=data, options={**entry.options, **options}
            )
        await self.async_set_unique_id(flat_id)
        self._abort_if_unique_id_configured()
        name = wg.get("name")
        return self.async_create_entry(
            title=name if isinstance(name, str) and name.strip() else "Flatastic",
            data=data,
            options=options,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return FlatasticOptionsFlow()


class FlatasticOptionsFlow(OptionsFlowWithReload):
    """Step 1: intervals and cooldown. Step 2: flatmate to person mapping."""

    def __init__(self) -> None:
        self._options: dict[str, Any] = {}
        self._person_fields: dict[str, str] = {}

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        opts = self.config_entry.options
        if user_input is not None:
            self._options = {
                CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL]),
                CONF_CASH_INTERVAL: int(user_input[CONF_CASH_INTERVAL]),
                CONF_REMIND_COOLDOWN: int(user_input[CONF_REMIND_COOLDOWN]),
                CONF_CLIENT_VERSION: str(user_input[CONF_CLIENT_VERSION]).strip()
                or DEFAULT_CLIENT_VERSION,
            }
            return await self.async_step_persons()

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_SCAN_INTERVAL,
                    default=opts.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                ): _minutes(MIN_SCAN_INTERVAL, MAX_SCAN_INTERVAL),
                vol.Required(
                    CONF_CASH_INTERVAL,
                    default=opts.get(CONF_CASH_INTERVAL, DEFAULT_CASH_INTERVAL),
                ): _minutes(MIN_CASH_INTERVAL, MAX_CASH_INTERVAL),
                vol.Required(
                    CONF_REMIND_COOLDOWN,
                    default=opts.get(CONF_REMIND_COOLDOWN, DEFAULT_REMIND_COOLDOWN),
                ): _minutes(0, MAX_REMIND_COOLDOWN),
                vol.Required(
                    CONF_CLIENT_VERSION,
                    default=opts.get(CONF_CLIENT_VERSION, DEFAULT_CLIENT_VERSION),
                ): TextSelector(),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)

    def _flatmate_names(self) -> dict[str, str]:
        """Return the available roster keyed by stable Flatastic user ID."""
        coordinator = getattr(self.config_entry, "runtime_data", None)
        if (
            coordinator is None
            or not coordinator.last_update_success
            or coordinator.data is None
            or not coordinator.data.feed_healthy("wg")
        ):
            return {}
        return {
            uid: str(user.get("firstName") or uid)
            for user in coordinator.data.users
            if (uid := normalize_id(user.get("id"))) is not None
        }

    async def async_step_persons(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        names = self._flatmate_names()
        persons = dict(self.config_entry.options.get(CONF_PERSONS, {}))
        if user_input is not None or not names:
            if user_input is not None:
                for field, uid in self._person_fields.items():
                    if uid not in names:
                        continue
                    if user_input.get(field):
                        persons[uid] = user_input[field]
                    else:
                        persons.pop(uid, None)
            return self.async_create_entry(data={**self._options, CONF_PERSONS: persons})

        self._person_fields = {f"person_{uid}": uid for uid in names}
        selector = EntitySelector(EntitySelectorConfig(domain="person"))
        schema = vol.Schema(
            {
                vol.Optional(
                    field,
                    description={"suggested_value": persons[uid]} if uid in persons else None,
                ): selector
                for field, uid in self._person_fields.items()
            }
        )
        roster = []
        for field, uid in self._person_fields.items():
            name = " ".join(names[uid].splitlines()).translate(_MARKDOWN_ESCAPE)
            roster.append(f"- {name} ({field.translate(_MARKDOWN_ESCAPE)})")
        return self.async_show_form(
            step_id="persons",
            data_schema=schema,
            description_placeholders={"roster": "\n".join(roster)},
        )
