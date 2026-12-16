"""Config flow for Parcel Tracker."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_ACCESS_TOKEN
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import (
    CONF_FEED_URL,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
    NAME,
)
from .coordinator import ParcelConfigEntry
from .feed import (
    FeedAuthError,
    FeedConnectionError,
    FeedError,
    FeedNotFoundError,
    async_fetch,
    validate_url,
)

_LOGGER = logging.getLogger(__name__)

URL_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.URL))
TOKEN_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))

SETUP_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_FEED_URL): URL_SELECTOR,
        vol.Optional(CONF_ACCESS_TOKEN): TOKEN_SELECTOR,
    }
)
TOKEN_SCHEMA = vol.Schema({vol.Optional(CONF_ACCESS_TOKEN): TOKEN_SELECTOR})

# Hassfest refuses URLs in translation strings, so the example is a placeholder.
GITHUB_URL_EXAMPLE = "https://api.github.com/repos/OWNER/REPO/contents/feed.json"


async def _async_check(hass: HomeAssistant, url: str, token: str | None) -> tuple[str, dict[str, str]]:
    """Return (cleaned url, errors)."""
    try:
        url = validate_url(url)
    except ValueError:
        return url, {CONF_FEED_URL: "not_https"}
    try:
        await async_fetch(async_get_clientsession(hass), url, token or None)
    except FeedAuthError:
        return url, {"base": "invalid_auth"}
    except FeedNotFoundError:
        return url, {"base": "not_found"}
    except FeedConnectionError as err:
        _LOGGER.debug("Feed unreachable: %s", err)
        return url, {"base": "cannot_connect"}
    except FeedError as err:
        _LOGGER.debug("Feed invalid: %s", err)
        return url, {"base": "invalid_feed"}
    return url, {}


def _data(url: str, token: str | None) -> dict[str, str]:
    data = {CONF_FEED_URL: url}
    if token:
        data[CONF_ACCESS_TOKEN] = token.strip()
    return data


class ParcelTrackerConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Parcel Tracker."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            token = (user_input.get(CONF_ACCESS_TOKEN) or "").strip() or None
            url, errors = await _async_check(self.hass, user_input[CONF_FEED_URL], token)
            if not errors:
                await self.async_set_unique_id(DOMAIN)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title=NAME, data=_data(url, token))
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                SETUP_SCHEMA, {CONF_FEED_URL: (user_input or {}).get(CONF_FEED_URL)}
            ),
            errors=errors,
            description_placeholders={"github_url": GITHUB_URL_EXAMPLE},
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            # An empty token field keeps the current token.
            token = (user_input.get(CONF_ACCESS_TOKEN) or "").strip() or entry.data.get(CONF_ACCESS_TOKEN)
            url, errors = await _async_check(self.hass, user_input[CONF_FEED_URL], token)
            if not errors:
                return self.async_update_reload_and_abort(entry, data=_data(url, token))
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                SETUP_SCHEMA, {CONF_FEED_URL: (user_input or entry.data).get(CONF_FEED_URL)}
            ),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            token = (user_input.get(CONF_ACCESS_TOKEN) or "").strip() or None
            url, errors = await _async_check(self.hass, entry.data[CONF_FEED_URL], token)
            if not errors:
                return self.async_update_reload_and_abort(entry, data=_data(url, token))
        return self.async_show_form(step_id="reauth_confirm", data_schema=TOKEN_SCHEMA, errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ParcelConfigEntry) -> OptionsFlow:
        return ParcelTrackerOptionsFlow()


class ParcelTrackerOptionsFlow(OptionsFlow):
    """Polling interval."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(
                data={CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL])}
            )
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_SCAN_INTERVAL,
                    default=self.config_entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=MIN_SCAN_INTERVAL,
                        max=MAX_SCAN_INTERVAL,
                        step=1,
                        unit_of_measurement="min",
                        mode=NumberSelectorMode.BOX,
                    )
                )
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
