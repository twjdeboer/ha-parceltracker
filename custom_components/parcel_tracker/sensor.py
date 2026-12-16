"""Sensors for Parcel Tracker."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, NAME
from .coordinator import ParcelConfigEntry, ParcelCoordinator
from .feed import FeedData


@dataclass(frozen=True, kw_only=True)
class ParcelSensorDescription(SensorEntityDescription):
    """Describes a Parcel Tracker sensor."""

    value_fn: Callable[[FeedData], int | datetime | None]
    attrs_fn: Callable[[FeedData], dict[str, Any]]


def _brief(parcels: list[dict[str, Any]]) -> list[str]:
    return [p["sender"] or p["carrier"] or p["id"] for p in parcels]


SENSORS: tuple[ParcelSensorDescription, ...] = (
    ParcelSensorDescription(
        key="active_parcels",
        translation_key="active_parcels",
        name="Active parcels",  # used if translations/en.json is missing
        icon="mdi:package-variant",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: len(d.active),
        attrs_fn=lambda d: {
            "parcels": d.active,
            "recently_delivered": d.recently_delivered,
        },
    ),
    ParcelSensorDescription(
        key="arriving_today",
        translation_key="arriving_today",
        name="Arriving today",  # used if translations/en.json is missing
        icon="mdi:truck-delivery-outline",
        value_fn=lambda d: len(d.arriving_today),
        attrs_fn=lambda d: {"senders": _brief(d.arriving_today)},
    ),
    ParcelSensorDescription(
        key="ready_for_pickup",
        translation_key="ready_for_pickup",
        name="Ready for pickup",  # used if translations/en.json is missing
        icon="mdi:store-marker-outline",
        value_fn=lambda d: len(d.ready_for_pickup),
        attrs_fn=lambda d: {
            "senders": _brief(d.ready_for_pickup),
            "points": [
                {
                    "sender": p["sender"],
                    "point_name": p["point_name"],
                    "point_address": p["point_address"],
                    "point_hours": p["point_hours"],
                }
                for p in d.ready_for_pickup
            ],
        },
    ),
    ParcelSensorDescription(
        key="last_refresh",
        translation_key="last_refresh",
        name="Last refresh",  # used if translations/en.json is missing
        icon="mdi:update",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda d: d.last_run["at"] or d.generated_at,
        attrs_fn=lambda d: {
            "checked": d.last_run["checked"],
            "updated": d.last_run["updated"],
            "note": d.last_run["note"],
            "problems": d.last_run["problems"],
            "feed_generated_at": d.generated_at.isoformat() if d.generated_at else None,
        },
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ParcelConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors."""
    coordinator = entry.runtime_data
    async_add_entities(ParcelSensor(coordinator, desc) for desc in SENSORS)


class ParcelSensor(CoordinatorEntity[ParcelCoordinator], SensorEntity):
    """A Parcel Tracker sensor."""

    _attr_has_entity_name = True
    # Parcel lists change every refresh; keep them out of the recorder database.
    _unrecorded_attributes = frozenset(
        {"parcels", "recently_delivered", "senders", "points", "note", "problems"}
    )
    entity_description: ParcelSensorDescription

    def __init__(self, coordinator: ParcelCoordinator, description: ParcelSensorDescription) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        # Fixed IDs so dashboard.yaml always matches, whatever the language or translations.
        self.entity_id = f"sensor.{DOMAIN}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=NAME,
            manufacturer="Claude",
            model="Parcel feed",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def available(self) -> bool:
        # Keep showing the last good data through a failed poll.
        return self.coordinator.data is not None

    @property
    def native_value(self) -> int | datetime | None:
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        attrs = self.entity_description.attrs_fn(self.coordinator.data)
        attrs["feed_reachable"] = self.coordinator.last_update_success
        return attrs
