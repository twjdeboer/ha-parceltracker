"""Polling coordinator for Parcel Tracker."""

from __future__ import annotations

from datetime import timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ACCESS_TOKEN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    CONF_FEED_URL,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    EVENT_STATUS_CHANGED,
    STATUS_LABELS,
    STORAGE_VERSION,
)
from .feed import FeedAuthError, FeedData, FeedError, async_fetch, normalise

_LOGGER = logging.getLogger(__name__)

type ParcelConfigEntry = ConfigEntry[ParcelCoordinator]


class ParcelCoordinator(DataUpdateCoordinator[FeedData]):
    """Fetches the feed and fires an event when a parcel's status changes."""

    config_entry: ParcelConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ParcelConfigEntry) -> None:
        minutes = entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(minutes=minutes),
        )
        self._url: str = entry.data[CONF_FEED_URL]
        self._token: str | None = entry.data.get(CONF_ACCESS_TOKEN) or None
        self._store: Store[dict[str, str]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}.statuses"
        )
        self._known: dict[str, str] | None = None

    async def _async_setup(self) -> None:
        stored = await self._store.async_load()
        self._known = stored if isinstance(stored, dict) else None

    async def _async_update_data(self) -> FeedData:
        session = async_get_clientsession(self.hass)
        try:
            raw = await async_fetch(session, self._url, self._token)
        except FeedAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except FeedError as err:
            raise UpdateFailed(f"Parcel feed: {err}") from err
        data = normalise(raw)
        self._fire_changes(data)
        return data

    def _fire_changes(self, data: FeedData) -> None:
        current = data.statuses
        if self._known is not None:
            for parcel in (*data.active, *data.recently_delivered):
                old = self._known.get(parcel["id"])
                if old == parcel["status"]:
                    continue
                self.hass.bus.async_fire(
                    EVENT_STATUS_CHANGED,
                    {
                        "id": parcel["id"],
                        "sender": parcel["sender"],
                        "carrier": parcel["carrier"],
                        "tracking_hint": parcel["tracking_hint"],
                        "old_status": old,
                        "old_status_label": STATUS_LABELS.get(old or "", None),
                        "new_status": parcel["status"],
                        "new_status_label": parcel["status_label"],
                        "expected": parcel["expected"],
                        "eta": parcel["eta"],
                        "point_name": parcel["point_name"],
                        "point_address": parcel["point_address"],
                    },
                )
        if current != self._known:
            self._known = current
            self._store.async_delay_save(lambda: current, 1)
